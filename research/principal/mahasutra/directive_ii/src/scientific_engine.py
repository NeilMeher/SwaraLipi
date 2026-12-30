"""Research vertical slice from source samples to alternative musical events."""
from hashlib import sha256
import json

import numpy as np

from acoustic_v2 import anchors, decode_trajectory, lattice, observe
from reference_math import Segment, segment_top_k

NAMES = ("S","r","R","g","G","m","M","P","d","D","n","N")
MODES = ("UNRESOLVED","UNVOICED")
RATIOS = (1, 16/15, 9/8, 6/5, 5/4, 4/3, 45/32, 3/2, 8/5, 5/3, 9/5, 15/8)


def tonic_path(centers, keyframes):
    """Interpolate frequency in log Hz. Coordinates are original seconds."""
    pairs = np.asarray(keyframes,dtype=float)
    if (pairs.ndim != 2 or pairs.shape[1] != 2 or not len(pairs)
            or not np.isfinite(pairs).all() or np.any(pairs[:,0]<0)
            or np.any(pairs[:,1]<=0) or np.any(np.diff(pairs[:,0])<=0)):
        raise ValueError("Tonic anchors require increasing times and positive finite Hz")
    return np.exp2(np.interp(centers,pairs[:,0],np.log2(pairs[:,1])))


