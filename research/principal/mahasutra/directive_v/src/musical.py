"""Tonic-conditional notes with separately ranked context and acoustic support."""
from copy import deepcopy
from dataclasses import asdict, replace
from math import log2

import numpy as np

from setup_v import IV, read
from joint import COORD, SWARA, branch, clock, descriptive_gestures, kbest, read_candidates, tonic_candidates
from tonal_rhythm import Tonic

BASE = read(IV / "configs/decoder.json")


def offset_to(a, b):
    """Integer octave offset only when anchor trajectories differ by a constant octave."""
    samples = sorted({s for t in (a, b) for s, _, _ in t.anchors})
    a_log, _ = a.evaluate(samples)
    b_log, _ = b.evaluate(samples)
    octaves = (b_log-a_log)/np.log(2)
    k = int(round(octaves[0]))
    return k if np.allclose(octaves, k, rtol=0, atol=1e-8) else None


def tonic_model(tonics, supplied=None, provenance=None):
    groups = []
    for tonic in tonics:
        group = next((g for g in groups if offset_to(g[0], tonic) is not None), None)
        if group is None:
            groups.append([tonic])
        else:
            group.append(tonic)
    result = []
    for i, group in enumerate(groups):
        representative = group[0]
        for t in group:
            result.append({**asdict(t), "pitch_class_group": f"pc-{i}",
                           "octave_relative_to_group_reference": offset_to(representative, t),
                           "octave_status": "user-confirmed" if t.id == supplied else "conditional",
                           "provenance": (provenance or {}).get(t.id,{"method": t.status})})
    return groups, result


def boundary_support(guide, onset, samples, rate, config):
    """Use robust short flanks for a change and retain explicit articulation evidence."""
    scores = np.asarray(onset, dtype=float).copy()
    for i in range(1, len(guide)):
        for reach_s in (.024, .045):
            left = np.searchsorted(samples, samples[i]-round(rate*reach_s))
            right = np.searchsorted(samples, samples[i]+round(rate*reach_s), side="right")
            a = guide[left:i]
            b = guide[i:right]
            a, b = a[np.isfinite(a)], b[np.isfinite(b)]
            if min(len(a),len(b)) < 2:
                continue
            x, y = np.median(a), np.median(b)
            jump = abs(x-y)
            spread = max(np.ptp(a),np.ptp(b))
            if jump >= config["min_boundary_change_cents"] and spread < .45*jump:
                strength = min(1.,(jump-spread)/170)
                scores[i] = max(scores[i], strength)
    return np.clip(scores,0.,1.)


