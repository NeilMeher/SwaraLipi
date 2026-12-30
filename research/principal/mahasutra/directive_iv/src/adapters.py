"""Pinned internal adapter and the SANGRAHA candidate serialization boundary."""
from hashlib import sha256
from pathlib import Path

import numpy as np

from common import II,read
from acoustic_v2 import observe,anchors
from scientific_engine import create_route
from evidence import from_external


def internal(wave,rate,recording,start=0,total=None):
    path=II/"configs/reference_engine.json"
    cfg=read(path)
    obs=observe(wave,rate,cfg)
    cand,score,_,_,pitch,selected=create_route(obs,cfg,"adaptive")
    rows=[]
    for i,t in enumerate(obs.centers_s):
        energy=obs.energy_db[i]<cfg["energy_floor_db"]
        weak=obs.periodicity[i]<cfg["periodicity_floor"] and score[i,0]<.37
        picked=int(selected[i]) if np.isfinite(pitch[i]) else None
        ledger=[]
        if energy or weak:
            ledger.extend(("voicing",why,str(j)) for j in range(len(cand[i]))
                          for why in (["absolute-energy-gate"] if energy else ["weak-periodicity-and-score"]))
            if energy and weak:
                ledger.append(("voicing","overlapping-weak-periodicity",None))
        if picked is None and not ledger:
            ledger.append(("path","temporal-or-local-abstention",None))
        onset=0.0 if i==0 else float(np.clip(abs(obs.energy_db[i]-obs.energy_db[i-1])/12,0,1))
        rows.append({"timestamp_s":float(t),"status":"ambiguous" if picked is None else "observed",
            "selected":str(picked) if picked is not None else None,"ledger":ledger,"onset":onset,
            "candidates":[{"hz":float(obs.grid_hz[j]),"score":float(s),
                "diagnostics":{"energy_db":float(obs.energy_db[i]),"acf_periodicity":float(obs.periodicity[i])}}
                          for j,s in zip(cand[i],score[i])]})
    stationary=[{"id":f"persistent-{i}","hz":r["frequency_hz"],"score":r["stationarity_score"],
                 "provenance":"Directive II persistent harmonic hypothesis"}
                for i,r in enumerate(anchors(obs,cfg))]
    return from_external(rows,recording=recording,rate=rate,total=total or start+len(wave),
        start=start,end=start+len(wave),estimator="MAHASUTRA-II-adaptive",
        revision=sha256(path.read_bytes()).hexdigest(),drones=stationary)


def sangraha(frames,results,*,recording,rate,total,start,end,revision,drone_hypotheses=()):
    """Map serialized SANGRAHA rows; no foreign package, models or dynamic imports."""
    if len(frames)!=len(results):
        raise ValueError("Mismatched external result length")
    rows=[]
    for frame,decoded in zip(frames,results):
        if decoded is not None and (decoded["frame_index"]!=frame["frame_index"] or
                abs(decoded["timestamp_s"]-frame["timestamp_s"])>1e-9):
            raise ValueError("Misaligned SANGRAHA frame and decision")
        time=frame["timestamp_s"]
        sample=start+round(rate*time)
        if sample>=end:
            # STFT centering can emit padding centers. Keep their count separately.
            continue
        source=frame.get("candidates",())
        mapped=[]
        for c in source:
            if c["frequency_hz"]<=0:
                continue
            role=c.get("source_hypothesis","unknown")
            mapped.append({"hz":float(c["frequency_hz"]),"score":float(c["salience"]),
                           "role":role if role in {"melody","drone","shared","other"} else "unknown",
                           "confidence":float(c["confidence"]) if c.get("confidence") else None,
                           "diagnostics":{"harmonic_support":float(c["harmonic_support"])}})
        selected=None
        ledger=[]
        if decoded is None:
            ledger.append(("upstream","no-source-decision",None))
        elif decoded["is_abstained"]:
            ledger.append(("source",decoded.get("note") or "upstream-abstention",None))
        elif decoded.get("melody_f0_hz",0)>0:
            for j,c in enumerate(mapped):
                if abs(c["hz"]-decoded["melody_f0_hz"])<1e-8:
                    selected=str(j)
                    break
            if selected is None:
                ledger.append(("upstream","selected-estimate-not-in-candidate-array",None))
        rows.append({"timestamp_s":time,"status":"ambiguous" if mapped and selected is None else
                     "observed" if mapped else "no-candidate","selected":selected,"ledger":ledger,
                     "candidates":mapped})
    packet=from_external(rows,recording=recording,rate=rate,total=total,start=start,end=end,
                         estimator="SANGRAHA pinned candidate serialization",revision=revision,
                         drones=drone_hypotheses)
    return packet,{"padding_or_outside_centers":len(frames)-len(rows)}
