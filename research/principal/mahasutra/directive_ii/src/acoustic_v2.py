"""Bounded multi-resolution pitch candidates and competing ownership evidence."""
from dataclasses import dataclass
from math import gcd
import warnings

import numpy as np
from scipy import fft, signal
from scipy.io import wavfile


@dataclass(frozen=True)
class Observations:
    source_rate: int
    source_frames: int
    centers_s: np.ndarray
    grid_hz: np.ndarray
    harmonic: np.ndarray
    short_harmonic: np.ndarray
    base: np.ndarray
    spectrum: np.ndarray
    templates: np.ndarray
    acf_hz: np.ndarray
    cep_hz: np.ndarray
    periodicity: np.ndarray
    energy_db: np.ndarray


def read_audio(path, limit_s=None):
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", category=wavfile.WavFileWarning,
                                message=r"Chunk \(non-data\) not understood.*")
        rate, x = wavfile.read(path, mmap=False)
    if limit_s is not None:
        x = x[:round(limit_s*rate)]
    if x.dtype.kind in "iu":
        info = np.iinfo(x.dtype)
        if x.dtype.kind == "u":
            mid = (info.max+1)/2
            x = (x.astype(np.float32)-mid)/mid
        else:
            x = x.astype(np.float32)/(-info.min)
    else:
        x = x.astype(np.float32)
    if x.ndim == 2:
        x = x.mean(axis=1)
    return rate,x


def pitch_grid(config):
    n = int(1200*np.log2(config["pitch_max_hz"]/config["pitch_min_hz"])/config["grid_cents"])
    return config["pitch_min_hz"]*2**(np.arange(n+1)*config["grid_cents"]/1200)


def spectrum_rows(x, centers, width, nfft):
    left = width//2
    padded = np.pad(x,(left,width-left))
    frames = np.lib.stride_tricks.sliding_window_view(padded,width)[centers]
    tap = signal.windows.hann(width, sym=False).astype(np.float32)
    frames *= tap
    return fft.rfft(frames,nfft,axis=1), frames


def template_bank(grid, bins, width, harmonic_count):
    harmonics = np.arange(1,harmonic_count+1)
    distance = (bins[None,None,:]-(grid[:,None]*harmonics)[:,:,None])/width
    bank = np.sum(np.exp(-0.5*distance**2)/harmonics[None,:,None]**0.65,axis=1)
    return (bank/np.maximum(1e-12,np.linalg.norm(bank,axis=1,keepdims=True))).astype(np.float32)


def acf_proposals(spectrum, config, rate):
    power = np.abs(spectrum)**2
    correlation = fft.irfft(power,config["fft_samples"],axis=1)
    lags = np.arange(int(np.ceil(rate/config["pitch_max_hz"])),
                     int(rate/config["pitch_min_hz"])+1)
    r = correlation[:,lags]/np.maximum(correlation[:,:1],1e-12)
    peaks = (correlation[:,lags-1] <= correlation[:,lags]) & (
        correlation[:,lags] > correlation[:,lags+1])
    rank = np.where(peaks,r,-1)
    best = rank.max(axis=1)
    eligible = peaks & (r >= np.maximum(0.25,best[:,None]*0.9))
    lag_index = eligible.argmax(axis=1)
    acf_hz = rate/lags[lag_index]
    periodicity = np.where(eligible.any(axis=1), r[np.arange(len(r)),lag_index],0)
    acf_hz[periodicity <= 0] = np.nan
    ceps = fft.irfft(np.log(np.maximum(np.abs(spectrum),1e-6)),config["fft_samples"],axis=1)
    cep_hz = rate/lags[ceps[:,lags].argmax(axis=1)]
    return acf_hz,cep_hz,periodicity