def cut_points(pitch, energy, cfg):
    n = len(pitch)
    valid = np.isfinite(pitch)
    with np.errstate(invalid="ignore"):
        delta = abs(1200*np.log2(pitch[1:]/pitch[:-1]))
    # A centroid jump or a voicing change proposes an edge halfway between observations.
    changes = np.flatnonzero((delta>65)|(valid[1:]!=valid[:-1])) + 1
    # Local envelope valleys offer a second cue for same-pitch rearticulation.
    valleys = np.flatnonzero((energy[1:-1]<energy[:-2]) & (energy[1:-1]<=energy[2:])
         & ((np.maximum(energy[:-2],energy[2:])-energy[1:-1])>2)) + 1
    fallback = range(cfg["max_segment_frames"]//2,n,cfg["max_segment_frames"]//2)
    by_strength = sorted(set(changes)|set(valleys),key=lambda i: (
        i not in changes,-abs(energy[i]-energy[i-1]),int(i)))
    keep = set()
    separation=cfg["min_spacing_between_cut_frames"]
    for i in by_strength:
        if min(i,n-i)>=separation and not any(
            j in keep for j in range(i-separation+1,i+separation)):
            keep.add(int(i))
    return sorted({0,n}|keep|set(fallback)), set(map(int,valleys))


def emission(cents, tuning, active):
    vo = np.isfinite(cents)
    coords = np.arange(-12,25)
    states = [(NAMES[i%12],int(i//12)) for i in coords]
    nominal = 100*coords if tuning=="equal" else 1200*np.log2(
        [RATIOS[i%12]*2.0**(i//12) for i in coords])
    centers = np.asarray(nominal,dtype=float)
    semitones = abs(np.where(vo,cents,0)[:,None]-centers)
    data = np.minimum(9,0.5*(semitones/45)**2)
    data[~vo] = 3.1
    if active is not None:
        data[:,[label not in active for label,_ in states]] += 0.65
    return states,centers,np.column_stack((data,np.where(vo,1.15,0.7),np.where(vo,3,0)))


def decode_notes(cents, pitch, energy, cfg, *, tuning="equal", active=None, hard=False):
    if tuning not in {"equal","rational"}:
        raise ValueError("Unknown tuning reference")
    states,centers,weights = emission(cents,tuning,active)
    # Keep sigma configurable without changing missing-data costs or clipping.
    if cfg["note_sigma_cents"] != 45:
        raise ValueError("This emission profile is verified for 45 cent scale")
    permissible = [i for i,(label, _) in enumerate(states) if not hard or active is None or label in active]
    tags = states + [(x,None) for x in MODES]
    prefix = np.vstack((np.zeros(weights.shape[1]),np.cumsum(weights,axis=0)))
    ends, valleys = cut_points(pitch,energy,cfg)
    segments = []
    for idx,left in enumerate(ends[:-1]):
        for right in ends[idx+1:]:
            if right-left>cfg["max_segment_frames"]:
                break
            costs = prefix[right]-prefix[left]
            candidates = sorted(sorted(permissible,key=lambda i: (costs[i],i))[:cfg["max_states_per_segment"]]
                                + [len(states),len(states)+1])
            for state in candidates:
                label, octave = tags[state]
                nominal = centers[state] if state<len(states) else None
                penalty = cfg["segment_penalty"] * (0.35 if left in valleys else 1)
                if left==0:
                    penalty = 0
                segments.append(Segment(left,right,(label,octave,nominal),float(costs[state]+penalty)))
    return [(float(score),[segments[i] for i in path])
            for score,path in segment_top_k(segments,len(cents),lambda a,b:0,cfg["event_top_k"])]


def as_samples(centers, original_rate, original_length):
    edge_s = (centers[:-1]+centers[1:])/2
    return np.r_[0,np.clip(np.rint(edge_s*original_rate).astype(int),0,original_length),
                 original_length]


def note_objects(segments, edges, cents):
    notes, gestures = [], []
    for i,segment in enumerate(segments):
        a,b = segment.start,segment.end
        label, octave, nominal=segment.state
        if edges[a]>=edges[b]:
            continue
        identifier=f"note-{i}"
        notes.append({"id":identifier,"start_sample":int(edges[a]),"end_sample":int(edges[b]),
                      "swara":label if octave is not None else None,"saptak":octave,
                      "state":"proposed" if octave is not None else label.lower(),
                      "nominal_cents":float(nominal) if nominal is not None else None})
        v = cents[a:b]
        valid = v[np.isfinite(v)]
        if len(valid)>=4 and float(np.ptp(valid))>=65:
            delta=np.diff(valid)
            moving=delta[abs(delta)>8]
            if len(moving)>=2:
                consistency=abs(np.sign(moving).mean())
                cue = "glide-candidate" if consistency>=0.75 else "variable-pitch-candidate"
                gestures.append({"id":f"gesture-{i}","start_sample":int(edges[a]),
                                 "end_sample":int(edges[b]),"kind":cue,"members":[identifier],
                                 "status":"hypothesis"})
    return notes,gestures


def real_or_none(value):
    return float(value) if np.isfinite(value) else None


def frame_source(pitch, score, support, drone):
    if not np.isfinite(pitch):
        return "unresolved"
    if drone is not None and abs(1200*np.log2(pitch/drone))<65 and support>0.25:
        return "shared-unresolved"
    return "melody-candidate" if score>0 else "unresolved"


def create_route(obs,cfg,mode,drone=None):
    candidates,scores,gains,support=lattice(obs,cfg,mode,[] if drone is None else [drone])
    pitch,path=decode_trajectory(obs,candidates,scores,gains,support,cfg,drone,mode!="frame")
    return candidates,scores,gains,support,pitch,path


def analyze(x, original_rate, config, *, source_id, tonic=None, drone=None, grammar=None,
            tuning="equal", obs=None, route=None, hard_grammar=False, origin_sample=0,
            original_sample_count=None):
    obs=observe(x,original_rate,config) if obs is None else obs
    candidates,scores,gains,support,pitch,path=(
        create_route(obs,config,"adaptive",drone) if route is None else route
    )
    view_stop = origin_sample + obs.source_frames
    total = view_stop if original_sample_count is None else original_sample_count
    if not 0 <= origin_sample < view_stop <= total:
        raise ValueError("Analysis view lies outside the original source")
    identity = [config, source_id, original_rate, total, origin_sample, tonic, drone,
                sorted(grammar) if grammar is not None else None, tuning, hard_grammar]
    revision = sha256(json.dumps(identity,sort_keys=True,separators=(",",":")).encode()).hexdigest()
    stationary=anchors(obs,config)
    automatic=[]
    for i,anchor in enumerate(stationary):
        for shift in (0,-1,1):
            hz=anchor["frequency_hz"]*2**shift
            if 65<=hz<=720 and all(abs(1200*np.log2(hz/v["keyframes"][0][1]))>60 for v in automatic):
                automatic.append({"id":f"auto-{i}-{shift}","kind":"stationarity-candidate",
                                  "keyframes":[[0,hz]],"unscaled_score":anchor["stationarity_score"]})
    tonics=([{"id":"supplied-sa","kind":"user-confirmed","keyframes":tonic}] if tonic else [])+automatic
    boundaries=origin_sample+as_samples(obs.centers_s,original_rate,obs.source_frames)
    position=origin_sample+np.rint(obs.centers_s*original_rate).astype(int).clip(0,obs.source_frames-1)
    frames=[]
    for t,sample in enumerate(position):
        frames.append({"source_sample":int(sample),"pitch_hz":real_or_none(pitch[t]),
            "pitch_state":frame_source(pitch[t],scores[t,0],support[t],drone),
            "candidate_hz":obs.grid_hz[candidates[t]].tolist(),
            "candidate_scores":scores[t].tolist(),"foreground_residual_gain":gains[t].tolist()})
    alternatives=[]
    # Keep all tonic IDs. Materialize notation for at most two initial hypotheses per pass.
    for candidate in tonics[:2]:
        sa=tonic_path(obs.centers_s,candidate["keyframes"])
        cents=1200*np.log2(pitch/sa)
        paths=decode_notes(cents,pitch,obs.energy_db,config,tuning=tuning,active=grammar,hard=hard_grammar)
        for rank,(cost,segments) in enumerate(paths):
            notes,gestures=note_objects(segments,boundaries,cents)
            alternatives.append({"tonic_id":candidate["id"],"rank":rank,"path_cost":cost,
                "relative_cents":[real_or_none(c) for c in cents],"notes":notes,"gestures":gestures})
    output_tonics=[{**candidate,"keyframes":[[a+origin_sample/original_rate,b]
                   for a,b in candidate["keyframes"]]} for candidate in tonics]
    return {"schema":"mahasutra-science-0.2","analysis_revision":revision,"config_id":config["id"],
            "source":{"id":source_id,"rate_hz":original_rate,"frame_count":total,
                      "analysis_span":[origin_sample,view_stop],
                      "coordinate":"original-sample-index","mapping":"identity"},
            "tonic_candidates":output_tonics,"frames":frames,"alternatives":alternatives,
            "source_hypothesis":{"model":"anchored" if drone is not None else "neutral",
                                 "anchor_hz":drone,"unresolved_allowed":True},
            "grammar":{"kind":("hard-active-set" if hard_grammar else "soft-active-set") if grammar is not None else "neutral",
                       "active_swara":sorted(grammar) if grammar is not None else None},
            "rhythm":{"state":"unknown","anchors":[]},"composition":{"state":"unresolved"},
            "score_semantics":"uncalibrated-research-cost",
            "competing_source_anchors":stationary}
