"""Bounded pulse suggestions from waveform onsets, without inferring Taal or Sam."""
import numpy as np
from scipy.signal import correlate,find_peaks


def pulse_candidates(samples, source):
    rate=source["sample_rate"]
    step=round(rate/100)
    blocks=len(samples)//step
    if blocks<350:
        return []
    rms=np.sqrt(np.mean(np.asarray(samples[:blocks*step],dtype=np.float64).reshape(blocks,step)**2,axis=1))
    reference=float(np.quantile(rms,.99))
    if reference <= 1e-8:
        return []
    log_level=np.log1p(24*rms/reference)
    onsets=np.maximum(0,np.diff(log_level,prepend=log_level[0]))
    detected,_=find_peaks(onsets,height=max(.32,float(np.quantile(onsets,.92))),distance=12,prominence=.26)
    if len(detected)<5:
        return []
    impulses=np.zeros(blocks)
    impulses[detected]=1.
    autocorr=correlate(impulses,impulses,method="fft")[blocks-1:]
    lo=round(.28*rate/step)
    hi=min(round(1.65*rate/step),blocks//3)
    if hi<=lo:
        return []
    peaks,_=find_peaks(autocorr[lo-1:hi+2])
    lags=peaks+lo-1
    results=[]
    for lag in sorted(lags,key=lambda j:-float(autocorr[j])):
        if lag<lo or lag>hi:
            continue
        # Ten millisecond blocks admit a single neighboring lag of quantization error.
        strength=float(autocorr[lag-1:lag+2].sum()/len(detected))
        if strength<.43:
            continue
        period=lag*step
        bpm=60*rate/period
        if any(abs(np.log2(bpm/r["bpm"]))<.10 for r in results):
            continue
        results.append({"bpm":bpm,"period_samples":int(period),"repeat_strength":min(strength,1.),
                        "first_onset_sample":int(source["span"][0]+detected[0]*step),
                        "observed_onsets":len(detected),"status":"possible periodic onset spacing"})
        if len(results)==3:
            break
    return results
