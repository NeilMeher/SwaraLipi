"""Data-only compatibility adapters for pinned estimator and worker envelopes."""
import re

from evidence import Candidate, Drone, Frame, Packet

SOURCE_KEYS = {"id","sha256","sample_rate","sample_count","span"}
IDENTITY = re.compile(r"^[0-9a-f]{64}$")
ROLE = {"melody":"melody","drone":"drone","accompaniment":"other",
        "ambiguous":"shared","unknown":"unknown","no_source":"unknown",None:"unknown"}


def source_clock(source):
    if not isinstance(source,dict) or set(source)!=SOURCE_KEYS:
        raise ValueError("Invalid recording reference fields")
    rate,total = source["sample_rate"],source["sample_count"]
    start,end = source["span"]
    if not isinstance(source["id"],str) or not source["id"] or not isinstance(source["sha256"],str) or not IDENTITY.fullmatch(source["sha256"]):
        raise ValueError("Invalid immutable recording identity")
    if any(type(x) is not int for x in (rate,total,start,end)) or rate<=0 or not 0<=start<end<=total:
        raise ValueError("Invalid original sample coordinates")
    return rate,total,start,end


def import_sangraha(rows, source, estimator, drones=()):
    """Consume enriched MahasutraAcousticFrame dictionaries from checkpoint c51af9b."""
    rate,total,start,end = source_clock(source)
    if (not estimator.get("id") or not estimator.get("revision") or
            not IDENTITY.fullmatch(estimator.get("configuration_sha256",""))):
        raise ValueError("External estimator configuration provenance is required")
    output=[]
    frame_context=[]
    for row in rows:
        sample = row["sample"] if "sample" in row else start+round(rate*row["timestamp_seconds"])
        abstained=row.get("abstained",False)
        voiced=row.get("voiced")
        primary=row.get("f0_hz")
        declared=row.get("source_hypothesis")
        candidates=[]
        for j,c in enumerate(row.get("candidates") or []):
            details={"score_type":c.get("score_type","raw_score"),"upstream_role":c.get("source_hypothesis")}
            if "harmonic_support" in c:
                details["harmonic_support"]=c["harmonic_support"]
            candidates.append(Candidate(str(j),c["frequency_hz"],c.get("score"),
                                        ROLE.get(c.get("source_hypothesis"),"unknown"),
                                        diagnostics=tuple(sorted(details.items()))))
        selected=None
        if primary is not None and primary>0 and voiced and not abstained:
            selected=next((c.id for c in candidates if abs(c.hz-primary)<1e-8),None)
            if selected is None:
                selected="primary"
                candidates.append(Candidate(selected,primary,None,ROLE.get(declared,"unknown"),
                                            diagnostics=(("origin","explicit-upstream-primary"),)))
        state=("preprocessing-missing" if row.get("preprocessing_missing") else
               "ambiguous" if abstained else "unvoiced" if voiced is False else
               "observed" if candidates else "no-candidate")
        ledger=(("source","upstream-abstained",None),) if abstained else ()
        output.append(Frame(sample,tuple(candidates),state,selected,ledger))
        frame_context.append({"sample":sample,"upstream_primary_hz":primary if primary is not None and primary>0 else None,
                              "source_hypothesis":declared,"alternative_sources":row.get("alternative_sources",[]),
                              "ambiguity_level":row.get("ambiguity_level"),
                              "drone_hypothesis_hz":row.get("drone_hypothesis_hz"),
                              "drone_confidence":row.get("drone_confidence"),
                              "voiced":voiced,"abstained":abstained,"confidence":row.get("confidence"),
                              "confidence_type":row.get("confidence_type","none")})
    # These raw scores preserve upstream values and their meaning, without promoting probabilities.
    packet=Packet(source["id"],rate,total,start,end,tuple(output),estimator["id"],estimator["revision"],
                  confidence_semantics="uncalibrated",drones=tuple(Drone(**d) for d in drones))
    return packet,{"estimator":dict(estimator),"upstream_frame_metadata":frame_context,
                   "adapter":"sangraha-c51af9b-enriched","source_sha256":source["sha256"]}


def from_shilpa(message,source):
    """Translate strict control-plane request; the host resolves authenticated audio IDs."""
    rate,total,start,end=source_clock(source)
    if message.get("protocol_version")!="shilpa-scientific-0.1" or message.get("engine_schema")!="mahasutra-science-0.2":
        raise ValueError("Unsupported SHILPA protocol negotiation")
    if any(k in message for k in ("samples","engine_src","cancel_file")):
        raise ValueError("Use an immutable recording reference")
    expected={"audio_id":source["id"],"audio_sha256":source["sha256"],"input_sample_rate_hz":rate,
              "input_frame_count":total,"analysis_span":[start,end]}
    if any(message.get(k)!=v for k,v in expected.items()):
        raise ValueError("SHILPA recording identity or span mismatch")
    for field in ("request_id","job_id","config_id","config_sha256"):
        if not isinstance(message.get(field),str) or not message[field]:
            raise ValueError("Missing SHILPA correlation or config identity")
    if not IDENTITY.fullmatch(message["config_sha256"]):
        raise ValueError("Invalid SHILPA configuration hash")
    info={"schema":"mahasutra-request-v1","operation":"analyse","job_id":message["job_id"],
          "request_id":message["request_id"],"source":source,
          "caller_config":{"id":message["config_id"],"sha256":message["config_sha256"]}}
    if message.get("user_sa_keyframes"):
        info["sa_anchors"] = message["user_sa_keyframes"]
    if message.get("raga_constraints"):
        info["unmapped_raga_ids"]=message["raga_constraints"]
    return info


def control_result(request, status, **payload):
    return {"schema":"mahasutra-control-v1","type":status,"request_id":request.get("request_id"),
            "job_id":request.get("job_id"),**payload}
