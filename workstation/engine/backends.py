"""Versioned acoustic evidence and data-only adapters."""
from dataclasses import dataclass
import hashlib
import json
from math import isfinite
from typing import Protocol

from bootstrap import RESEARCH,digest
from compat import import_sangraha,source_clock
from evidence import Candidate,Drone,Frame,Packet

SCHEMA="swaralipi-acoustics-v1"
SAMA_PIN="f81f897ba464d8f876ad07196029f61405197307"
ROLES={"unknown","melody","drone","other","shared"}
STATES={"observed","unvoiced","ambiguous","preprocessing-missing","no-candidate"}


def canonical(value):
    return json.dumps(value,sort_keys=True,ensure_ascii=False,separators=(",",":"),allow_nan=False).encode("utf-8")


def unique(items):
    keys=[k for k,v in items]
    if len(set(keys))!=len(keys):
        raise ValueError("Duplicate key in acoustic evidence")
    return dict(items)


def decode(data):
    def invalid(token):
        raise ValueError("Non-finite acoustic JSON value")
    result=json.loads(data,object_pairs_hook=unique,parse_constant=invalid)
    validate(result)
    return result


def sha(data):
    return hashlib.sha256(data).hexdigest()


def positive(v):
    return type(v) in (int,float) and isfinite(v) and v>0


def hex_digest(v):
    return isinstance(v,str) and len(v)==64 and set(v)<=set("0123456789abcdef")


def validate(doc,expected=None):
    if not isinstance(doc,dict) or doc.get("schema")!=SCHEMA:
        raise ValueError("Unsupported acoustic evidence schema")
    source=doc["source"]
    rate,total,start,end=source_clock(source)
    if expected is not None and source!=expected:
        raise ValueError("Acoustic evidence has a different recording digest or view")
    provenance=doc["backend"]
    if not all(isinstance(provenance.get(k),str) and provenance[k] for k in ("id","version","provenance")):
        raise ValueError("Backend provenance is required")
    if not hex_digest(provenance.get("configuration_sha256")):
        raise ValueError("Backend configuration SHA-256 is required")
    runtime=provenance.get("runtime_seconds")
    if runtime is not None and (type(runtime) not in (int,float) or not isfinite(runtime) or runtime<0):
        raise ValueError("Invalid runtime")
    if doc["score_semantics"] not in {"uncalibrated-salience","ordinal-rank","manual-evidence","missing","calibrated-probability"}:
        raise ValueError("Unknown score semantics")
    if doc["score_semantics"]=="calibrated-probability" and not provenance.get("calibration_reference"):
        raise ValueError("A probability claim requires calibration provenance")
    if doc["coordinate"]!="native-original-samples":
        raise ValueError("Explicit mapping is required before original-sample import")
    if not isinstance(doc["frames"],list) or not isinstance(doc["trajectories"],list):
        raise ValueError("Frames and trajectories must be arrays")
    models={}
    prev=start-1
    for row in doc["frames"]:
        point=row["sample"]
        if type(point) is not int or not prev<point<end or point<start:
            raise ValueError("Acoustic frame clock is not strictly increasing within the view")
        prev=point
        support=row.get("support")
        if support is not None:
            if len(support)!=2 or any(type(x) is not int for x in support) or not 0<=support[0]<=point<support[1]<=total:
                raise ValueError("Acoustic analysis support must enclose its original center")
        if row["status"] not in STATES:
            raise ValueError("Invalid acoustic state")
        if row["status"] in {"preprocessing-missing","no-candidate"} and row["candidates"]:
            raise ValueError("Missing frames cannot contain candidates")
        if row["status"]=="unvoiced" and row["selected"] is not None:
            raise ValueError("Unvoiced frames cannot select F0")
        articulation=row.get("articulation")
        if articulation is not None and (type(articulation) not in (int,float) or not 0<=articulation<=1):
            raise ValueError("Articulation proxy must be in [0,1]")
        ids=set()
        for rank,c in enumerate(row["candidates"],1):
            if not isinstance(c["id"],str) or not c["id"] or c["id"] in ids or c["rank"]!=rank:
                raise ValueError("Candidate IDs and 1-based ranks must be unique and ordered")
            ids.add(c["id"])
            if not positive(c["original_hz"]) or (c.get("refined_hz") is not None and not positive(c["refined_hz"])):
                raise ValueError("Candidate frequencies must be positive and finite")
            if c["role"] not in ROLES:
                raise ValueError("Invalid candidate source hypothesis")
            if c.get("refinement_accepted") and c.get("refined_hz") is None:
                raise ValueError("Accepted refinement requires a frequency")
            score=c.get("score")
            if score is not None and (type(score) not in (int,float) or not isfinite(score) or (
                    doc["score_semantics"]=="calibrated-probability" and not 0<=score<=1)):
                raise ValueError("Candidate score violates declared semantics")
            sigma=c.get("sigma_log_hz")
            if sigma is not None and (type(sigma) not in (int,float) or not isfinite(sigma) or sigma<0):
                raise ValueError("Invalid uncertainty scale")
        if row["selected"] is not None and row["selected"] not in ids:
            raise ValueError("A selected candidate must be present in the frame")
        models[point]=ids
    names=set()
    for trajectory in doc["trajectories"]:
        name=trajectory["id"]
        samples=[p["sample"] for p in trajectory["points"]]
        if not isinstance(name,str) or not name or name in names or samples!=sorted(set(samples)):
            raise ValueError("Invalid alternative trajectory identity or order")
        names.add(name)
        for p in trajectory["points"]:
            if p["sample"] not in models or (p["candidate"] is not None and p["candidate"] not in models[p["sample"]]):
                raise ValueError("Alternative trajectory references absent evidence")
    for row in doc["drone_hypotheses"]:
        Drone(**row)
    canonical(doc)
    return doc