def segment(packet, tonic, config, *, boundary_mode, allow_rejected=False):
    """Common energy scale. No prior contributes pitch or stabilizes an empty nucleus."""
    if not packet.frames:
        return []
    uniform = replace(tonic,anchors=tuple((s,h,None) for s,h,_ in tonic.anchors),branch_cost=0)
    if boundary_mode == "predecessor":
        return branch(packet,uniform,None,None,BASE,allow_rejected=allow_rejected)
    if boundary_mode not in {"multiscale","articulation"}:
        raise ValueError("Invalid boundary mode")
    cents, hz, raw, sigma, edges = read_candidates(packet,uniform,BASE,allow_rejected)
    # A fixed relative lattice and cost scale isolate the experiment from larger SD rewards.
    n = len(cents)
    samples, _ = clock(packet)
    row = np.arange(n)
    acoustic_index = raw.argmin(axis=1)
    eligible = np.isfinite(raw.min(axis=1))
    guide = np.where(eligible,cents[row,acoustic_index],np.nan)
    velocity = np.r_[np.nan, np.diff(guide)/(np.diff(samples)/packet.rate)]
    fast = np.isfinite(velocity) & (abs(velocity) >= config["resolve_direction_threshold"])
    onsets = np.array([f.onset for f in packet.frames])
    boundaries = boundary_support(guide,onsets,samples,packet.rate,config) if boundary_mode=="multiscale" else onsets
    with np.errstate(invalid="ignore"):
        residual = (cents[:,:,None]-100*COORD[None,None,:])/sigma[:,:,None]
        local = np.where(np.isfinite(residual),np.minimum(BASE["max_cost_per_frame"],.5*residual**2)
                         + raw[:,:,None],np.inf)
    per_note = np.min(local,axis=1)
    best = local.argmin(axis=1)
    per_note = np.where(np.isfinite(per_note),per_note,1.65)+.29*fast[:,None]
    unresolved = np.where(eligible,1.32,.08)
    bridge = np.where(eligible,.62+.40*np.minimum(raw.min(axis=1),2.),2.5)
    all_costs = np.column_stack((per_note,unresolved,bridge))
    time = np.diff(edges)/packet.rate/(BASE["minimum_step_ms"]/1000)
    prefix = np.vstack((np.zeros(all_costs.shape[1]),np.cumsum(all_costs*time[:,None],axis=0)))
    motion_counts = np.r_[0,np.cumsum(fast)]
    support_counts = np.r_[0,np.cumsum(eligible)]
    close = np.r_[np.zeros((1,len(COORD)),dtype=int),
                 np.cumsum(per_note < 1.3,axis=0)]

    def options(end):
        limit = int(np.searchsorted(edges,edges[end]-packet.rate*BASE["max_duration_s"]))
        starts = np.arange(min(limit,end-1),end)
        durations = (edges[end]-edges[starts])/packet.rate
        counts = end-starts
        costs = prefix[end]-prefix[starts]
        cut = BASE["cut_cost"]*(1-config["cut_discount"]*boundaries[starts])
        costs += np.where(starts==0,0.,cut)[:,None]
        costs[:,:len(COORD)] += np.where(durations<BASE["short_note_s"],config["short_note_cost"],0.)[:,None]
        valid = (support_counts[end]-support_counts[starts]) >= config["min_supported_fraction"]*counts
        stable = close[end]-close[starts] >= np.minimum(2,counts)[:,None]
        costs[:,:len(COORD)] = np.where(valid[:,None]&stable,costs[:,:len(COORD)],np.inf)
        moving = motion_counts[end]-motion_counts[starts] >= np.maximum(2,.42*counts)
        costs[:,-1] = np.where(moving&(durations<=BASE["max_bridge_s"]),costs[:,-1],np.inf)
        return zip(starts,costs)

    output=[]
    for cost, steps in kbest(options,n,BASE["options_per_branch"]):
        chosen = [None]*n
        relative = [None]*n
        events = []
        for m,(a,b,j) in enumerate(steps):
            tonal = j < len(COORD)
            label = int(COORD[j]) if tonal else None
            state = "nucleus" if tonal else "bridge" if j==len(COORD)+1 else "unresolved"
            for i in range(a,b):
                index = int(best[i,j] if tonal else acoustic_index[i])
                if state!="unresolved" and np.isfinite(raw[i,index]):
                    chosen[i] = index
                    relative[i] = float(cents[i,index])
            observed = [x for x in relative[a:b] if x is not None]
            events.append({"id":f"event-{m}","start":int(edges[a]),"end":int(edges[b]),"state":state,
                           "coordinate":label,"swara":SWARA[label%12] if tonal else None,
                           "register":label//12 if tonal else None,
                           "boundary_support":[int(samples[a]),int(samples[b-1])],
                           "boundary_uncertainty":"candidate chart; no calibrated interval",
                           "intonation":{"target_cents":100*label,"observed_cents":float(np.median(observed)),
                                         "semantics":"relative target given tonic"} if tonal and observed else None,
                           "rhythm":None})
        output.append({"cost":cost,"tonic":tonic.id,"raga":"unknown","rhythm":"unknown","events":events,
                       "candidate_indexes":chosen,"relative_cents":relative,
                       "gestures":descriptive_gestures(packet,guide,events,velocity),"tihai_candidates":[]})
    return output


def shifted_path(path, tonic_id, octave_shift):
    """Change reference convention and preserve sample boundaries and F0 indices."""
    shifted = deepcopy(path)
    delta = -12*octave_shift
    shifted["tonic"] = tonic_id
    shifted["relative_cents"] = [x+100*delta if x is not None else None for x in path["relative_cents"]]
    for e in shifted["events"]:
        if e["coordinate"] is not None:
            e["coordinate"] += delta
            e["register"] = e["coordinate"]//12
            for key in ("target_cents","observed_cents","target_range_cents"):
                if e.get("intonation") and e["intonation"].get(key) is not None:
                    val=e["intonation"][key]
                    e["intonation"][key]=[x+100*delta for x in val] if isinstance(val,list) else val+100*delta
    return shifted


