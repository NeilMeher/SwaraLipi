"""Reference scientific job API for local, authenticated asset resolvers."""
from copy import deepcopy
from hashlib import file_digest
from pathlib import Path

from setup_v import CONFIG, digest
from acoustic_v2 import read_audio
from adapters import internal
from compat import control_result, source_clock
from evidence import Packet
from musical import BASE, analyze
from structure import hierarchy
from support import analyze_support
from tonal_rhythm import Tonic
from workstation import apply_edits, notation, review

ENGINE_REVISION = "mahasutra-v-reference-1"
SCHEMA = "mahasutra-analysis-v1"
REQUEST = "mahasutra-request-v1"
KEYS = {"schema","operation","job_id","request_id","source","sa_anchors","profiles","corrections",
        "parent_revision","unmapped_raga_ids","caller_config","mode"}


def require_anchor(rows,start,end):
    if not isinstance(rows,list) or not rows:
        raise ValueError("Sa anchors must be a nonempty list")
    if any(len(row)!=2 or type(row[0]) is not int or not start<=row[0]<end or
           type(row[1]) not in (float,int) for row in rows):
        raise ValueError("Sa anchors must use original samples in the view and positive Hz")
    return Tonic("supplied",tuple((s,h,0.) for s,h in rows),"user-confirmed")


def from_wav(source,resolver):
    rate,total,start,end=source_clock(source)
    path=Path(resolver(source["id"]))
    with path.open("rb") as fd:
        if file_digest(fd,"sha256").hexdigest()!=source["sha256"]:
            raise ValueError("Recording checksum mismatch")
    found,signal=read_audio(path)
    if (found,len(signal))!=(rate,total):
        raise ValueError("Recording metadata mismatch")
    return internal(signal[start:end],rate,source["id"],start,total)


def validate_profiles(profiles):
    from joint import SWARA
    if not isinstance(profiles,(list,tuple)):
        raise ValueError("Profiles must be a list")
    for item in profiles:
        if (not isinstance(item,dict) or set(item)-{"id","active","weight"}
                or not isinstance(item.get("id"),str) or not item["id"]
                or not isinstance(item.get("active"),list) or any(x not in SWARA for x in item["active"])):
            raise ValueError("Invalid versioned soft vocabulary profile")
    if len({row["id"] for row in profiles})!=len(profiles):
        raise ValueError("Duplicate profile ID")


def editor(packet, selected, results, commands):
    # IV geometry and lock checks are reused. Sa and source corrections invoke V inference first.
    if not commands:
        return selected,[]
    if selected is None or results["tonic_status"]!="confirmed":
        raise ValueError("Confirm Sa before applying note, boundary or gesture edits")
    permitted={"change_note","move_boundary","split","merge","label_gesture","lock","reopen"}
    if any(c.get("op") not in permitted for c in commands):
        raise ValueError("Unsupported geometry correction")
    try:
        state=apply_edits(packet,{"evidence_sha256":digest(packet.record()),"alternatives":[selected]},
                          commands,BASE)
    except StopIteration as error:
        raise ValueError("Unknown edit target") from error
    return state["selected_interpretation"],state["history"]


def revision_inputs(request):
    result={k:request[k] for k in ("source","sa_anchors","profiles","unmapped_raga_ids","caller_config","mode")
            if k in request}
    result["corrections"]=request.get("corrections",[])
    return result


def validate_evidence(packet,source,provenance):
    rate,total,start,end=source_clock(source)
    if (packet.recording,packet.rate,packet.total_samples,packet.start,packet.end)!=(source["id"],rate,total,start,end):
        raise ValueError("Evidence recording clock mismatch")
    if provenance.get("source_sha256")!=source["sha256"]:
        raise ValueError("Evidence source digest mismatch")
    # Reject malformed externally loaded structures before inference.
    digest(packet.record())
    digest(provenance)


def source_override(packet, command):
    from dataclasses import replace
    sample,item=command["sample"],command["candidate"]
    frames=[]
    found=False
    for frame in packet.frames:
        if sample==frame.sample:
            if item not in {c.id for c in frame.candidates}:
                raise ValueError("Unknown candidate at source sample")
            typed=tuple(replace(c,role="melody" if c.id==item else "other") for c in frame.candidates)
            frame=replace(frame,candidates=typed,selected=item,status="observed",
                          ledger=frame.ledger+(("user","source-confirmed",item),))
            found=True
        frames.append(frame)
    if not found:
        raise ValueError("Unknown original source sample")
    return replace(packet,frames=tuple(frames))