def candidate(id,hz,rank,**extra):
    return {"id":id,"original_hz":hz,"refined_hz":None,"refinement_accepted":False,
            "score":None,"rank":rank,"role":"unknown","sigma_log_hz":None,**extra}


def base(source,backend,frames,*,score="uncalibrated-salience",drones=(),trajectories=(),preparation=None):
    return validate({"schema":SCHEMA,"source":source,"backend":backend,
        "coordinate":"native-original-samples","score_semantics":score,"frames":frames,
        "drone_hypotheses":list(drones),"trajectories":list(trajectories),"preparation":preparation})


def from_packet(packet,source,version,configuration,preparation=None,provenance=None):
    rows=[]
    for f in packet.frames:
        rows.append({"sample":f.sample,"support":None,"selected":f.selected,"status":f.status,
            "articulation":f.onset,"voicing":None,"ledger":[list(v) for v in f.ledger],
            "candidates":[candidate(c.id,c.hz,i,score=c.score,role=c.role,
                sigma_log_hz=c.sigma_log_hz,confidence=c.confidence,source_ref=c.source_ref,
                diagnostics=dict(c.diagnostics),estimator=packet.estimator) for i,c in enumerate(f.candidates,1)]})
    drones=packet.record()["drones"]
    backend={"id":packet.estimator,"version":version,"configuration_sha256":configuration,
             "provenance":provenance or "MAHĀSŪTRA Directive IV adapter"}
    return base(source,backend,rows,drones=drones,preparation=preparation)


def to_packet(doc):
    validate(doc)
    s=doc["source"]
    frames=[]
    for f in doc["frames"]:
        # Preserve rank order for the musical chart. Raw incomparable scores stay in the artifact.
        candidates=tuple(Candidate(c["id"],c["refined_hz"] if c.get("refinement_accepted") else c["original_hz"],
                              float(-c["rank"]),c["role"],c.get("source_ref"),None,c.get("sigma_log_hz"))
                         for c in f["candidates"])
        frames.append(Frame(f["sample"],candidates,f["status"],f["selected"],tuple(tuple(x) for x in f.get("ledger",[])),
                            f.get("articulation") or 0.))
    return Packet(s["id"],s["sample_rate"],s["sample_count"],*s["span"],tuple(frames),
        doc["backend"]["id"],doc["backend"]["configuration_sha256"],score_semantics="ordering-only",
        confidence_semantics="missing",drones=tuple(Drone(**d) for d in doc["drone_hypotheses"]))


