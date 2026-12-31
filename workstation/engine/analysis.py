"""Connect original-clock acoustics to a revisable musical and notation graph."""
from copy import deepcopy
from dataclasses import replace
from fractions import Fraction
from math import ceil, floor, isfinite
from statistics import median

from backends import sha,canonical,to_packet,validate
from engine_v import compile_document
from evidence import Candidate,Frame
from tonal_rhythm import Rhythm,tihai
from workstation import symbol

SCHEMA="swaralipi-analysis-v1"
UPSTREAM={"set_sa","select_source_candidate","confirm_pitch"}
CONTEXT={"set_rhythm","set_raga_profile","mark_region","set_target","set_section"}
GEOMETRY={"change_note","move_boundary","split","merge","label_gesture","lock","reopen","insert_note","clear_note"}


def clone_source_pitch(packet,edits):
    overrides={}
    for edit in edits:
        if edit["op"]=="confirm_pitch":
            if type(edit["sample"]) is not int or type(edit["hz"]) not in (int,float) or not isfinite(edit["hz"]) or edit["hz"]<=0:
                raise ValueError("A manual pitch needs a native sample and positive finite Hz")
            overrides[edit["sample"]]=edit["hz"]
    if not overrides:
        return packet
    work=[]
    for frame in packet.frames:
        if frame.sample not in overrides:
            work.append(frame)
        else:
            manual=Candidate("__user_hz__",overrides[frame.sample],None,"melody")
            others=tuple(replace(c,role="other") for c in frame.candidates if c.id!="__user_hz__")
            work.append(Frame(frame.sample,(manual,*others),"observed",manual.id,
                              (("user","manually confirmed frequency",manual.id),),frame.onset))
    if not set(overrides)<={f.sample for f in packet.frames}:
        raise ValueError("Manual pitch must refer to a measured frame coordinate")
    return replace(packet,frames=tuple(work))


def add_tonal_views(selected,artifact):
    if selected is None:
        return [],[]
    points=artifact["continuous"]
    cursor=0
    out=[]
    for event in selected["events"]:
        while cursor<len(points) and points[cursor]["sample"]<event["start"]:
            cursor+=1
        values=[]
        j=cursor
        while j<len(points) and points[j]["sample"]<event["end"]:
            if points[j]["conditional_cents"] is not None:
                values.append(points[j]["conditional_cents"])
            j+=1
        cursor=j
        target=(event.get("intonation") or {}).get("target_cents")
        out.append({"event":event["id"],"start":event["start"],"end":event["end"],"count":len(values),
                    "median_cents":median(values) if values else None,"min_cents":min(values) if values else None,
                    "max_cents":max(values) if values else None,"target_cents":target,
                    "median_deviation_cents":median(values)-target if values and target is not None else None,
                    "status":"conditional observed intonation" if values else "unresolved"})
    return out,points


def rapid_phrases(selected,rate):
    if selected is None:
        return []
    groups=[]
    group=[]
    def flush():
        if len(group)>=3:
            ts=(group[-1]["end"]-group[0]["start"])/rate
            coordinates=[e["coordinate"] for e in group]
            groups.append({"start":group[0]["start"],"end":group[-1]["end"],"members":[e["id"] for e in group],
                           "events_per_second":len(group)/ts,
                           "directions":[int(a<b)-int(a>b) for a,b in zip(coordinates,coordinates[1:])],
                           "status":"rapid movement hypothesis; Taan unverified"})
    for note in selected["events"]:
        if note["coordinate"] is None or (note["end"]-note["start"])/rate>.16:
            flush()
            group=[]
        else:
            group.append(note)
    flush()
    return groups


