"""Auditable distinction between observed pitch and inferred musical continuity."""
from bisect import bisect_left
from collections import Counter
from math import isfinite,log2


def analyze_support(packet,path,oracle_hz=None):
    decoded=path is not None
    if not decoded:
        path={"candidate_indexes":[None]*len(packet.frames),
              "relative_cents":[None]*len(packet.frames),"events":[]}
    track=path["candidate_indexes"]
    relative_cents=path["relative_cents"]
    if not len(track)==len(relative_cents)==len(packet.frames):
        raise ValueError("Path is not aligned to evidence")
    if oracle_hz is not None and len(oracle_hz)!=len(track):
        raise ValueError("Reference track is not aligned")
    rows=[]
    for i,(frame,j,cents) in enumerate(zip(packet.frames,track,relative_cents)):
        if j is None and cents is not None:
            raise ValueError("Missing selected acoustic candidate has derived pitch")
        if j is not None and not 0<=j<len(frame.candidates):
            raise ValueError("Interpretation invents a candidate index")
        chosen=frame.candidates[j] if j is not None else None
        status=("missing-observation" if frame.status=="preprocessing-missing" else
                "no-candidate" if not frame.candidates else
                "no-musical-path" if not decoded else
                "abstained" if chosen is None else
                "shared-source-ambiguous" if chosen.role=="shared" else "retained-candidate")
        record={"sample":frame.sample,"status":status,"matched_candidate":
                chosen.id if chosen else None,"candidate_roles":sorted({c.role for c in frame.candidates})}
        if oracle_hz is not None:
            reference=oracle_hz[i]
            compatible=lambda h: abs(1200*log2(h/reference))<=50
            if not isfinite(reference):
                reason="reference-unvoiced" if chosen is None else "false-voiced"
            elif not frame.candidates:
                reason="missing-observation"
            elif not any(compatible(c.hz) for c in frame.candidates):
                reason="candidate-omission"
            elif chosen is None:
                reason="eligible-frequency-abstained"
            elif not compatible(chosen.hz):
                reason="incorrect-candidate-selection"
            else:
                reason="frequency-supported-source-ambiguous" if chosen.role=="shared" else "frequency-supported"
            record["oracle_only_outcome"]=reason
        rows.append(record)
    samples=[r["sample"] for r in rows]
    events=[]
    for e in path["events"]:
        left=bisect_left(samples,e["start"])
        right=bisect_left(samples,e["end"],lo=left)
        span=rows[left:right]
        counts=Counter(r["status"] for r in span)
        events.append({"event":e["id"],"source_span":[e["start"],e["end"]],"frame_count":len(span),
                       "support_counts":dict(counts),
                       "has_inferred_or_missing_part":bool(sum(counts[s] for s in counts
                                                               if s!="retained-candidate"))})
    return {"musical_path_present":decoded,"frames":rows,"event_support":events,"omission_semantics":
            "Candidate omission requires a pitch reference; a nonempty list alone is not evidence of completeness."}
