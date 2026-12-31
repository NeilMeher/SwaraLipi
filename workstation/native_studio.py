"""Native Tk development workstation using the same project store and isolated worker."""
import argparse
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk
import wave

ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT/"engine"))

from audio import MAX_AUDIO_BYTES,prepare,source_ref
from backends import canonical
from exporting import notation_text,pitch_midi
from jobs import Supervisor
from project_store import Store


class Studio:
    def __init__(self,root,store):
        self.root,self.store=root,store
        self.supervisor=Supervisor(store)
        self.project=None
        self.job=None
        self.closing=False
        self.scratch=TemporaryDirectory(prefix="swaralipi-native-")
        self.audio_selection=Path(self.scratch.name)/"selection.wav"
        self.status=tk.StringVar(value="Import a WAV to create a project.")
        self.projects=tk.StringVar()
        root.title("SwaraLipi · Native transcription studio")
        root.geometry("1140x740")
        root.minsize(850,590)
        root.protocol("WM_DELETE_WINDOW",self.close)
        ttk.Style(root).configure("Title.TLabel",font=("Georgia",23))
        frame=ttk.Frame(root,padding=14)
        frame.pack(fill="both",expand=True)
        ttk.Label(frame,text="SwaraLipi",style="Title.TLabel").pack(anchor="w")
        ttk.Label(frame,text="Original audio, acoustic evidence and editable Swara notation").pack(anchor="w",pady=(0,12))
        toolbar=ttk.Frame(frame);toolbar.pack(fill="x")
        for label,fn in [("Import WAV",self.import_wav),("Analyse view",self.analyse),("Cancel",self.cancel),
                         ("Confirm Sa",self.confirm),("Rename",self.rename),("Duplicate",self.duplicate),
                         ("Undo",lambda:self.move(-1)),("Redo",lambda:self.move(1)),("Export",self.export)]:
            ttk.Button(toolbar,text=label,command=self.guard(fn)).pack(side="left",padx=2)
        self.catalog=ttk.Combobox(frame,textvariable=self.projects,state="readonly")
        self.catalog.pack(fill="x",pady=10)
        self.catalog.bind("<<ComboboxSelected>>",lambda e:self.guard(self.reopen)())
        self.range=ttk.Frame(frame);self.range.pack(fill="x",pady=(0,7))
        self.start=tk.StringVar(value="0");self.end=tk.StringVar(value="12")
        for label,value in [("From (s)",self.start),("To (s)",self.end)]:
            ttk.Label(self.range,text=label).pack(side="left",padx=(5,2))
            ttk.Entry(self.range,textvariable=value,width=9).pack(side="left")
        self.canvas=tk.Canvas(frame,height=220,bg="#fffaf1",highlightthickness=1,highlightbackground="#dccdbd")
        self.canvas.pack(fill="x")
        self.canvas.bind("<Configure>",lambda e:self.draw())
        self.canvas.bind("<Button-1>",lambda e:self.inspect(e.x))
        self.detail=tk.StringVar(value="Click the pitch lane to inspect acoustic candidates.")
        ttk.Label(frame,textvariable=self.detail).pack(anchor="w",pady=5)
        self.notes=ttk.Treeview(frame,columns=("glyph","start","end","state"),show="headings",height=8)
        for key,title in [("glyph","Bhatkhande"),("start","Original start (s)"),("end","Original end (s)"),("state","Interpretation")]:
            self.notes.heading(key,text=title)
        self.notes.pack(fill="both",expand=True)
        self.notes.bind("<Double-1>",lambda e:self.guard(self.play)())
        row=ttk.Frame(frame);row.pack(fill="x",pady=7)
        for label,fn in [("Play selected",self.play),("Stop",self.stop),("Edit Swara",self.edit),("Lock / reopen",self.lock_event)]:
            ttk.Button(row,text=label,command=self.guard(fn)).pack(side="left",padx=3)
        ttk.Label(frame,textvariable=self.status).pack(anchor="w")
        self.refresh_catalog()

    def guard(self,callback):
        def wrapped():
            try:
                callback()
            except (OSError,KeyError,ValueError,RuntimeError) as error:
                self.status.set(str(error))
        return wrapped

    def current(self):
        if self.project is None:
            raise ValueError("Open or import a recording.")
        return self.project

    def refresh_catalog(self):
        self.keys=self.store.catalog()
        self.catalog["values"]=[p["name"] for p in self.keys]

    def open(self,key,reset_view=True):
        self.project=self.store.current(key)
        self.refresh_catalog()
        self.projects.set(self.project["name"])
        self.notes.delete(*self.notes.get_children())
        a=self.project["analysis"]
        source=a["source"] if a else self.project["metadata"]
        rate=source["sample_rate"]
        if reset_view:
            self.start.set(str(source["span"][0]/rate))
            self.end.set(str(source["span"][1]/rate))
        for token in (a or {}).get("notation",{}).get("bhatkhande",[]):
            self.notes.insert("", "end",iid=token["id"],values=(token["glyph"],f'{token["start"]/rate:.3f}',
                              f'{token["end"]/rate:.3f}',token["state"]+(" · locked" if token["confirmed"] else "")))
        self.status.set("Saved analysis loaded." if a else "Recording imported. Analyse the selected range.")
        self.draw()

    def reopen(self):
        if self.catalog.current()>=0:
            self.open(self.keys[self.catalog.current()]["id"])

    def import_wav(self):
        p=filedialog.askopenfilename(title="Import local WAV",filetypes=[("WAV","*.wav")])
        if not p:
            return
        path=Path(p)
        size=path.stat().st_size
        if not 0<size<=MAX_AUDIO_BYTES:
            raise ValueError("The local WAV limit is 128 MiB.")
        with path.open("rb") as f:
            row=self.store.ingest(f,size,path.name)
        self.open(row["id"])

    def start_job(self,action,**options):
        project=self.current()
        if self.job:
            raise ValueError("Wait for the current job or cancel it.")
        a=project["analysis"]
        self.job=self.supervisor.start(project["id"],{"operation":action,
                  "expected_revision":a["revision"] if a else None,**options})["id"]
        self.root.after(100,self.poll)

    def analyse(self):
        rate=self.current()["metadata"]["sample_rate"]
        self.start_job("analyse",span=[round(float(self.start.get())*rate),round(float(self.end.get())*rate)])

    def poll(self):
        job=self.supervisor.status(self.job)
        if job["type"]=="progress":
            if not self.closing:
                self.status.set(f'{job["phase"]} · {job["percent"]}%')
            self.root.after(120,self.poll)
        else:
            self.job=None
            if self.closing:
                self.close()
                return
            if job["type"]=="final":
                if self.project and self.project["id"]==job["project"]:
                    self.open(job["project"],False)
                else:
                    self.refresh_catalog()
                    self.status.set("A project analysis was saved.")
            else:
                self.status.set(job.get("message","Worker cancelled."))

    def cancel(self):
        if self.job:
            self.supervisor.cancel(self.job)

    def confirm(self):
        a=self.current()["analysis"]
        if not a:
            raise ValueError("Analyse the selected view first.")
        value=simpledialog.askfloat("Confirm Sa","Sa frequency (Hz)",minvalue=1,parent=self.root)
        if value is not None:
            self.start_job("correct",commands=[{"op":"set_sa","anchors":[[a["source"]["span"][0],value]]}])

    def rename(self):
        current=self.current()
        name=simpledialog.askstring("Rename project","Name",initialvalue=current["name"],parent=self.root)
        if name:
            self.store.rename(current["id"],name);self.open(current["id"],False)

    def duplicate(self):
        self.open(self.store.duplicate(self.current()["id"])["id"])

    def selected(self):
        doc=self.current()["analysis"]
        if not doc or not self.notes.selection():
            raise ValueError("Select a notation row first.")
        key=self.notes.selection()[0]
        return next(row for row in doc["notation"]["bhatkhande"] if row["id"]==key)

    def move(self,step):
        current=self.current()
        a=current["analysis"]
        self.store.move(current["id"],step,a["revision"] if a else None)
        self.open(current["id"],False)

    def edit(self):
        note=self.selected()
        label=simpledialog.askstring("Correct note","Enter Roman Swara and register, e.g. R 0",parent=self.root)
        if not label:
            return
        swara,register=label.split()
        self.start_job("correct",commands=[{"op":"change_note","id":note["id"],
                         "coordinate":12*int(register)+("S r R g G m M P d D n N".split().index(swara))}])

    def lock_event(self):
        note=self.selected()
        self.start_job("correct",commands=[{"op":"reopen" if note["confirmed"] else "lock","id":note["id"]}])

    def draw(self):
        c=self.canvas;c.delete("all")
        a=(self.project or {}).get("analysis")
        if not a:
            return
        left,right=a["source"]["span"]
        width=c.winfo_width()
        if width<3:
            return
        x=lambda sample: 48+(width-61)*(sample-left)/(right-left)
        c.create_text(10,15,anchor="w",text="Audio")
        c.create_text(10,113,anchor="w",text="Hz")
        for first,last,lo,hi in a["waveform"]:
            center=x((first+last)/2);c.create_line(center,57-hi*38,center,57-lo*38,fill="#87666c")
        contour=a["contour"]
        def f0(p):
            return p["conditional_f0_hz"] or p["estimator_f0_hz"]
        values=[f0(p) for p in contour if f0(p)]
        if not values:
            return
        lower,upper=min(values)-8,max(values)+8
        last=None
        for row in contour:
            v=f0(row)
            new=(x(row["sample"]),202-91*(v-lower)/(upper-lower)) if v else None
            if last and new:
                c.create_line(*last,*new,width=2,fill="#a5422e")
            last=new

    def inspect(self,coordinate):
        project=self.project
        if not project or not project["analysis"]:
            return
        a=project["analysis"];begin,end=a["source"]["span"]
        import json
        raw=json.loads(self.store.evidence_path(project["evidence_ref"]).read_bytes())
        if not raw["frames"]:
            self.detail.set("No acoustic frames in this view.")
            return
        point=begin+(end-begin)*min(1,max(0,(coordinate-48)/max(1,self.canvas.winfo_width()-61)))
        frame=min(raw["frames"],key=lambda f:abs(f["sample"]-point))
        candidates=", ".join(f'{c["original_hz"]:.2f} Hz ({c["role"]})' for c in frame["candidates"][:6])
        self.detail.set(f'{frame["sample"]/a["source"]["sample_rate"]:.3f} s · {frame["status"]} · {candidates or "no candidate"}')

    def play(self):
        if sys.platform!="win32":
            raise ValueError("Native excerpt playback is implemented for Windows.")
        import winsound
        self.stop()
        project=self.current();note=self.selected()
        original_path=self.store.audio_path(project)
        if project["metadata"].get("audio_encoding")=="ieee-float":
            import numpy as np

            span=source_ref(project["metadata"],note["start"],note["end"])
            pcm,_=prepare(original_path,span)
            samples=np.rint(np.clip(pcm,-1.,1.)*32767).astype("<i2").tobytes()
            with wave.open(str(self.audio_selection),"wb") as output:
                output.setnchannels(1);output.setsampwidth(2);output.setframerate(span["sample_rate"])
                output.writeframes(samples)
        else:
            with wave.open(str(original_path),"rb") as original:
                original.setpos(note["start"]);params=original.getparams()
                samples=original.readframes(note["end"]-note["start"])
            with wave.open(str(self.audio_selection),"wb") as output:
                output.setparams(params);output.writeframes(samples)
        winsound.PlaySound(str(self.audio_selection),winsound.SND_FILENAME|winsound.SND_ASYNC)

    @staticmethod
    def stop():
        if sys.platform=="win32":
            import winsound
            winsound.PlaySound(None,0)

    def export(self):
        a=self.current()["analysis"]
        if not a:
            raise ValueError("There is no saved analysis.")
        output=filedialog.asksaveasfilename(title="Export notation",defaultextension=".txt",
                                           filetypes=[("Source-linked notation","*.txt"),("Analysis JSON","*.json"),("Pitch MIDI","*.mid")])
        if output:
            p=Path(output)
            if p.suffix==".json":
                p.write_bytes(canonical(a))
            elif p.suffix==".mid":
                p.write_bytes(pitch_midi(a))
            else:
                p.write_text(notation_text(a,"bhatkhande"),encoding="utf-8")

    def close(self):
        if self.job:
            self.closing=True
            self.cancel()
            self.status.set("Cancelling analysis before shutdown.")
            return
        self.stop();self.scratch.cleanup();self.root.destroy()


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--data",type=Path,default=ROOT/"local/projects")
    a=cli.parse_args()
    root=tk.Tk()
    Studio(root,Store(a.data))
    root.mainloop()