def extract_rhythm(value,source,selected):
    if value is None:
        return {"status":"unknown","cycles":[],"event_positions":{},"tihai":[]}
    if value.get("mode")=="free":
        return {"status":"user marked free rhythm","cycles":[],"event_positions":{},"tihai":[]}
    rate=source["sample_rate"]
    sam=value["sam"]
    if type(sam) is not int or not 0<=sam<source["sample_count"]:
        raise ValueError("Sam must be on the original recording clock")
    cycle=value["cycle"]
    if type(cycle) is not int or not 1<=cycle<=128:
        raise ValueError("Cycle length must be 1–128 Matra")
    if any(Fraction(b)>400 for _,b in value["tempo"]):
        raise ValueError("The experimental rhythm view accepts tempo up to 400 BPM")
    rhythmic=Rhythm(value.get("label") or "manual cycle",rate,tuple(tuple(p) for p in value["tempo"]),
                    sam,cycle,tuple(value.get("vibhag",[])),tuple(value.get("khali",[])),
                    str(value.get("layakari","1")))
    notes=selected["events"] if selected else []
    left,right=source.get("span",[0,source["sample_count"]])
    markers=[]
    for beat in range(ceil(rhythmic.beat(left)),floor(rhythmic.beat(right-1))+1):
        lo,hi=left,right-1
        while lo<hi:
            m=(lo+hi)//2
            if rhythmic.beat(m)<beat:
                lo=m+1
            else:
                hi=m
        phase=beat%cycle
        markers.append({"sample":lo,"matra":beat,"phase":phase,"sam":phase==0,
                        "vibhag":phase in rhythmic.vibhag,"khali":phase in rhythmic.khali})
    positions={}
    for e in notes:
        q=rhythmic.place(e["start"])
        phase=Fraction(q["cycle_phase"])
        positions[e["id"]]={**q,"duration_matra":str(rhythmic.beat(e["end"])-rhythmic.beat(e["start"])),
                            "sam":phase==0,"khali":phase in rhythmic.khali,"vibhag":phase in rhythmic.vibhag}
    return {"status":"manual alignment","sam_sample":sam,"cycle_length":cycle,"event_positions":positions,"markers":markers,
            "vibhag":list(rhythmic.vibhag),"khali":list(rhythmic.khali),"layakari":rhythmic.layakari,
            "timeline":value,"tihai":tihai([e["start"] for e in notes if e["swara"]],rhythmic)}


def render(notes,confirmed,rhythm,gestures):
    views={name:[] for name in ("bhatkhande","paluskar","roman")}
    for e in notes:
        links=[g["id"] for g in gestures if max(g["start"],e["start"])<min(g["end"],e["end"])]
        for kind,style in (("bhatkhande","bhatkhande-preview"),("paluskar","paluskar-preview"),("roman","roman")):
            usable={**e,"register":e["register"] if confirmed else 0}
            glyph=symbol(usable,style)
            if not confirmed and e["swara"] is not None:
                glyph=e["swara"]+" [?]" if kind=="roman" else glyph+" [?]"
            views[kind].append({"id":e["id"],"start":e["start"],"end":e["end"],"glyph":glyph,"swara":e["swara"],
                "register":e["register"] if confirmed else None,"state":e["state"],"gestures":links,
                "rhythm":rhythm["event_positions"].get(e["id"]),"confirmed":bool(e.get("confirmed"))})
    return views


def compare_rebase(original,new_geometries,commands):
    if not original:
        return
    guarded={c.get("id") for c in commands if c["op"] in GEOMETRY}
    if not guarded:
        return
    a={e["id"]:(e["start"],e["end"],e["coordinate"]) for e in original}
    b={e["id"]:(e["start"],e["end"],e["coordinate"]) for e in new_geometries}
    if any(a[id]!=b.get(id) for id in guarded if id in a):
        raise ValueError("Recomputation shifts an edited event. Undo or explicitly rebase the affected edits.")


def chart_edits(commands):
    """Compile interior note insertion to the verified split/relabel primitives."""
    generated=[]
    cleared=set()
    for c in commands:
        if c["op"]=="insert_note":
            start,end=c["start"],c["end"]
            if type(start) is not int or type(end) is not int or start>=end:
                raise ValueError("Insert a note inside an unlocked event using original samples")
            middle=f"split-{len(generated)}"
            generated.extend([{"op":"split","id":c["id"],"sample":start},
                {"op":"split","id":middle,"sample":end},
                {"op":"change_note","id":middle,"coordinate":c["coordinate"]}])
        elif c["op"]=="clear_note":
            cleared.add(c["id"])
        else:
            if c["op"]=="change_note":
                cleared.discard(c["id"])
            generated.append(c)
    return generated,cleared