def from_sama(blob,expected=None,*,pin=None,producer_sha256=None):
    if blob.get("schema_version")!="1.0.0" or blob.get("score_semantics")!="uncalibrated_salience":
        raise ValueError("Unsupported SAMA schema or score semantics")
    count=blob["sample_count"]
    native_source={"id":blob["source_id"],"sha256":blob["source_sha256"],"sample_rate":blob["sample_rate"],
            "sample_count":count,"span":[0,count]}
    source_clock(native_source)
    if expected is not None and any(native_source[k]!=expected[k] for k in ("sha256","sample_rate","sample_count")):
        raise ValueError("SAMA source bytes or native clock do not match")
    source=expected or native_source
    rows=[]
    for f in blob["frames"]:
        sample=f["centre_sample"]
        if not source["span"][0]<=sample<source["span"][1]:
            if not 0<=sample<count:
                raise ValueError("SAMA center outside native recording")
            continue
        choices=[]
        for c in f["candidates"]:
            r=c["refinement"]
            if r["original_hz"]!=c["original_hz"]:
                raise ValueError("SAMA refinement changed the original-frequency identity")
            role=c.get("source_hypothesis","unknown")
            choices.append(candidate(c["candidate_id"],c["original_hz"],c["rank"],refined_hz=r["refined_hz"],
                 refinement_accepted=r["accepted"],score=c["penalized_salience"],
                 estimator=c["estimator"],role=role if role in ROLES else "unknown",
                 original_role=role,original_score=c["original_salience"],refinement=r,
                 harmonic={"peaks_hz":c["supported_peaks_hz"],"fundamental_evidence":c.get("fundamental_evidence")},
                 retained_fraction=c["retained_fraction"]))
        rows.append({"sample":sample,"support":[f["analysis_start_sample"],f["analysis_end_sample"]],
                     "selected":None,"status":"ambiguous" if choices else "no-candidate","candidates":choices,
                     "articulation":None,"voicing":None,"ledger":[["source","lattice has no accepted target decision",None]]})
    backend={"id":"SAMA continuous lattice","version":pin or "sama-lattice-schema-1.0.0",
             "configuration_sha256":digest({"adapter":"sama-lattice-v1","penalty_policy":blob["penalty_policy"]}),
             "provenance":"Data-only SAMA lattice import; hash binds adapter policy",
             "producer":blob["estimator_checkpoint"],"producer_code_sha256":blob["estimator_sha256"],
             "adapter_reference_commit":SAMA_PIN,
             "producer_configuration_sha256":None,"artifact_sha256":producer_sha256,
             "source_label":native_source["id"]}
    return base(source,backend,rows)


def from_external(rows,source,estimator,drones=()):
    p,meta=import_sangraha(rows,source,estimator,drones)
    result=from_packet(p,source,estimator["revision"],estimator["configuration_sha256"],
                       provenance="external enriched frame import")
    for row,raw in zip(result["frames"],meta["upstream_frame_metadata"]):
        row["voicing"]=raw
    return validate(result)


def attach_separated_track(doc, *, derived_sha256, original_rate, original_count, provenance):
    """Declare an estimator's same-clock separated input without replacing the original asset."""
    from copy import deepcopy
    result=deepcopy(validate(doc))
    source=result["source"]
    if not hex_digest(derived_sha256) or not isinstance(provenance,str) or not provenance.strip():
        raise ValueError("Separated input requires immutable bytes and method provenance")
    if (original_rate,original_count)!=(source["sample_rate"],source["sample_count"]):
        raise ValueError("Supply an explicit original-clock mapping before importing transformed audio")
    result["preparation"]={"mapping":"declared sample-for-sample original clock","kind":"separated estimator input",
        "derived_sha256":derived_sha256,"sample_rate":original_rate,"sample_count":original_count,"method":provenance}
    return validate(result)


def manual(source,rows):
    frames=[]
    for row in rows:
        pitch=row["hz"]
        frames.append({"sample":row["sample"],"support":None,"status":"observed" if pitch is not None else "no-candidate",
                       "selected":"user-pitch" if pitch is not None else None,"articulation":None,"voicing":None,
                       "candidates":[candidate("user-pitch",pitch,1,role="melody")] if pitch is not None else []})
    return base(source,{"id":"user-contour","version":"1","configuration_sha256":digest({"mode":"manual"}),
                        "provenance":"Declared manual input from the operator"},frames,score="manual-evidence")


