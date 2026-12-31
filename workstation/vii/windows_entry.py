"""Entry point for an owner-local PyInstaller build of the screened product."""
import argparse
from contextlib import nullcontext
import json
import os
from pathlib import Path
from runpy import run_path
import sys
from tempfile import TemporaryDirectory
from time import monotonic, sleep


def verify_worker(store, audio_path):
    from jobs import Supervisor

    with audio_path.open("rb") as audio:
        project = store.ingest(audio, audio_path.stat().st_size, "Bundled synthetic smoke fixture")
    supervisor = Supervisor(store)
    job = supervisor.start(project["id"], {"operation": "analyse", "provider": "siddhi", "commands": [
        {"op": "set_sa", "anchors": [[0, 196.]]}
    ]})
    try:
        deadline = monotonic() + 80
        while monotonic() < deadline:
            state = supervisor.status(job["id"])
            if state["type"] == "final":
                stored = store.current(project["id"])["analysis"]
                if stored["backend"]["id"]!="siddhi-persistent-spectrum-v1":
                    raise RuntimeError("Packaged worker did not invoke the requested Siddhi backend")
                return {"packaged_worker": "final", "backend":stored["backend"]["id"],
                        "notation_rows": len(stored["notation"]["roman"]),
                        "revision_saved": stored["revision"] == state["revision"]}
            if state["type"] != "progress":
                raise RuntimeError(f"Packaged worker ended with {state}")
            sleep(.1)
        raise RuntimeError("Packaged worker did not finish before timeout")
    finally:
        supervisor.shutdown()


def main():
    if not getattr(sys, "frozen", False):
        raise RuntimeError("Build a Windows distribution before using this entry point")
    product = Path(sys._MEIPASS) / "product/workstation"
    sys.path[:0] = [str(product), str(product / "engine")]
    if sys.argv[1:2] == ["-B"]:
        worker = product / "engine/worker_vi.py"
        if len(sys.argv) != 4 or Path(sys.argv[2]).resolve() != worker.resolve():
            raise ValueError("Unexpected packaged worker invocation")
        sys.argv = [str(worker), sys.argv[3]]
        run_path(str(worker), run_name="__main__")
        return

    from desktop import launch
    from project_store import Store

    p = argparse.ArgumentParser(description="SwaraLipi Windows research workstation")
    p.add_argument("--data", type=Path, default=Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "SwaraLipi/projects")
    p.add_argument("--smoke", action="store_true", help="Check the bundled isolated worker and native WebView2 window")
    args = p.parse_args()
    static = product / "dist"
    if args.smoke:
        args.data.mkdir(exist_ok=True, parents=True)
    context = TemporaryDirectory(dir=args.data, prefix="swaralipi-smoke-") if args.smoke else nullcontext(args.data)
    with context as folder:
        if args.smoke:
            report = verify_worker(Store(folder), static / "demos/clean.wav")
            report.update(launch(folder, static, True))
            print(json.dumps(report, indent=2), flush=True)
        else:
            launch(folder, static)


if __name__ == "__main__":
    main()
