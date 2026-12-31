"""Paired source-selection benchmark. Scoring labels never enter automatic inference."""
import argparse
from collections import defaultdict
from hashlib import sha256
from math import gcd
import json
from pathlib import Path
import sys
from time import perf_counter

import numpy as np
import scipy
from scipy.signal import resample_poly

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"engine"))
from audio import describe,prepare,source_ref
from siddhi import CONFIG,build_lattice,pitch_for,select,settings,tonic_hypotheses
from source_auto import render as previous_render
from acoustic_v2 import decode_trajectory,lattice,observe


SEEDS = {"development":8645301,"confirmation":9171037}
SCENARIOS = ("solo", "under-drone", "two-strings", "crossing", "ornament", "taans", "entrances",
             "unison", "drifting-drone", "drone-only", "noise-only")
MARGINS = (.12,.18,.22,.25,.30,.36,.44)
TOLERANCES = (1,5,10,25,50)
REPLICATES = 4


def generate(partition, scenario, repeat):
    """Generate new voiced and unvoiced mixtures, with varied gain and spectral envelopes."""
    rng = np.random.default_rng(np.random.SeedSequence([SEEDS[partition],SCENARIOS.index(scenario),repeat]))
    rate = (8000,16000,22050,44100)[repeat]
    duration = 2.73
    time = np.arange(round(rate*duration))/rate
    tonic = float(rng.uniform(109,155))
    steps = rng.choice([170,325,515,710,885],7,replace=True)
    times = np.linspace(0,duration,len(steps))
    cents = np.interp(time,times,steps) + 19*np.sin(2*np.pi*5.4*time)
    on = np.ones(len(time),dtype=bool)
    if scenario=="under-drone":
        cents -= 460
    elif scenario=="crossing":
        cents = 510*np.sin(2*np.pi*.71*time+repeat)
    elif scenario=="ornament":
        cents += 155*np.sin(2*np.pi*6.1*time)*np.exp(-((time-1.35)/.63)**2)
    elif scenario=="taans":
        phase = (time*10)%1
        seq = np.resize(np.array([220,490,705,480,900,520,320]),int(duration*10)+2)
        index = np.floor(time*10).astype(int)
        cents = seq[index]+(seq[index+1]-seq[index])*np.clip((phase-.79)/.21,0,1)
    elif scenario=="entrances":
        on = ((.24<time)&(time<.85))|((1.07<time)&(time<1.56))|(time>1.97)
    elif scenario=="unison":
        cents[:] = 0.
        on = (time>.40)&(time<2.22)
    elif scenario in ("drone-only","noise-only"):
        on[:] = False
    drift = 23*np.sin(2*np.pi*.47*time+repeat) if scenario=="drifting-drone" else 7*np.sin(2*np.pi*.83*time)
    if scenario=="unison":
        cents = drift.copy()
    voice_hz = tonic*np.exp2(cents/1200)

    def synth(hz, weights):
        phase = (2*np.pi/rate)*np.cumsum(hz)
        return sum(a*np.sin((k+1)*phase+rng.uniform(0,2*np.pi)) for k,a in enumerate(weights))

    voice_weights = rng.uniform(.25,1.1,8)/np.arange(1,9)**.58
    if repeat==2:
        voice_weights[0] *= .18
    voice = synth(voice_hz,voice_weights)*on*(.67+.33*np.sin((2*np.pi*.94)*time+.4)**2)
    drone = np.zeros_like(time)
    if scenario not in ("solo","noise-only"):
        root = tonic*np.exp2(drift/1200)
        for j,factor in enumerate((1.,1.498) if scenario in ("two-strings","drifting-drone") else (1.,)):
            pluck = .67+.33*np.exp(-2.3*((time+.43*j)%1.29))
            drone += pluck*synth(root*factor,np.arange(1,10)**(-.82-.15*j))/(1+j)
    target_amplitude = rng.uniform(.15,.25) if scenario!="under-drone" else rng.uniform(.075,.14)
    noise = rng.normal(0,.005 if scenario!="noise-only" else .026,len(time))
    if scenario in ("taans","entrances","two-strings"):
        strike = np.exp(-58*((time+.07)%.51))
        noise += .055*strike*(rng.normal(0,.5,len(time))+np.sin(2*np.pi*185*time))
    gain = (1.,.22,.025,.006)[repeat]
    pcm = (gain * (target_amplitude*voice+rng.uniform(.16,.27)*drone+noise)).astype("<f4")
    return rate,pcm,np.where(on,voice_hz,np.nan),tonic