class Backend(Protocol):
    def observe(self,source,samples,preparation): ...


@dataclass(frozen=True)
class PrincipalBackend:
    def observe(self,source,samples,preparation):
        # A very short view is legal but the inherited detector needs sufficient frames.
        if len(samples)<source["sample_rate"]*.1:
            return base(source,{"id":"MAHASUTRA-II-adaptive","version":"IV","configuration_sha256":
                  digest({"minimum_audio_seconds":.1}),"provenance":"Too short for baseline waveform extraction"},
                  [],preparation=preparation)
        from adapters import internal

        track=internal(samples,source["sample_rate"],source["id"],source["span"][0],source["sample_count"])
        return from_packet(track,source,"Directive IV adapter",track.revision,preparation)


@dataclass(frozen=True)
class ImportedBackend:
    evidence: dict

    def observe(self,source,samples,preparation):
        return validate(self.evidence,source)


def from_conservative(bundle, expected):
    """Decode measured raw/reconstructed tracks supplied with an explicit drone anchor."""
    from copy import deepcopy
    import numpy as np
    from conservative import CONFIG_SHA256, PARAMETERS, choose

    if bundle.get("schema")!="swaralipi-conservative-input-v1" or set(bundle)!={
            "schema","evidence","supplied_drone_hz","features","tracks"}:
        raise ValueError("Invalid conservative decoder attachment")
    if not positive(bundle["supplied_drone_hz"]):
        raise ValueError("Conservative mode requires an operator-supplied nominal drone frequency")
    evidence=deepcopy(validate(bundle["evidence"],expected))
    frames=evidence["frames"]
    by_frame=[{c["id"]:c for c in f["candidates"]} for f in frames]
    if len(bundle["tracks"])!=26 or any(set(t)!={"branch","candidate_ids"} or
        t["branch"] not in {"raw","reconstructed"} or len(t["candidate_ids"])!=len(frames)
        for t in bundle["tracks"]):
        raise ValueError("The frozen decoder requires 26 ordered aligned branch tracks")
    def hz(c):
        return c["refined_hz"] if c.get("refinement_accepted") else c["original_hz"]

    features=bundle["features"]
    if len(features)!=len(frames) or any(set(v)!={"sample","residual_ratio","odd_envelope_deviation_80ms"} or
          v["sample"]!=f["sample"] for v,f in zip(features,frames)):
        raise ValueError("Conservative features must align exactly with the evidence clock")
    for f in features:
        if any(type(f[k]) not in {int,float} or not isfinite(f[k]) or f[k]<0 for k in
               ("residual_ratio","odd_envelope_deviation_80ms")):
            raise ValueError("Invalid harmonic evidence")
    matrix=[]
    for track in bundle["tracks"]:
        matrix.append([hz(rows[id]) if id is not None else np.nan
                       for id,rows in zip(track["candidate_ids"],by_frame)])
    original=[{"sample":f["sample"],"candidate":f["selected"]} for f in frames]
    base=[hz(rows[f["selected"]]) if f["selected"] is not None else np.nan for f,rows in zip(frames,by_frame)]
    _,selected=choose(matrix,[t["branch"]=="raw" for t in bundle["tracks"]],base,
                      [f["residual_ratio"] for f in features],
                      [f["odd_envelope_deviation_80ms"] for f in features],bundle["supplied_drone_hz"])
    for i,track in enumerate(selected):
        if track>=0:
            candidate=bundle["tracks"][track]["candidate_ids"][i]
            frames[i]["selected"]=candidate
            frames[i].setdefault("ledger",[]).append(["conservative-gate","operator-supplied nominal drone",candidate])
    reserved="pre-conservative-baseline"
    if any(t["id"]==reserved for t in evidence["trajectories"]):
        raise ValueError("This evidence already includes a conservative baseline")
    evidence["trajectories"].append({"id":reserved,"points":original})
    evidence["backend"]={"id":"SAMA frozen conservative candidate gate","version":"VII-development",
                        "configuration_sha256":CONFIG_SHA256,"parameters":PARAMETERS,
                        "upstream":evidence["backend"],"supplied_drone_hz":bundle["supplied_drone_hz"],
                        "provenance":"Research replay rule. Preserves baseline target presence."}
    return validate(evidence,expected)
