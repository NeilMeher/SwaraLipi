"""Verify native widget binding, worker execution, and persisted project reopening."""
import io
import json
from pathlib import Path
import sys
import tempfile
import time
import tkinter as tk

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from native_studio import Studio,Store
from bootstrap import V


def main():
    with tempfile.TemporaryDirectory() as folder:
        root=tk.Tk()
        root.withdraw()
        store=Store(folder)
        studio=Studio(root,store)
        data=(V/"fixtures/demo/clean.wav").read_bytes()
        key=store.ingest(io.BytesIO(data),len(data),"Original synthetic PCM")["id"]
        studio.open(key)
        studio.start_job("analyse",commands=[{"op":"set_sa","anchors":[[0,196.]]}])
        deadline=time.monotonic()+48
        while studio.job and time.monotonic()<deadline:
            root.update()
            time.sleep(.03)
        if studio.job:
            studio.cancel()
            raise RuntimeError("Native isolated worker timed out")
        assert studio.notes.get_children(),studio.status.get()
        assert studio.project["analysis"]["tonic"]["confirmed_register"]
        parent=studio.project["analysis"]["revision"]
        reopened=Store(folder).current(key)
        assert reopened["analysis"]["revision"]==parent
        result={"native_gui":"Tk "+str(root.tk.call("info","patchlevel")),"checks":["widget construction",
                "real isolated analysis with supplied Sa","Swara rows in native tree","SQLite project reopen"],
                "rendered_rows":len(studio.notes.get_children()),"physical_audio_device_tested":False}
        studio.close()
        print(json.dumps(result,indent=2))


if __name__=="__main__":
    main()