def public_rows(path,packet,confirmed):
    if path is None:
        return None
    if confirmed:
        return notation(path,packet,"roman")
    rows=[{"id":e["id"],"start":e["start"],"end":e["end"],"swara":e["swara"],"register":None,
           "state":e["state"],"glyph":e["swara"] or "?"} for e in path["events"]]
    return {"style":"roman-pitch-class-preview","recording":packet.recording,"rows":rows,
            "text":"".join(f"{r['start']}–{r['end']} samples | {r['glyph']}\n" for r in rows),
            "projection_loss":["absolute register unresolved","continuous candidates","gesture topology"]}


def compile_document(request,packet,provenance,config=CONFIG):
    source=request["source"]
    selected_packet=packet
    provenance=deepcopy(provenance)
    _,_,start,end=source_clock(source)
    validate_evidence(packet,source,provenance)
    clocks=request.get("sa_anchors")
    profiles=request.get("profiles",[])
    validate_profiles(profiles)
    mode=request.get("mode","strict")
    if mode not in {"strict","experimental-retention"}:
        raise ValueError("Unknown inference policy")
    allow_rejected=mode=="experimental-retention"
    commands=request.get("corrections",[])
    pre,manual=[],[]
    for command in commands:
        if command.get("op") in {"set_sa","select_source_candidate"}:
            if manual:
                raise ValueError("Rebase before changing Sa or source after geometry edits")
            if command["op"]=="set_sa":
                clocks=command.get("anchors")
                require_anchor(clocks,start,end)
            else:
                selected_packet=source_override(selected_packet,command)
            pre.append({"index":len(pre),"command":deepcopy(command),"actor":command.get("actor","local"),
                        "invalidated":["tonic_relative","segmentation","gestures","notation","review"]+
                                      (["selected_candidate"] if command["op"]=="select_source_candidate" else [])})
        else:
            manual.append(command)
    tonics=[require_anchor(clocks,start,end)] if clocks is not None else None
    result=analyze(selected_packet,config,hypotheses=tonics,supplied="supplied" if tonics else None,
                   profiles=profiles,allow_rejected=allow_rejected)
    working_hash=digest(selected_packet.record())
    result["alternatives"]=[{**p,"support_evidence_sha256":working_hash} for p in result["alternatives"]]
    chosen=next((r for r in result["alternatives"] if r["id"]==result["display_path_id"]),None)
    edited,history=editor(selected_packet,chosen,result,manual)
    history=pre+[{**r,"index":r["index"]+len(pre)} for r in history]
    absolute=result["tonic_status"]=="confirmed"
    projected=public_rows(edited,selected_packet,absolute)
    synchronized=[]
    for j,frame in enumerate(selected_packet.frames):
        # Original estimator decisions remain separate from the conditional musical path.
        original=packet.frames[j]
        jpath=edited["candidate_indexes"][j] if edited else None
        automatic=next((c.hz for c in original.candidates if c.id==original.selected),None)
        synchronized.append({"sample":frame.sample,"estimator_f0_hz":automatic,
            "conditional_f0_hz":frame.candidates[jpath].hz if jpath is not None else None,
            "conditional_cents":edited["relative_cents"][j] if edited else None,
            "tonic_path":edited["tonic"] if edited else None})
    support=analyze_support(selected_packet,edited)
    sidecar={"schema":"mahasutra-evidence-artifacts-v1","packet":packet.record(),
             "working_packet":selected_packet.record() if selected_packet is not packet else None,
             "continuous":synchronized,"support":support,"provenance":provenance}
    unavailable={"rhythm":"not estimated","raga":"unresolved; hints are vocabulary evidence only",
                 "composition":"unverified; motif hypotheses only",
                 "authentic_accuracy":"unverified","named_gesture_labels":"requires external adjudication"}
    document={"schema":SCHEMA,"source":deepcopy(source),"clock":{"coordinate":"original-sample",
              "span_semantics":"start-inclusive/end-exclusive","time_unit":"sample","mapping":"identity"},
              "engine":ENGINE_REVISION,"config_sha256":digest({"v":config,"iv_base":BASE}),
              "analysis_inputs":revision_inputs(request),"evidence_sha256":digest(packet.record()),
              "artifacts":{"schema":sidecar["schema"],"sha256":digest(sidecar)},
              "hypotheses":result,"notation":projected,"correction_history":history,
              "user_interpretation":edited if history else None,
              "display_events":projected["rows"] if projected else [],
              "gestures":edited["gestures"] if edited else [],
              "structure":hierarchy(edited,selected_packet) if edited else None,
              "review":review([edited]+[r for r in result["alternatives"] if r["id"]!=edited["id"]]) if edited else [],
              "availability":unavailable,"interpretation_basis":"conditional experimental research",
              "user_register_confirmed":absolute,"parent_revision":request.get("parent_revision")}
    document["revision"]=digest(document)
    validate_document(document,sidecar)
    return document,sidecar


