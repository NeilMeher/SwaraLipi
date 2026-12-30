"""Source-linked research interpretation, correction and notation rendering."""
from copy import deepcopy
from dataclasses import replace

from common import digest
from evidence import Candidate
from joint import SWARA,infer,tonic_candidates

DEVANAGARI=dict(zip("SRGMPDN",("सा","रे","ग","म","प","ध","नि")))


def symbol(event,style):
    note=event["swara"]
    if note is None:
        return "?" if event["state"]=="unresolved" else "↝"
    register=event["register"]
    if style=="roman":
        return f"{note}({register:+d})"
    base=DEVANAGARI["M" if note in {"m","M"} else note.upper()]
    if style=="paluskar-preview":
        # Balbharati edition, ch. 7. Unicode combining marks are approximations.
        if note in "rgdn":
            base={"r":"र्","g":"ग्","d":"ध्","n":"न्"}[note]
        elif note=="M":
            base="मा"
        if register:
            base+=("\u0307" if register<0 else "\u030d")*abs(register)
        return base
    # Bhatkhande marks are portable approximations; annotations contain exact labels.
    if note in "rgdn":
        base+="\u0332"
    if note=="M":
        base+="\u030d"
    if register<0:
        base+="\u0323"*(-register)
    elif register>0:
        base+="\u0307"*register
    return base


def notation(path,evidence,style="roman"):
    if style not in {"roman","bhatkhande-preview","paluskar-preview"}:
        raise ValueError("Unknown notation display")
    title={"roman":"Roman Sargam","bhatkhande-preview":"Bhatkhande-oriented preview",
           "paluskar-preview":"Paluskar-oriented preview (Balbharati edition; editorial timing)"}
    rows=[{"id":e["id"],"start":e["start"],"end":e["end"],
           "swara":e["swara"],"register":e["register"],"state":e["state"],
           "glyph":symbol(e,style),"rhythm":e.get("rhythm")}
          for e in path["events"]]
    text=[title[style],"Original seconds and source samples. ? unresolved, ↝ bridge. Tempo labels are hypotheses.",""]
    for row in rows:
        a=row["start"]/evidence.rate
        b=row["end"]/evidence.rate
        rhythm=row["rhythm"]
        q=f" | q={rhythm['matra']}" if rhythm else ""
        text.append(f"{row['id']} | {a:.4f}–{b:.4f} s | {row['glyph']}{q}")
    return {"style":style,"recording":evidence.recording,"rows":rows,"text":"\n".join(text)+"\n",
            "projection_loss":["continuous candidates","ranked alternatives","gesture topology","manual edits provenance"]}


def note_identity(node):
    return (node["start"],node["end"],node["coordinate"])


def tile(events,start,end):
    if not events or events[0]["start"]!=start or events[-1]["end"]!=end:
        raise ValueError("Edited events must cover the analysis window")
    if any(e["start"]>=e["end"] for e in events) or any(
            a["end"]!=b["start"] for a,b in zip(events,events[1:])
    ):
        raise ValueError("Edited events must form nonoverlapping half-open spans")
    if len({e["id"] for e in events})!=len(events):
        raise ValueError("Duplicate edited event ID")


def relabel(node,coordinate):
    node["coordinate"]=coordinate
    node["swara"]=SWARA[coordinate%12]
    node["register"]=coordinate//12
    node["state"]="nucleus"
    node.pop("intonation",None)