def bounded_context(path, profiles, n, config):
    """Gross correction in [-B,B]; a pairwise margin >2B is immune."""
    labels = [e["swara"] for e in path["events"] if e["swara"] is not None]
    if not labels:
        return 0.,None
    B = n*config["max_context_per_frame"]
    options = []
    for profile in profiles:
        name, vocabulary = profile["id"], set(profile["active"])
        fit = sum(1 if swara in vocabulary else -1 for swara in labels)/len(labels)
        options.append((B*fit*profile.get("weight",1.), name))
    if not options:
        return 0.,None
    # Preserve the neutral route and don't infer a categorical Raga from scale fit.
    influence, name = max(options,key=lambda x:x[0])
    return (influence,name) if influence>0 else (0.,None)


def analyze(packet, config, *, sa=None, supplied=None, hypotheses=None, profiles=(),
            allow_rejected=False, mode=None, provenance=None):
    proposals = list(hypotheses) if hypotheses is not None else tonic_candidates(packet,sa)
    if sa is not None:
        supplied = "supplied"
    if supplied is not None and supplied not in {t.id for t in proposals}:
        raise ValueError("Missing supplied Sa in tonic hypotheses")
    if len({t.id for t in proposals})!=len(proposals):
        raise ValueError("Tonic ids must be unique")
    if any(not np.isfinite(p.get("weight",1.)) or not 0<=p.get("weight",1.)<=1. for p in profiles):
        raise ValueError("Context weights must be in [0,1]")
    if supplied is not None:
        proposals.sort(key=lambda t: t.id!=supplied)
    groups, tonics = tonic_model(proposals[:config["max_tonics"]], supplied, provenance)
    alternatives=[]
    for k,group in enumerate(groups):
        ref=group[0]
        paths=segment(packet,ref,config,boundary_mode=mode or config["boundary_mode"],allow_rejected=allow_rejected)
        for hyp in group:
            shift=offset_to(ref,hyp)
            for index,path in enumerate(paths):
                row=shifted_path(path,hyp.id,shift)
                reward, hint = bounded_context(row,profiles,len(packet.frames),config)
                row.update(id=f"{hyp.id}:{index}",group=f"pc-{k}",neutral_cost=row["cost"],
                           contextual_adjustment=-reward,contextual_rank_cost=row["cost"]-reward,
                           context_hint=hint,conditioned_on=hyp.id)
                alternatives.append(row)
    acoustic=sorted(alternatives,key=lambda a:a["neutral_cost"])
    contextual=sorted(alternatives,key=lambda a:a["contextual_rank_cost"])
    confirmed = [p for p in contextual if p["tonic"]==supplied]
    eligible = [p for p in acoustic if any(i is not None for i in p["candidate_indexes"])]
    selection = next((p for p in confirmed if any(i is not None for i in p["candidate_indexes"])),None)
    status="confirmed" if selection else "unknown-tonic" if not groups else "no-supported-path"
    if supplied is None and eligible:
        first=eligible[0]
        rival=next((p for p in eligible if p["group"]!=first["group"]),None)
        gap=(rival["neutral_cost"]-first["neutral_cost"]) if rival else None
        if gap is not None and gap<=config["min_class_gap_per_frame"]*len(packet.frames):
            status="pitch-class-unresolved"
        else:
            status="register-unresolved"
            # A pitch class representative is a display convention. Exported register stays null.
            selection=first
    return {"tonics":tonics,"alternatives":contextual,"absolute_path_id":selection["id"] if status=="confirmed" else None,
            "display_path_id":selection["id"] if selection else None,
            "acoustic_path_id":acoustic[0]["id"] if acoustic else None,"tonic_status":status,
            "hypotheses_omitted":max(0,len(proposals)-config["max_tonics"]),
            "score_semantics":"uncalibrated costs on a common scale; grouped paths are conditional"}