def observe(x, original_rate, cfg):
    x = np.asarray(x,dtype=np.float32)
    if x.ndim != 1 or not len(x) or original_rate <= 0 or not np.isfinite(x).all():
        raise ValueError("Expected nonempty finite mono waveform with positive sample rate")
    rate, hop = cfg["rate"],cfg["hop_samples"]
    div = gcd(original_rate,rate)
    resampled = signal.resample_poly(x,rate//div,original_rate//div)
    centers = np.arange(0,len(resampled),hop)
    grid = pitch_grid(cfg)
    bins = fft.rfftfreq(cfg["fft_samples"],1/rate)
    spectrum_cut = int(np.searchsorted(bins,min(rate/2,cfg["pitch_max_hz"]*cfg["harmonics"])))
    rows, matrices = [],[]
    for i, milliseconds in enumerate(cfg["window_ms"]):
        width = round(milliseconds*rate/1000)
        spectrum, window = spectrum_rows(resampled,centers,width,cfg["fft_samples"])
        power = np.abs(spectrum[:,:spectrum_cut]).astype(np.float32)
        power /= np.maximum(1e-10,np.linalg.norm(power,axis=1,keepdims=True))
        bank = template_bank(grid,bins[:spectrum_cut],0.67*rate/width,cfg["harmonics"])
        rows.append((power @ bank.T)**2)
        if i == 1:
            primary, templates = power,bank
            energy = 10*np.log10(np.maximum(1e-12,np.mean(window**2,axis=1)))
            acf,cep,period = acf_proposals(spectrum,cfg,rate)
    harmonic = np.mean(rows,axis=0)
    # Rank votes add local evidence without averaging octave-incompatible frequencies.
    with np.errstate(invalid="ignore"):
        acf_distance = np.abs(1200*np.log2(grid[None,:]/acf[:,None]))
    cep_distance = np.abs(1200*np.log2(grid[None,:]/cep[:,None]))
    vote = np.where(np.isfinite(acf_distance),np.exp(-0.5*(acf_distance/35)**2),0)
    vote *= period[:,None]
    vote += 0.38*np.exp(-0.5*(cep_distance/35)**2)
    base = harmonic + 0.16*vote
    return Observations(original_rate,len(x),centers/rate,grid,harmonic,rows[0],base,primary,
                        templates,acf,cep,period,energy)


def strong_peaks(scores, grid, k, separation):
    ranked = np.argsort(-scores,axis=1,kind="stable")
    selected = np.full((len(scores),k),-1,dtype=int)
    for t,order in enumerate(ranked):
        chosen = []
        for j in order:
            if all(abs(1200*np.log2(grid[j]/grid[old])) >= separation for old in chosen):
                chosen.append(j)
            if len(chosen)==k:
                break
        selected[t,:len(chosen)] = chosen
    return selected


def anchors(obs, cfg, limit=4):
    voiced = obs.energy_db >= cfg["energy_floor_db"]
    if not voiced.any():
        return []
    p = np.quantile(obs.harmonic[voiced],0.30,axis=0)
    low,high = cfg["primary_tonic_range_hz"]
    indices = np.flatnonzero((obs.grid_hz>=low)&(obs.grid_hz<=high))
    selected = strong_peaks(p[None,indices],obs.grid_hz[indices],limit,120)[0]
    return [{"frequency_hz":float(obs.grid_hz[indices[j]]),"stationarity_score":float(p[indices[j]])}
            for j in selected if j>=0]


def ownership(obs, anchor_hz):
    j = int(np.argmin(abs(np.log2(obs.grid_hz/anchor_hz))))
    drone = obs.templates[j]
    md = obs.spectrum @ obs.templates.T
    dd = obs.spectrum @ drone
    cross = obs.templates @ drone
    denom = 1-cross**2
    melody_amp = np.divide(md-dd[:,None]*cross,denom,out=np.zeros_like(md),where=denom>1e-6)
    drone_amp = dd[:,None]-melody_amp*cross
    pair = np.where((melody_amp>=0)&(drone_amp>=0),
                    melody_amp*md+drone_amp*dd[:,None],0)
    gain = np.maximum(0,np.maximum(pair,md**2)-dd[:,None]**2)
    return gain, dd**2


def lattice(obs,cfg,mode, anchor_hz=()):
    raw = obs.base.copy()
    if mode == "adaptive":
        innovation = np.r_[0,np.abs(np.diff(obs.energy_db))]
        mix = cfg["short_window_weight"] * np.clip(innovation / 9,0,1)
        raw = raw*(1-mix[:,None])+obs.short_harmonic*mix[:,None]
    score = raw
    gain = np.zeros_like(score)
    support = np.zeros(len(score))
    anchor = next(iter(anchor_hz),None)
    if anchor is not None:
        gain,support = ownership(obs,anchor)
        weight = cfg["source_pair_weight"]
        score = (1-weight)*raw + weight*np.minimum(1, gain*2)
        separation = np.abs(1200*np.log2(obs.grid_hz/anchor))
        score[:,separation < cfg["source_ambiguity_cents"]] -= cfg["persistence_penalty"]*support[:,None]
    candidates = strong_peaks(score,obs.grid_hz,cfg["candidate_count"],cfg["candidate_separation_cents"])
    row = np.arange(len(score))[:,None]
    return candidates,score[row,candidates],gain[row,candidates],support


def decode_trajectory(obs, cand, evidence, gains, support, cfg, anchor_hz=None, temporal=True):
    k = cand.shape[1]
    freqs = obs.grid_hz[cand]
    score = np.column_stack((evidence,np.full(len(cand),cfg["melody_unvoiced_score"])))
    likely_silence = (obs.energy_db < cfg["energy_floor_db"]) | (
        (obs.periodicity < cfg["periodicity_floor"]) & (evidence[:,0]<0.37))
    score[likely_silence,:k] -= 1
    if anchor_hz is not None:
        weak = (gains.max(axis=1)<cfg["source_min_gain"]) & (support>0.37)
        score[weak,:k] -= 0.7
    if temporal:
        history = np.zeros((len(cand),k+1),dtype=np.int16)
        current = score[0].copy()
        for t in range(1,len(cand)):
            d = abs(1200*np.log2(freqs[t-1,:,None]/freqs[t,None,:]))
            matrix = np.full((k+1,k+1),0.16)
            matrix[:k,:k] = cfg["melody_jump_cost"]*np.minimum(1,d/500)
            matrix[-1,-1] = 0
            pooled = current[:,None]-matrix
            back = pooled.argmax(axis=0)
            history[t] = back
            current = pooled[back,np.arange(k+1)]+score[t]
        path = np.empty(len(cand),dtype=int)
        path[-1] = current.argmax()
        for t in range(len(cand)-1,0,-1):
            path[t-1] = history[t,path[t]]
    else:
        path = score.argmax(axis=1)
    indexed = np.minimum(path,k-1)
    pitch = np.where(path<k,freqs[np.arange(len(path)),indexed],np.nan)
    return pitch, path