def visual_summary(evidence,revision,overlay=None):
    return {"acoustics_sha256":sha(canonical(evidence)),"backend":evidence["backend"],
            "source":evidence["source"],"evidence_frames":len(evidence["frames"]),
            "derived_pitch_overlay":overlay,"analysis_revision":revision}


def compile_project(evidence,peaks,operations=(),*,parent=None,previous=None):
    validate(evidence)
    source=evidence["source"]
    raw=to_packet(evidence)
    for c in operations:
        if c.get("op") not in UPSTREAM|CONTEXT|GEOMETRY:
            raise ValueError("Unsupported correction")
    edits=deepcopy(list(operations))
    packet=clone_source_pitch(raw,edits)
    options={}
    profiles={}
    annotations=[]
    target=None
    geometry=[]
    pre=[]
    for c in edits:
        action=c["op"]
        if action=="set_rhythm":
            options["rhythm"]=c.get("rhythm")
        elif action=="set_raga_profile":
            profile=c.get("profile")
            if profile is None:
                profiles.clear()
            else:
                if not isinstance(profile.get("reference"),str) or not profile["reference"].strip():
                    raise ValueError("Raga hints require an explicit source or user attribution")
                profiles[profile["id"]]=profile
        elif action in {"mark_region","set_section"}:
            start,end=c["start"],c["end"]
            if any(type(v) is not int for v in (start,end)) or not source["span"][0]<=start<end<=source["span"][1]:
                raise ValueError("Region marker outside current source view")
            annotations.append({"start":start,"end":end,"label":str(c.get("label","uncertain"))[:180],
                                "kind":"manual-section" if action=="set_section" else "uncertainty",
                                "status":"user-marked; observations preserved"})
        elif action=="set_target":
            target={"performer_or_instrument":str(c.get("name","")).strip()[:100],
                    "reference_sample":c["sample"],"source_status":"user reference; automatic identity unresolved"}
            if type(c["sample"]) is not int or not source["span"][0]<=c["sample"]<source["span"][1]:
                raise ValueError("Target reference outside the selected view")
            if c.get("span") is not None:
                a,b=c["span"]
                if type(a) is not int or type(b) is not int or not source["span"][0]<=a<b<=source["span"][1]:
                    raise ValueError("Target phrase outside the selected view")
                target["reference_phrase"]=c["span"]
        elif action in GEOMETRY:
            geometry.append(c)
        elif action!="confirm_pitch":
            pre.append(c)
    old_marks={item["id"]:item for item in (previous or {}).get("notation",{}).get("bhatkhande",[]) if item["confirmed"]}
    if old_marks and len(edits)>len((previous or {}).get("correction_history",[])):
        for c in edits[len(previous["correction_history"]):]:
            if c["op"] in {"select_source_candidate","confirm_pitch"} and any(
                row["start"]<=c["sample"]<row["end"] for row in old_marks.values()):
                raise ValueError("Reopen the locked note before changing its source or pitch.")
    base_request={"source":source,"profiles":[{k:p[k] for k in ("id","active","weight") if k in p}
                                             for p in profiles.values()],"corrections":pre}
    provenance={"source_sha256":source["sha256"],"backend":evidence["backend"],
                "immutable_acoustics_sha256":sha(canonical(evidence))}
    if geometry and previous:
        post_parent=edits[len(previous["correction_history"]):]
        if any(c["op"] in UPSTREAM|{"set_raga_profile"} for c in post_parent):
            neutral,_=compile_document(base_request,packet,provenance)
            choice=next((p for p in neutral["hypotheses"]["alternatives"]
                         if p["id"]==neutral["hypotheses"]["display_path_id"]),None)
            compare_rebase(previous["automatic_events"],choice["events"] if choice else [],geometry)
    translated,cleared=chart_edits(geometry)
    core,artifact=compile_document({**base_request,"corrections":[*pre,*translated]},packet,provenance)
    automatic=next((p for p in core["hypotheses"]["alternatives"]
                    if p["id"]==core["hypotheses"]["display_path_id"]),None)
    selected=deepcopy(core["user_interpretation"] or automatic)
    notes=selected["events"] if selected else []
    for target_id in cleared:
        found=next((e for e in notes if e["id"]==target_id),None)
        if found is None or found.get("confirmed"):
            raise ValueError("Only an existing unlocked event can be cleared")
        found.update(state="unresolved",swara=None,coordinate=None,register=None,intonation=None)
    gestures=core["gestures"]
    rhythm=extract_rhythm(options.get("rhythm"),source,selected)
    suggestions=evidence["backend"].get("pulse_candidates",[])
    if suggestions:
        rhythm["pulse_candidates"]=suggestions
    shrink,points=add_tonal_views(selected,artifact)
    if not points:
        points=artifact["continuous"]
    # Source selection can remain unresolved while raw acoustic pitch remains available.
    for j,p in enumerate(points):
        f=evidence["frames"][j]
        chosen=next((c for c in f["candidates"] if c["id"]==f["selected"]),None)
        p["estimator_f0_hz"]=(chosen["refined_hz"] if chosen["refinement_accepted"] else chosen["original_hz"]) if chosen else None
    names=[e["swara"] for e in notes if e["swara"] is not None]
    raga=[]
    for p in profiles.values():
        phrase=p.get("phrase",[])
        if not isinstance(phrase,list) or len(phrase)>16 or len(phrase)==1 or any(s not in p["active"] for s in phrase):
            raise ValueError("A phrase clue must use 2–16 declared Swaras")
        hits=[]
        if phrase:
            for i in range(len(notes)-len(phrase)+1):
                group=notes[i:i+len(phrase)]
                if [e["swara"] for e in group]==phrase:
                    hits.append([group[0]["start"],group[-1]["end"]])
        raga.append({"id":p["id"],"reference":p["reference"],"support":sum(s in p["active"] for s in names),
            "contradiction":sum(s not in p["active"] for s in names),"phrase_occurrences":hits,
            "status":"user-supplied vocabulary and optional phrase clue"})
    raga.sort(key=lambda v:(-len(v["phrase_occurrences"]),v["contradiction"]-v["support"],v["id"]))
    history=[{"index":j,"actor":str(c.get("actor","local-operator")),"command":c,
              "operation_scope":("dependent musical graph" if c["op"] in UPSTREAM|GEOMETRY else "context or annotation")}
             for j,c in enumerate(edits)]
    clock={"coordinate":"original-samples","mapping":"identity","span_semantics":"half-open"}
    registers=core["user_register_confirmed"]
    alternative_paths=[{k:p[k] for k in ("id","group","tonic","relative_cents","candidate_indexes","neutral_cost",
                       "contextual_rank_cost","context_hint","events")} for p in core["hypotheses"]["alternatives"]]
    payload={"schema":SCHEMA,"parent_revision":parent,"source":source,"clock":clock,
             "acoustic_evidence_sha256":sha(canonical(evidence)),"backend":evidence["backend"],
             "contour":points,"waveform":peaks,"notation":render(notes,registers,rhythm,gestures),
             "automatic_events":automatic["events"] if automatic else [],"gestures":gestures,
             "rhythm":rhythm,"taans":rapid_phrases(selected,source["sample_rate"]),"shruti":shrink,
             "target":target,"user_regions":annotations,"correction_history":history,
             "tonic":{"hypotheses":core["hypotheses"]["tonics"],"status":core["hypotheses"]["tonic_status"],
                      "confirmed_register":registers,"display_path":core["hypotheses"]["display_path_id"]},
             "raga":{"status":"unknown","ranked_clues":raga,"coverage":"No verified phrase registry bundled"},
             "alternative_paths":alternative_paths,"structure":core["structure"],"support":artifact["support"],
             "provenance":{"engine":"MAHĀSŪTRA V conditional chart","engine_config_sha256":core["config_sha256"],
                "acoustic_preparation":evidence["preparation"],"automatic_transcription":"unvalidated",
                "manual_pitch_overlay":[c for c in edits if c["op"]=="confirm_pitch"]},
             "status":{"rhythm":rhythm["status"],"composition":"unresolved","named_ornaments":"user labels only",
                       "restoration":"sample-exact preparation only"}}
    # No implicit interpolation, even where a musical segment spans an acoustic gap.
    if len(points)!=len(evidence["frames"]) or any(p["sample"]!=f["sample"] for p,f in zip(points,evidence["frames"])):
        raise ValueError("Analysis and acoustic clocks are inconsistent")
    payload["revision"]=sha(canonical(payload))
    return payload