def counts(reference, estimate):
    active = np.isfinite(reference)
    used = np.isfinite(estimate)
    paired = active&used
    error = np.full(len(reference),np.inf)
    error[paired] = np.abs(1200*np.log2(estimate[paired]/reference[paired]))
    return {"target":int(active.sum()),"absent":int((~active).sum()),"used_target":int(paired.sum()),
            "false_target":int((~active&used).sum()),"gross_selected":int((paired&(error>100)).sum()),
            "octave":int((paired&(np.abs(error-1200)<=50)).sum()),
            **{f"within_{k}":int((error<=k).sum()) for k in TOLERANCES}}


def previous_pitch(source,pcm):
    doc = previous_render(source,pcm,{"mapping":"identity"})
    return np.array([next((c["original_hz"] for c in row["candidates"] if c["id"]==row["selected"]),np.nan)
                     for row in doc["frames"]])


def ratio(a,b):
    return float(a/b) if b else None


def summary(records):
    keys = records[0]
    total = {key:sum(row[key] for row in records) for key in keys}
    total.update(overall_50=ratio(total["within_50"],total["target"]),
                 conditional_50=ratio(total["within_50"],total["used_target"]),
                 recall=ratio(total["used_target"],total["target"]),
                 presence_precision=ratio(total["used_target"],total["used_target"]+total["false_target"]),
                 false_rate=ratio(total["false_target"],total["absent"]))
    return total


def intervals(rows,a,b):
    """Paired clip resampling inside each predeclared scenario stratum."""
    rng = np.random.default_rng(16677)
    groups = [[r for r in rows if r["scenario"]==case] for case in SCENARIOS]
    differences = []
    for _ in range(1200):
        replicate = [group[i] for group in groups for i in rng.integers(0,len(group),len(group))]
        den = sum(row["routes"][a]["target"] for row in replicate)
        differences.append(sum(row["routes"][a]["within_50"]-row["routes"][b]["within_50"] for row in replicate)/den)
    return list(map(float,np.quantile(differences,[.025,.975])))