def apply_edits(packet,interpretation,commands,config,*,profiles=(),rhythms=()):
    """Replay ordered user edits on derived data, with immutable evidence and explicit conflicts."""
    output=deepcopy(interpretation)
    expected=digest(packet.record())
    if output["evidence_sha256"]!=expected:
        raise ValueError("Edit parent evidence mismatch")
    if not output["alternatives"]:
        raise ValueError("Issue a confirmed Sa before editing an unresolved graph")
    active=output["alternatives"][0]
    locks={}
    history=[]
    acoustic_input=packet
    current_tonics=None
    for index,command in enumerate(commands):
        command=dict(command)
        action=command["op"]
        if action in {"set_sa","select_source_candidate"}:
            planned=acoustic_input
            if action=="set_sa":
                next_tonics=tonic_candidates(planned,float(command["hz"]))
            else:
                next_tonics=current_tonics
                sample=int(command["sample"])
                item=str(command["candidate"])
                selected=[]
                seen=False
                for frame in acoustic_input.frames:
                    if frame.sample==sample:
                        if item not in {c.id for c in frame.candidates}:
                            raise ValueError("Unknown source candidate")
                        others=tuple(c if c.id==item else replace(c,role="other") for c in frame.candidates)
                        chosen=tuple(replace(c,role="melody") if c.id==item else c for c in others)
                        frame=replace(frame,candidates=chosen,selected=item,status="observed",
                                      ledger=frame.ledger+(("user","source-confirmed",item),))
                        seen=True
                    selected.append(frame)
                if not seen:
                    raise ValueError("Unknown source sample")
                planned=replace(acoustic_input,frames=tuple(selected))
            if next_tonics is None:
                from tonal_rhythm import Tonic
                next_tonics=[Tonic(row["id"],tuple(map(tuple,row["anchors"])),row["status"],
                                   row["branch_cost"]) for row in output["tonics"]]
            recover_weak=output.get("workstation_policy",{}).get("allow_rejected",False)
            new=infer(planned,next_tonics,profiles,rhythms,config,allow_rejected=recover_weak)
            new["workstation_policy"]={"allow_rejected":recover_weak}
            if not new["alternatives"]:
                raise ValueError("Correction has no feasible interpretation")
            made=new["alternatives"][0]
            if not set(locks.values())<=set(map(note_identity,made["events"])):
                raise ValueError("Correction conflicts with confirmed event lock")
            for e in made["events"]:
                if note_identity(e) in locks.values():
                    e["confirmed"]=True
            locks={e["id"]:note_identity(e) for e in made["events"] if e.get("confirmed")}
            acoustic_input,current_tonics,output,active=planned,next_tonics,new,made
            output["working_evidence_sha256"]=output["evidence_sha256"]
            output["evidence_sha256"]=expected
            invalidates=["relative_pitch","segments","gesture_interpretation","notation","review"]
            if action=="select_source_candidate":
                invalidates.insert(0,"selected_candidate_interpretation")
        elif action=="select_alternative":
            selected=output["alternatives"][int(command["rank"])]
            if not set(locks.values())<=set(map(note_identity,selected["events"])):
                raise ValueError("Alternative conflicts with confirmed event lock")
            locks={e["id"]:note_identity(e) for e in selected["events"] if note_identity(e) in locks.values()}
            active=selected
            invalidates=["notation","review"]
        elif action=="label_gesture":
            g=next(g for g in active["gestures"] if g["id"]==command["id"])
            g.update(label=command["label"],user_confirmed=True)
            invalidates=["notation","review"]
        else:
            events=active["events"]
            pos=next(i for i,e in enumerate(events) if e["id"]==command["id"])
            event=events[pos]
            if action=="lock":
                locks[event["id"]]=note_identity(event)
                event["confirmed"]=True
            elif action=="reopen":
                locks.pop(event["id"],None)
                event["confirmed"]=False
            else:
                affected=[event]
                if action in {"move_boundary","merge"}:
                    if pos+1==len(events):
                        raise ValueError("No adjoining event")
                    affected.append(events[pos+1])
                if any(e["id"] in locks for e in affected):
                    raise ValueError("Reopen the affected confirmed event before editing")
                if action=="change_note":
                    relabel(event,int(command["coordinate"]))
                elif action=="move_boundary":
                    event["end"]=events[pos+1]["start"]=int(command["sample"])
                elif action=="split":
                    boundary=int(command["sample"])
                    right={**event,"id":f"split-{index}","start":boundary}
                    event["end"]=boundary
                    events[pos+1:pos+1]=[right]
                elif action=="merge":
                    event["end"]=events[pos+1]["end"]
                    events.pop(pos+1)
                else:
                    raise ValueError("Unavailable edit operation")
                for e in events:
                    # Edited geometry invalidates node-specific derived summaries.
                    e.pop("intonation",None)
                    e["rhythm"]=None
                    e["boundary_support"]=None
                    e["boundary_uncertainty"]="manual revision; support requires reconciliation"
                for g in active["gestures"]:
                    g["members"]=[e["id"] for e in events if max(e["start"],g["start"])<min(e["end"],g["end"])]
                active["tihai_candidates"]=[]
                active["manual_geometry"]=True
            tile(events,packet.start,packet.end)
            invalidates=["notation","review","derived event summaries"]
        history.append({"index":index,"command":command,"invalidated":invalidates,
                        "actor":command.get("actor","local-research-user")})
    return {"parent_sha256":digest(interpretation),"evidence_sha256":expected,"history":history,
            "acoustic_reextracted":False,"selected_interpretation":active,
            "working_evidence":acoustic_input.record() if acoustic_input is not packet else None,
            "revision":digest([expected,history,active])}


def review(tracks,limit=12):
    if not tracks:
        return []
    first=tracks[0]
    queue=[]
    for event in first["events"]:
        opinions=[]
        for alt in tracks[1:]:
            overlaps=[(min(e["end"],event["end"])-max(e["start"],event["start"]),e["coordinate"])
                      for e in alt["events"] if min(e["end"],event["end"])>max(e["start"],event["start"])]
            opinions.append(max(overlaps,key=lambda row:row[0])[1] if overlaps else None)
        disagreement=sum(x!=event["coordinate"] for x in opinions)/max(1,len(opinions))
        priority=float(disagreement)+(0.8 if event["coordinate"] is None else 0)
        queue.append({"id":event["id"],"start":event["start"],"end":event["end"],"priority":priority,
                      "alternative_disagreement":disagreement,"status":"suggested review, uncalibrated"})
    return sorted(queue,key=lambda item:(-item["priority"],item["start"]))[:limit]