def validate_document(document,sidecar):
    if document.get("schema")!=SCHEMA or document["revision"]!=digest({k:v for k,v in document.items() if k!="revision"}):
        raise ValueError("Analysis identity or schema mismatch")
    if sidecar.get("schema")!="mahasutra-evidence-artifacts-v1" or digest(sidecar)!=document["artifacts"]["sha256"]:
        raise ValueError("Evidence artifact hash mismatch")
    rate,total,start,end=source_clock(document["source"])
    packet=Packet.from_record(sidecar["packet"])
    if (packet.recording,packet.rate,packet.total_samples,packet.start,packet.end)!=(
            document["source"]["id"],rate,total,start,end):
        raise ValueError("Document clock mismatch")
    if digest(packet.record())!=document["evidence_sha256"]:
        raise ValueError("Invalid immutable evidence hash")
    working=Packet.from_record(sidecar["working_packet"]) if sidecar["working_packet"] else packet
    if [r["sample"] for r in sidecar["continuous"]]!=[f.sample for f in working.frames]:
        raise ValueError("Continuous rows are out of source clock")
    working_hash=digest(working.record())
    all_paths=list(document["hypotheses"]["alternatives"])
    if document["user_interpretation"] is not None:
        all_paths.append(document["user_interpretation"])
    for path in all_paths:
        if path["support_evidence_sha256"]!=working_hash:
            raise ValueError("Stale interpretation evidence")
        analyze_support(working,path)
    for row in document["display_events"]:
        if not start<=row["start"]<row["end"]<=end or (not document["user_register_confirmed"] and row["register"] is not None):
            raise ValueError("Unsupported event time or register")


def dispatch(request,packet=None,provenance=None,*,resolver=None,emit=None,cancelled=None,parent=None):
    """Host owns persistence, cancellation transport and attachment resolution."""
    notify=emit or (lambda e: None)
    stop=cancelled or (lambda:False)
    progress=lambda phase,percent: notify(control_result(request,"progress",phase=phase,percent=percent))
    try:
        if not isinstance(request,dict) or set(request)-KEYS or request.get("schema")!=REQUEST:
            raise ValueError("Invalid request schema")
        op=request.get("operation")
        if op not in {"analyse","correct","export"} or any(
                not isinstance(request.get(key),str) or not request[key] for key in ("job_id","request_id")):
            raise ValueError("Invalid job identifiers or operation")
        if op=="analyse" and (request.get("parent_revision") is not None or request.get("corrections")):
            raise ValueError("Use the correction operation with a parent revision")
        source_clock(request["source"])
        progress("request-accepted",0)
        if stop():
            return control_result(request,"cancelled")
        if op in {"correct","export"}:
            if parent is None or request.get("parent_revision")!=parent[0]["revision"]:
                raise ValueError("Correction or export requires a matching parent revision")
            validate_document(*parent)
            source=parent[0]["source"]
            if source!=request["source"]:
                raise ValueError("Parent refers to a different recording")
            packet=Packet.from_record(parent[1]["packet"])
            provenance=parent[1]["provenance"]
            if op=="export":
                return control_result(request,"final",document=parent[0],artifacts=parent[1])
            incoming=request.get("corrections")
            if not incoming:
                raise ValueError("Empty correction")
            request={**{k:request[k] for k in ("schema","operation","job_id","request_id","parent_revision")},
                     **parent[0]["analysis_inputs"],
                     "corrections":parent[0]["analysis_inputs"]["corrections"]+incoming}
        if packet is None:
            if resolver is None:
                raise ValueError("An immutable acoustic packet or authorized asset resolver is required")
            packet=from_wav(request["source"],resolver)
            provenance={"estimator":{"id":packet.estimator,"revision":packet.revision},
                        "source_sha256":request["source"]["sha256"],"method":"local-wav"}
        if not isinstance(packet,Packet):
            packet=Packet.from_record(packet)
        progress("evidence-ready",40)
        if stop():
            return control_result(request,"cancelled")
        document,sidecar=compile_document(request,packet,provenance or {})
        if stop():
            return control_result(request,"cancelled")
        progress("analysis-ready",100)
        return control_result(request,"final",document=document,artifacts=sidecar)
    except (ValueError,TypeError,KeyError,IndexError,AttributeError) as error:
        ref=request if isinstance(request,dict) else {}
        return control_result(ref,"error",error_code="INVALID_SCIENTIFIC_REQUEST",message=str(error))
    except OSError:
        return control_result(request,"error",error_code="SOURCE_UNAVAILABLE",message="Could not open authorized source")