def rmvpe_backend(path):
    # The historical adapter verifies the pinned source and checkpoint hashes,
    # then performs strict weights-only loading. It remains a private comparator.
    import importlib.util
    spec = importlib.util.spec_from_file_location("frozen_rmvpe_reference",path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def with_neural(estimator,rate,pcm,size):
    divisor = gcd(rate,16000)
    wave = resample_poly(pcm,16000//divisor,rate//divisor)
    _, hz, _ = estimator.estimate(wave)
    return np.where(hz[:size]>0,hz[:size],np.nan)


def protocol_hashes():
    return {"generator_evaluation":sha256(Path(__file__).read_bytes()).hexdigest(),
            "method_source":sha256((ROOT/"engine/siddhi.py").read_bytes()).hexdigest(),
            "legacy_provider":sha256((ROOT/"engine/source_auto.py").read_bytes()).hexdigest(),
            "observation_config":sha256(settings()).hexdigest()}


def process_peak_bytes():
    if sys.platform!="win32":
        import resource
        rss=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return int(rss if sys.platform=="darwin" else rss*1024)
    import ctypes
    from ctypes import wintypes

    class Counters(ctypes.Structure):
        _fields_=[("size",wintypes.DWORD),("faults",wintypes.DWORD),
                  *((name,ctypes.c_size_t) for name in ("peak_working","working","peak_paged","paged",
                                                       "peak_nonpaged","nonpaged","pagefile","peak_pagefile"))]

    proc=ctypes.WinDLL("kernel32").GetCurrentProcess
    proc.restype=wintypes.HANDLE
    measure=ctypes.WinDLL("psapi").GetProcessMemoryInfo
    measure.argtypes=[wintypes.HANDLE,ctypes.POINTER(Counters),wintypes.DWORD]
    counters=Counters()
    counters.size=ctypes.sizeof(counters)
    if not measure(proc(),ctypes.byref(counters),counters.size):
        raise OSError("Cannot measure the benchmark process working set")
    return int(counters.peak_working)


def compare(partition, estimator=None, *, pyin=False):
    if pyin:
        import librosa
    rows = []
    grouped = defaultdict(lambda:defaultdict(list))
    runtime = defaultdict(float)
    cfg = json.loads(settings())
    start = perf_counter()
    for scenario in SCENARIOS:
        for repeat in range(REPLICATES):
            rate,pcm,labels,tonic = generate(partition,scenario,repeat)
            identity = sha256(pcm.tobytes()).hexdigest()
            source = {"id":identity,"sha256":identity,"sample_rate":rate,"sample_count":len(pcm),"span":[0,len(pcm)]}
            t = perf_counter()
            old = previous_pitch(source,pcm)
            runtime["v0.7.1-source-auto"] += perf_counter()-t
            t = perf_counter()
            obs = observe(pcm,rate,cfg)
            n = len(old)
            samples = np.rint(obs.centers_s[:n]*rate).astype(int)
            reference = labels[samples]
            L = build_lattice(obs)
            p = select(L,CONFIG["margin"])
            chosen = pitch_for(L,p)[:n]
            runtime["siddhi"] += perf_counter()-t
            no_bg = build_lattice(obs,background=False)
            absolute = build_lattice(obs,absolute_gate=True)
            c,s,g,support = lattice(obs,cfg,"adaptive",(tonic,))
            assisted,_ = decode_trajectory(obs,c,s,g,support,cfg,tonic)
            routes = {"v0.7.1-source-auto":old,"siddhi":chosen,
                      "autocorrelation":np.where(obs.periodicity[:n]>=.35,obs.acf_hz[:n],np.nan),
                      "known-tonic-legacy-pair-assisted":assisted[:n],
                      "without-background":pitch_for(no_bg,select(no_bg,CONFIG["margin"]))[:n],
                      "absolute-level-gate":pitch_for(absolute,select(absolute,CONFIG["margin"]))[:n],
                      "without-continuity":pitch_for(L,select(L,CONFIG["margin"],temporal=False))[:n],
                      "without-grid-refinement":pitch_for(L,p,refine=False)[:n]}
            if estimator:
                t=perf_counter()
                routes["rmvpe"]=with_neural(estimator,rate,pcm,n)
                runtime["rmvpe"]+=perf_counter()-t
            if pyin:
                t=perf_counter()
                div=gcd(rate,8000)
                signal=resample_poly(pcm,8000//div,rate//div)
                hz,_,_=librosa.pyin(signal,fmin=85,fmax=720,sr=8000,frame_length=1024,hop_length=80)
                routes["pyin"]=hz[:n]
                runtime["pyin"]+=perf_counter()-t
            result = {k:counts(reference,v) for k,v in routes.items()}
            for key,value in result.items():
                grouped[scenario][key].append(value)
            oracle = np.abs(1200*np.log2(L.refined_hz[:n] / reference[:,None]))
            tonics = tonic_hypotheses(L)
            errors = [1200*np.log2(hz/tonic) for hz,_,_ in tonics] if scenario not in ("solo","noise-only") else []
            rows.append({"clip":f"{scenario}-{repeat}","scenario":scenario,"audio_sha256":identity,"sample_rate":rate,
                         "candidate_oracle_50":int((oracle<=50).any(axis=1).sum()),
                         "tonic_signed_cents":list(map(float,errors)),"routes":result,
                         "curve":{str(m):counts(reference,pitch_for(L,select(L,m))[:n]) for m in MARGINS}})
    totals = {key:summary([row["routes"][key] for row in rows]) for key in rows[0]["routes"]}
    return {"scope":"generated, paired clip strata, synthetic accuracy only","partition":partition,
            "seed":SEEDS[partition],"configuration":CONFIG,"hashes":protocol_hashes(),"versions":{
                "python":sys.version.split()[0],"numpy":np.__version__,"scipy":scipy.__version__},
            "totals":totals,"coverage_curve":{str(m):summary([row["curve"][str(m)] for row in rows]) for m in MARGINS},
            "per_scenario":{s:{k:summary(v) for k,v in group.items()} for s,group in grouped.items()},
            "paired_siddhi_minus_v071_50_interval":intervals(rows,"siddhi","v0.7.1-source-auto"),
            "candidate_oracle_50":sum(row["candidate_oracle_50"] for row in rows),
            "runtime_s":dict(runtime),"wall_s":perf_counter()-start,"process_peak_rss_bytes":process_peak_bytes(),"clips":rows}


def external_only(partition, estimator, pyin):
    if pyin:
        import librosa
    rows=[]
    runtime=defaultdict(float)
    for scenario in SCENARIOS:
        for repeat in range(REPLICATES):
            rate,pcm,ref,_=generate(partition,scenario,repeat)
            centers=np.arange(0,(len(pcm)*8000+rate-1)//rate,80)
            native=np.rint(centers*rate/8000).astype(int)
            native=native[native<len(ref)]
            estimates={}
            if estimator:
                t=perf_counter()
                estimates["rmvpe"]=with_neural(estimator,rate,pcm,len(native))
                runtime["rmvpe"]+=perf_counter()-t
            if pyin:
                t=perf_counter()
                div=gcd(rate,8000)
                waveform=resample_poly(pcm,8000//div,rate//div)
                pitch,_,_=librosa.pyin(waveform,fmin=85,fmax=720,sr=8000,frame_length=1024,hop_length=80)
                estimates["pyin"]=pitch[:len(native)]
                runtime["pyin"]+=perf_counter()-t
            rows.append({"clip":f"{scenario}-{repeat}","audio_sha256":sha256(pcm.tobytes()).hexdigest(),
                         "routes":{name:counts(ref[native],estimate) for name,estimate in estimates.items()}})
    return {"partition":partition,"hashes":protocol_hashes(),"numpy":np.__version__,"scipy":scipy.__version__,
            "librosa":librosa.__version__ if pyin else None,
            "totals":{key:summary([r["routes"][key] for r in rows]) for key in rows[0]["routes"]},
            "runtime_s":dict(runtime),"process_peak_rss_bytes":process_peak_bytes(),"clips":rows}


def authentic(root):
    names = ("002_bhairav1_Alaap Bhairav.wav","002_bhoopali4_16 matra taan.wav",
             "001_bageshree_1_Alankar_1_Swar.wav","001_bageshree_1_Sthai_1st_line.wav")
    records = []
    for name in names:
        path = root/name
        metadata = describe(path)
        rate = metadata["sample_rate"]
        span = source_ref(metadata,0,min(metadata["sample_count"],6*rate))
        pcm,_ = prepare(path,span)
        old = previous_pitch(span,pcm)
        obs = observe(pcm,rate,json.loads(settings()))
        L = build_lattice(obs)
        absolute = build_lattice(obs,absolute_gate=True)
        new = select(L,CONFIG["margin"])
        peaks = tonic_hypotheses(L)
        records.append({"file_label":name,"sample_rate":rate,"span":span["span"],"source_sha256":span["sha256"],
                        "frames":len(old),"previous_selected":int(np.isfinite(old).sum()),
                        "siddhi_selected":int((new[:len(old)]>=0).sum()),
                        "siddhi_absolute_floor_selected":int((select(absolute,CONFIG["margin"])[:len(old)]>=0).sum()),
                        "siddhi_level_floor_dbfs":L.level_floor,"tonic_hypotheses_hz":[h for h,_,_ in peaks]})
    return {"scope":"ROD v4 exposed local material; operational outputs only; no F0 or tonic reference", "records":records,
            "configuration":CONFIG,"hashes":protocol_hashes()}


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("partition",choices=(*SEEDS,"authentic"))
    cli.add_argument("--output",required=True,type=Path)
    cli.add_argument("--audio-directory",type=Path)
    cli.add_argument("--rmvpe",type=Path)
    cli.add_argument("--pyin",action="store_true")
    cli.add_argument("--external-only",action="store_true")
    args=cli.parse_args()
    if args.output.exists():
        cli.error("Select a new result path to preserve the prior run")
    if args.partition=="authentic":
        if args.audio_directory is None:
            cli.error("Provide the authorized existing ROD vocal audio directory")
        report=authentic(args.audio_directory)
    else:
        network=rmvpe_backend(args.rmvpe) if args.rmvpe else None
        if args.external_only and not (network or args.pyin):
            cli.error("An external baseline is required")
        runner=external_only if args.external_only else compare
        report=runner(args.partition,network,pyin=args.pyin)
    with args.output.open("x",encoding="utf-8",newline="\n") as f:
        json.dump(report,f,indent=2,allow_nan=False)
        f.write("\n")
    print(json.dumps({k:report[k] for k in ("partition","totals","wall_s","records") if k in report},indent=2))
