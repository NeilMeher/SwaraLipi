"""Lossless research interchange for candidate evidence and decision ledgers."""
from dataclasses import dataclass,asdict
from math import isfinite


@dataclass(frozen=True)
class Candidate:
    id: str
    hz: float
    score: float | None
    role: str="unknown"
    source_ref: str | None=None
    confidence: float | None=None
    sigma_log_hz: float | None=None
    diagnostics: tuple=()

    def __post_init__(self):
        if not self.id or not isfinite(self.hz) or self.hz<=0:
            raise ValueError("Invalid pitch candidate")
        if self.role not in {"unknown","melody","drone","shared","other"}:
            raise ValueError("Invalid source role")
        for value in (self.score,self.confidence,self.sigma_log_hz):
            if value is not None and not isfinite(value):
                raise ValueError("Nonfinite evidence")
        if self.sigma_log_hz is not None and self.sigma_log_hz<0:
            raise ValueError("Negative uncertainty scale")


@dataclass(frozen=True)
class Frame:
    sample: int
    candidates: tuple[Candidate,...]=()
    status: str="observed"
    selected: str | None=None
    ledger: tuple[tuple[str,str,str | None],...]=()
    onset: float=0

    def __post_init__(self):
        if not isinstance(self.sample,int) or self.sample<0 or not 0<=self.onset<=1:
            raise ValueError("Invalid frame")
        labels={c.id for c in self.candidates}
        if len(labels)!=len(self.candidates) or self.selected is not None and self.selected not in labels:
            raise ValueError("Invalid local candidate IDs")
        if self.status not in {"observed","unvoiced","ambiguous","preprocessing-missing","no-candidate"}:
            raise ValueError("Invalid status")
        if self.status in {"preprocessing-missing","no-candidate"} and self.candidates:
            raise ValueError("Missing frame cannot include evidence candidates")
        if any(ref is not None and ref not in labels for _,_,ref in self.ledger):
            raise ValueError("Ledger refers to an unknown candidate")


@dataclass(frozen=True)
class Drone:
    id: str
    hz: float
    score: float | None
    provenance: str

    def __post_init__(self):
        if not self.id or not self.provenance or not isfinite(self.hz) or self.hz<=0:
            raise ValueError("Invalid drone hypothesis")
        if self.score is not None and not isfinite(self.score):
            raise ValueError("Invalid drone evidence score")


@dataclass(frozen=True)
class Packet:
    recording: str
    rate: int
    total_samples: int
    start: int
    end: int
    frames: tuple[Frame,...]
    estimator: str
    revision: str
    score_semantics: str="heuristic-higher-is-better"
    confidence_semantics: str="uncalibrated"
    drones: tuple[Drone,...]=()

    def __post_init__(self):
        if not self.recording or not self.estimator or not self.revision or self.rate<=0:
            raise ValueError("Missing recording clock or provenance")
        if not 0<=self.start<self.end<=self.total_samples:
            raise ValueError("Invalid source window")
        coords=[f.sample for f in self.frames]
        if any(not self.start<=i<self.end for i in coords) or any(a>=b for a,b in zip(coords,coords[1:])):
            raise ValueError("Frame clock must be strictly increasing inside the view")
        if self.score_semantics not in {"heuristic-higher-is-better","ordering-only","probability"}:
            raise ValueError("Unknown score semantics")
        if self.confidence_semantics not in {"missing","uncalibrated","externally-calibrated"}:
            raise ValueError("Unknown confidence semantics")
        if self.score_semantics=="probability" and self.confidence_semantics!="externally-calibrated":
            raise ValueError("Probability requires external calibration provenance")
        if self.score_semantics=="probability" and any(
            c.score is not None and not 0<=c.score<=1 for f in self.frames for c in f.candidates
        ):
            raise ValueError("Probability outside [0,1]")
        if len({d.id for d in self.drones})!=len(self.drones):
            raise ValueError("Duplicate drone IDs")

    def record(self):
        return {"schema":"mahasutra-evidence-iv-1",**asdict(self)}

    @classmethod
    def from_record(cls,record):
        if record.get("schema")!="mahasutra-evidence-iv-1":
            raise ValueError("Wrong evidence schema")
        fields={k:v for k,v in record.items() if k!="schema"}
        fields["frames"]=tuple(Frame(**{**f,"ledger":tuple(tuple(v) for v in f["ledger"]),
            "candidates":tuple(Candidate(**{**c,"diagnostics":tuple(tuple(d) for d in c["diagnostics"])})
                               for c in f["candidates"])}) for f in fields["frames"])
        fields["drones"]=tuple(Drone(**d) for d in fields["drones"])
        return cls(**fields)


def from_external(rows, *, recording, rate, total, start, end, estimator, revision,
                  drones=(), clocks="seconds-local"):
    """Accept single- or multi-candidate rows with explicit clock and raw semantics."""
    if clocks not in {"seconds-local","sample-original"}:
        raise ValueError("Unsupported clock mapping")
    frames=[]
    last_timestamp=-1
    for row in rows:
        if clocks=="seconds-local":
            time=float(row["timestamp_s"])
            if not isfinite(time) or time<0 or time<=last_timestamp:
                raise ValueError("External timestamp is invalid or unordered")
            last_timestamp=time
            sample=start+round(rate*time)
        else:
            sample=row["sample"]
        if sample>=end and clocks=="seconds-local":
            # Only the conventional terminal support row may be cropped by the caller.
            raise ValueError("External center falls outside the half-open analysis window")
        packed=tuple(Candidate(id=str(i),hz=float(c["hz"]),score=c.get("score"),
            role=c.get("role","unknown"),source_ref=c.get("source_ref"),confidence=c.get("confidence"),
            sigma_log_hz=c.get("sigma_log_hz"),diagnostics=tuple(sorted(c.get("diagnostics",{}).items())))
            for i,c in enumerate(row.get("candidates",())))
        state=row.get("status","observed" if packed else "no-candidate")
        frames.append(Frame(sample,packed,state,row.get("selected"),tuple(map(tuple,row.get("ledger",()))),
                            row.get("onset",0)))
    return Packet(recording,rate,total,start,end,tuple(frames),estimator,revision,
                  drones=tuple(Drone(**d) for d in drones))
