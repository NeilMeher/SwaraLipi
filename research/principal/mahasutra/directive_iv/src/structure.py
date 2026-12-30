"""Small reversible motif/phrase grouping over source-linked note candidates."""
from collections import defaultdict


def hierarchy(path,packet):
    notes=[e for e in path["events"] if e["coordinate"] is not None]
    buckets=defaultdict(list)
    for i in range(len(notes)-2):
        group=notes[i:i+3]
        if (group[-1]["end"]-group[0]["start"])/packet.rate>2.25:
            continue
        key=tuple(n["coordinate"]-group[0]["coordinate"] for n in group)
        buckets[key].append({"start":group[0]["start"],"end":group[-1]["end"],
                             "members":[n["id"] for n in group]})
    motifs=[]
    for relative,occurrences in sorted(buckets.items()):
        # Each candidate requires at least two nonoverlapping occurrences.
        used=[]
        for occurrence in occurrences:
            if not used or occurrence["start"]>=used[-1]["end"]:
                used.append(occurrence)
        if len(used)>=2:
            motifs.append({"relative_pitch_steps":relative,"occurrences":used,
                           "authority":"shape-recognition heuristic"})
    return {"frame_clock":"original source samples","trajectory_ref":"candidate_indexes",
            "event_ids":[e["id"] for e in path["events"]],"gesture_ids":[g["id"] for g in path["gestures"]],
            "motif_family_candidates":motifs,"candidate_phrase_groups":[
                {"start":occurrence["start"],"end":occurrence["end"],"members":occurrence["members"],
                 "state":"unverified"} for motif in motifs for occurrence in motif["occurrences"]],
            "section":"unresolved","composition":"unresolved"}
