"""Opt-in source-aware path with explicit abstention and retained reference path."""
from pathlib import Path
import json

import numpy as np

from backends import base,candidate,sha
from bootstrap import RESEARCH
from acoustic_v2 import anchors,decode_trajectory,lattice,observe,ownership

CONFIG = {"minimum_seconds":.50,"stationary_median_support":.38,"stationary_occupancy":.65,
          "stationary_frame_support":.22,"minimum_travel_cents":150,
          "minimum_independent_gain":.105,"shared_distance_cents":55,
          "minimum_raw_salience_with_drift":.26}


def render(source,samples,preparation):
    path=RESEARCH/"directive_ii/configs/reference_engine.json"
    settings=path.read_bytes()
    cfg=json.loads(settings)
    config_hash=sha(settings+json.dumps(CONFIG,sort_keys=True).encode())
    provider={"id":"swaralipi-source-auto-1","version":"research-preview-1",
              "configuration_sha256":config_hash,"configuration":CONFIG,
              "provenance":"Observation-derived stationary source hypothesis and two-template energy gain. Research only."}
    rate=source["sample_rate"]
    first,last=source["span"]
    if len(samples)<rate*.10:
        return base(source,provider,[],preparation=preparation)
    obs=observe(samples,rate,cfg)
    raw_ids,raw_score,raw_gains,raw_support=lattice(obs,cfg,"adaptive")
    raw_hz,raw_path=decode_trajectory(obs,raw_ids,raw_score,raw_gains,raw_support,cfg)
    energetic=obs.energy_db>=cfg["energy_floor_db"]
    anchor_hz=None
    anchor_support=None
    stationary=None
    if len(samples)/rate>=CONFIG["minimum_seconds"] and energetic.any():
        for proposal in anchors(obs,cfg,limit=2):
            guess=proposal["frequency_hz"]
            _,power=ownership(obs,guess)
            voiced=power[energetic]
            center=float(np.median(voiced))
            occupancy=float(np.mean(voiced>=CONFIG["stationary_frame_support"]))
            if center>=CONFIG["stationary_median_support"] and occupancy>=CONFIG["stationary_occupancy"]:
                anchor_hz=guess
                anchor_support=power
                stationary={"median_support":center,"occupancy":occupancy}
                break
    if anchor_hz is not None:
        pair_ids,pair_score,gains,support=lattice(obs,cfg,"adaptive",(anchor_hz,))
        pair_hz,pair_path=decode_trajectory(obs,pair_ids,pair_score,gains,support,cfg,anchor_hz)
    else:
        pair_ids,pair_score,pair_path,pair_hz=raw_ids,raw_score,raw_path,raw_hz
        gains=np.zeros_like(raw_score)

    voiced=raw_hz[np.isfinite(raw_hz)]
    travel=float(1200*np.log2(np.quantile(voiced,.90)/np.quantile(voiced,.10))) if len(voiced)>4 else 0.
    is_moving=travel>=CONFIG["minimum_travel_cents"]
    rows=[]
    raw_track=[]
    pair_track=[]
    final_track=[]
    for i,t in enumerate(obs.centers_s):
        native=first+round(float(t)*rate)
        if native>=last:
            continue
        raw_id=(int(raw_ids[i,raw_path[i]]) if np.isfinite(raw_hz[i]) else None)
        pair_id=(int(pair_ids[i,pair_path[i]]) if np.isfinite(pair_hz[i]) else None)
        chosen=pair_id
        reason="independent-estimate"
        if chosen is None:
            reason="no-supported-foreground-path"
        elif anchor_hz is None and not is_moving:
            chosen=None
            reason="stationary-role-ambiguous"
        elif anchor_hz is not None:
            near=abs(1200*np.log2(obs.grid_hz[chosen]/anchor_hz))<CONFIG["shared_distance_cents"]
            if near or (anchor_support[i]>=CONFIG["stationary_frame_support"] and
                        gains[i,pair_path[i]]<CONFIG["minimum_independent_gain"]):
                chosen=None
                reason="stationary-source-overlap"
        elif raw_score[i,raw_path[i]]<CONFIG["minimum_raw_salience_with_drift"]:
            chosen=None
            reason="weak-foreground-salience"
        order=dict.fromkeys([*map(int,pair_ids[i]),*map(int,raw_ids[i])])
        residual=dict(zip(map(int,pair_ids[i]),map(float,gains[i])))
        raw=dict(zip(map(int,raw_ids[i]),map(float,raw_score[i])))
        paired=dict(zip(map(int,pair_ids[i]),map(float,pair_score[i])))
        selected=str(chosen) if chosen is not None else None
        cand=[candidate(str(k),float(obs.grid_hz[k]),j,score=paired.get(k,raw.get(k)),
                        harmonic={"independent_template_gain":residual.get(k),"raw_salience":raw.get(k)})
              for j,k in enumerate(order,1) if k>=0]
        art=float(np.clip(abs(obs.energy_db[i]-obs.energy_db[i-1])/12,0,1)) if i else 0.
        rows.append({"sample":native,"support":None,"status":"observed" if selected else "ambiguous" if cand else "no-candidate",
                     "selected":selected,"articulation":art,"voicing":{"energy_db":float(obs.energy_db[i]),
                     "periodicity":float(obs.periodicity[i]),"stationary_template_support":
                         float(anchor_support[i]) if anchor_support is not None else None},
                     "ledger":[["source",reason,selected]],"candidates":cand})
        raw_track.append({"sample":native,"candidate":str(raw_id) if raw_id is not None else None})
        pair_track.append({"sample":native,"candidate":str(pair_id) if pair_id is not None else None})
        final_track.append({"sample":native,"candidate":selected})
    provider["stationary_hypothesis"]=stationary
    provider["reference_path_travel_cents"]=travel
    drones=([{"id":"inferred-stationary-1","hz":anchor_hz,"score":stationary["median_support"],
              "provenance":"Observed stationary template, source and tonic roles are unconfirmed"}]
            if anchor_hz is not None else [])
    trajectories=[{"id":"reference-unconditioned","points":raw_track},{"id":"source-pair","points":pair_track},
                  {"id":"selected-with-abstention","points":final_track}]
    return base(source,provider,rows,drones=drones,trajectories=trajectories,preparation=preparation)
