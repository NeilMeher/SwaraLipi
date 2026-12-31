"""File-backed scientific child protocol; the process has no project DB connection."""
import json
from hashlib import file_digest
from pathlib import Path
import sys
from time import perf_counter

from analysis import compile_project
from audio import prepare,waveform
from backends import ImportedBackend,PrincipalBackend,decode,from_sama,from_conservative,canonical
from pulse import pulse_candidates


def emit(kind,**data):
    print(json.dumps({"schema":"swaralipi-worker-v1","type":kind,**data},ensure_ascii=True),flush=True)


def execute(job,folder):
    start=perf_counter()
    source=job["source"]
    kind=job["operation"]
    audio_path=job["audio_path"]
    if kind=="correct":
        raw=decode(Path(job["evidence_path"]).read_bytes())
        previous=json.loads((folder/"parent.json").read_bytes())
        peaks=previous["waveform"]
        operations=[c["command"] for c in previous["correction_history"]]+job["commands"]
        seconds_audio=None
    else:
        t=perf_counter()
        with Path(audio_path).open("rb") as original:
            if file_digest(original,"sha256").hexdigest()!=source["sha256"]:
                raise ValueError("Original recording digest mismatch")
        pcm,preparation=prepare(audio_path,source,job.get("channel"))
        peaks=waveform(pcm,source["span"][0])
        seconds_audio=perf_counter()-t
        emit("progress",phase="Extracting acoustic evidence",percent=30)
        if kind=="import-sama":
            from backends import sha
            native=(folder/"upload.json").read_bytes()
            backend=ImportedBackend(from_sama(json.loads(native),source,producer_sha256=sha(native)))
        elif kind=="import-evidence":
            backend=ImportedBackend(decode((folder/"upload.json").read_bytes()))
        elif kind=="import-conservative":
            backend=ImportedBackend(from_conservative(json.loads((folder/"upload.json").read_bytes()),source))
        else:
            backend=PrincipalBackend()
        t=perf_counter()
        if kind=="analyse" and job.get("provider")=="siddhi":
            from siddhi import render
            raw=render(source,pcm,preparation)
        elif kind=="analyse" and job.get("provider")=="source-auto":
            from source_auto import render
            raw=render(source,pcm,preparation)
        else:
            raw=backend.observe(source,pcm,preparation)
        elapsed=perf_counter()-t
        if kind=="analyse":
            raw["backend"]["runtime_seconds"]=elapsed
        raw["backend"]["pulse_candidates"]=pulse_candidates(pcm,source)
        previous=None
        operations=job.get("commands",[])
    emit("progress",phase="Interpreting pitch and notation",percent=72)
    t=perf_counter()
    result=compile_project(raw,peaks,operations,parent=job["parent_revision"],previous=previous)
    timing={"total_seconds":perf_counter()-start,"audio_seconds":seconds_audio,
            "musical_seconds":perf_counter()-t,"sample_span":source["span"]}
    (folder/"analysis.json").write_bytes(canonical(result))
    (folder/"evidence.json").write_bytes(canonical(raw))
    emit("final",timing=timing,revision=result["revision"])


if __name__=="__main__":
    folder=Path(sys.argv[1])
    try:
        execute(json.loads((folder/"job.json").read_bytes()),folder)
    except (ValueError,TypeError,IndexError,AttributeError,KeyError,StopIteration) as error:
        emit("error",error_code="INVALID_ANALYSIS",message=str(error))
        sys.exit(2)
