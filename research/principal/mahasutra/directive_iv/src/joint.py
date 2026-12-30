"""Bounded exact-per-branch segmental inference over retained pitch hypotheses."""
from dataclasses import asdict
from fractions import Fraction
from itertools import product
from math import log

import numpy as np

from common import digest
from tonal_rhythm import K, Tonic, propagate, tihai

SWARA=("S","r","R","g","G","m","M","P","d","D","n","N")
COORD=np.arange(-12,25)


def kbest(segment_cost,n,k):
    """Exact when segment scores have no dependence on the previous label."""
    chart=[[] for _ in range(n+1)]
    chart[0]=[(0.,())]
    for end in range(1,n+1):
        options=[]
        for start,costs in segment_cost(end):
            for label in np.argsort(costs,kind="stable")[:k]:
                cost=costs[label]
                if not np.isfinite(cost):
                    continue
                for cumulative,segments in chart[start]:
                    options.append((float(cumulative+cost),segments+((int(start),end,int(label)),)))
        chart[end]=sorted(options)[:k]
    return chart[-1]


def clock(packet):
    samples=np.asarray([frame.sample for frame in packet.frames],dtype=np.int64)
    edges=np.r_[packet.start,(samples[:-1]+samples[1:]+1)//2,packet.end]
    return samples,edges


def read_candidates(packet,tonic,config,allow_rejected=True):
    samples,edges=clock(packet)
    centers,sa_sigma=tonic.evaluate(samples)
    count=len(samples)
    size=max((len(frame.candidates) for frame in packet.frames),default=0)
    hz=np.full((count,max(1,size)),np.nan)
    raw_cost=np.full(hz.shape,np.inf)
    sigma=np.full(hz.shape,config["sigma_cents"])
    for i,f in enumerate(packet.frames):
        ranked=sorted(range(len(f.candidates)),key=lambda j: (
            f.candidates[j].score is None,-(f.candidates[j].score or 0),j))
        gated={item[2] for item in f.ledger if item[0] in {"voicing","confidence"}}
        for rank,j in enumerate(ranked):
            c=f.candidates[j]
            hz[i,j]=c.hz
            if c.role in {"drone","other"} or f.status=="unvoiced":
                continue
            if not allow_rejected and (f.selected is None or f.selected!=c.id):
                continue
            cost=config["candidate_rank_weight"]*rank
            if c.id in gated:
                cost+=config["rejected_energy_cost"]
            elif f.status=="ambiguous" and f.selected is None:
                cost+=0.38
            if c.role=="shared":
                cost+=0.85
            raw_cost[i,j]=cost
            if c.sigma_log_hz is not None and np.isfinite(sa_sigma[i]):
                sigma[i,j]=max(config["sigma_cents"],propagate(c.sigma_log_hz,sa_sigma[i],0))
    return (K*(np.log(hz)-centers[:,None]),hz,raw_cost,sigma,edges)


def branch(packet,tonic,profile,rhythm,config,*,allow_rejected=True,bridges=True):
    if not packet.frames:
        return []
    cents,hz,raw,sigma,edges=read_candidates(packet,tonic,config,allow_rejected)
    n=len(cents)
    acoustic_index=raw.argmin(axis=1)
    okay=np.isfinite(raw.min(axis=1))
    guide=np.where(okay,cents[np.arange(n),acoustic_index],np.nan)
    samples=np.array([f.sample for f in packet.frames])
    vel=np.r_[0,np.divide(np.diff(guide),np.diff(samples)/packet.rate)]
    fast=np.isfinite(vel)&(abs(vel)>=config["movement_cents_per_s"])
    direction=np.sign(np.nan_to_num(vel))
    nominal=np.repeat((100*COORD)[None,:],n,axis=0).astype(float)
    if profile:
        for j,key in enumerate(COORD):
            p=profile.get("offsets",{}).get(SWARA[key%12],{})
            nominal[:,j]+=np.where(direction>0,p.get("up",p.get("neutral",0)),
                          np.where(direction<0,p.get("down",p.get("neutral",0)),p.get("neutral",0)))
    error=(cents[:,:,None]-nominal[:,None,:])/sigma[:,:,None]
    local=np.where(np.isfinite(error),np.minimum(config["max_cost_per_frame"],0.5*error**2)
                   + raw[:,:,None],np.inf)
    best=local.argmin(axis=1)
    note_cost=np.min(local,axis=1)
    note_cost=np.where(np.isfinite(note_cost),note_cost,2.6)+0.19*fast[:,None]
    unresolved=np.where(okay,1.27,0.09)
    bridge=np.where(okay,.63+.4*np.minimum(raw.min(axis=1),2),2.5)
    weights=np.column_stack((note_cost,unresolved,bridge))
    weight_per_frame=np.diff(edges)/packet.rate/(config["minimum_step_ms"]/1000)
    prefix=np.vstack((np.zeros(weights.shape[1]),np.cumsum(weights*weight_per_frame[:,None],axis=0)))
    motion=np.r_[0,np.cumsum(fast)]
    # Candidate cut cost uses articulation, not a requirement that attacks coincide with beats.
    onsets=np.array([f.onset for f in packet.frames])
    ctx=np.zeros(weights.shape[1])
    if profile:
        active=set(profile["active"])
        ctx[:len(COORD)]=[config["raga_event_cap"]*(-1 if SWARA[x%12] in active else 1)
                         for x in COORD]
    phase=np.zeros(n)
    if rhythm:
        sub=float(1/Fraction(rhythm.layakari))
        for i in range(n):
            q=float(rhythm.beat(int(edges[i])))/sub
            phase[i]=config["rhythm_event_cap"]*min(1,2*abs(q-round(q)))

    def options(end):
        start_min=int(np.searchsorted(edges,(edges[end]-packet.rate*config["max_duration_s"]),
                                      side="left"))
        starts=np.arange(min(start_min,end-1),end)
        summ=prefix[end]-prefix[starts]
        length=(edges[end]-edges[starts])/packet.rate
        cut=np.where(starts==0,0,config["cut_cost"]*(1-.70*onsets[starts]))
        summ+=cut[:,None]
        summ[:,:len(COORD)]+=np.where(length<config["short_note_s"],.45,0)[:,None]+ctx[:len(COORD)]
        summ[:,:len(COORD)]+=phase[starts,None]
        has_motion=(motion[end]-motion[starts])>=np.maximum(2,.37*(end-starts))
        summ[:,-1]=np.where(bridges&has_motion&(length<=config["max_bridge_s"]),summ[:,-1],np.inf)
        return zip(starts,summ)

    raw_paths=kbest(options,n,config["options_per_branch"])
    output=[]
    for cost,path in raw_paths:
        events=[]
        track=[None]*n
        relative=[None]*n
        for idx,(a,b,j) in enumerate(path):
            label=int(COORD[j]) if j<len(COORD) else None
            state="nucleus" if label is not None else "bridge" if j==len(COORD)+1 else "unresolved"
            event={"id":f"event-{idx}","start":int(edges[a]),"end":int(edges[b]),"state":state,
                   "coordinate":label,"swara":SWARA[label%12] if label is not None else None,
                   "register":label//12 if label is not None else None,
                   "boundary_support":[int(samples[a]),int(samples[b-1])],
                   "boundary_uncertainty":"neighboring ranked path comparison; no calibrated interval",
                   "rhythm":None if rhythm is None else rhythm.place(int(edges[a]))}
            for i in range(a,b):
                c=best[i,j] if label is not None else acoustic_index[i]
                if state!="unresolved" and np.isfinite(raw[i,c]):
                    track[i]=int(c)
                    relative[i]=float(cents[i,c])
            if label is not None:
                observed=[relative[i] for i in range(a,b) if relative[i] is not None]
                vals=nominal[a:b,j]
                event["intonation"]={"target_cents":float(np.median(vals)),
                    "target_range_cents":[float(vals.min()),float(vals.max())],
                    "observed_cents":float(np.median(observed)) if observed else None,
                    "semantics":"contextual inference target; not a Shruti classification"}
            events.append(event)
        gestures=descriptive_gestures(packet,guide,events,vel)
        output.append({"cost":cost+tonic.branch_cost,"tonic":tonic.id,
                       "raga":profile["id"] if profile else "unknown",
                       "rhythm":rhythm.id if rhythm else "unknown","events":events,
                       "candidate_indexes":track,"relative_cents":relative,"gestures":gestures,
                       "tihai_candidates":tihai([e["start"] for e in events if e["swara"]],rhythm)
                                          if rhythm else []})
    return output


def descriptive_gestures(packet,guide,events,velocity):
    samples=np.array([f.sample for f in packet.frames])
    gestures=[]
    # Contour descriptors may cross the segment boundaries.
    active=np.isfinite(velocity)&(abs(velocity)>1450)
    change=np.flatnonzero(np.diff(np.r_[False,active,False]))
    for a,b in zip(change[::2],change[1::2]):
        if b-a<2:
            continue
        left=int(samples[max(0,a-1)])
        right=int(samples[b]) if b<len(samples) else packet.end
        motions=velocity[a:b]
        members=[e["id"] for e in events if max(left,e["start"])<min(right,e["end"])]
        kind="directional-motion" if abs(np.sign(motions).mean())>=.75 else "changing-direction"
        gestures.append({"id":f"gesture-{len(gestures)}","start":left,"end":right,
                         "kind":kind,"label":None,"members":members})
    # A window with multiple reversals is a descriptive oscillation, regardless of its notation.
    for a in range(0,len(guide)-7,7):
        trace=guide[a:a+8]
        if np.isfinite(trace).all() and np.ptp(trace)>=55:
            delta=np.diff(trace)
            if np.sum(delta[1:]*delta[:-1] < -80)>=2:
                left=int(samples[a])
                right=int(samples[a+8]) if a+8<len(samples) else packet.end
                gestures.append({"id":f"gesture-{len(gestures)}","start":left,"end":right,
                    "kind":"oscillatory-motion","label":None,
                    "members":[e["id"] for e in events if max(left,e["start"])<min(right,e["end"])]})
    return gestures


def tonic_candidates(packet,sa=None):
    if sa is not None:
        return [Tonic("supplied",((packet.start,sa,0.),),"user-confirmed")]
    values=[]
    for candidate in packet.drones[:2]:
        for scale in (1,.5,2):
            target=candidate.hz*scale
            if 70<=target<=480 and all(abs(K*log(target/t.anchors[0][1]))>=60 for t in values):
                values.append(Tonic(f"{candidate.id}-{scale}",((packet.start,target,None),),
                                    "drone-derived",0 if scale==1 else .24))
    return values


def infer(packet,tonics,profiles,rhythms,config,*,allow_rejected=True,bridges=True):
    pairs=list(product([None,*profiles],[None,*rhythms]))
    all_options=[(t,p,r) for p,r in pairs for t in tonics]
    retained=[]
    for t,p,r in all_options[:config["branch_limit"]]:
        retained.extend(branch(packet,t,p,r,config,allow_rejected=allow_rejected,bridges=bridges))
    retained.sort(key=lambda r:r["cost"])
    neutral=next((i for i,row in enumerate(retained) if row["raga"]==row["rhythm"]=="unknown"),None)
    return {"schema":"mahasutra-interpretations-iv-1","evidence_sha256":digest(packet.record()),
            "score_semantics":"unnormalized additive cost; no posterior",
            "tonics":[asdict(t) for t in tonics],"alternatives":retained,"neutral_index":neutral,
            "branches_omitted":max(0,len(all_options)-config["branch_limit"]),
            "status":"interpreted" if retained else "unresolved-no-tonic-or-frames"}
