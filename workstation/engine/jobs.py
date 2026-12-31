"""Local child supervisor. Control lines carry status and immutable artifact identities."""
from dataclasses import dataclass,field
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import tempfile
import threading
from time import monotonic
import uuid

from audio import source_ref
from backends import decode
from project_store import Conflict

MAX_CONTROLS = 24
MAX_JOBS = 1
DEADLINE = 90


def stop_worker(proc):
    if proc.poll() is not None:
        return
    if os.name=="nt":
        # The Windows venv executable can be a redirector with a real Python child.
        taskkill=Path(os.environ.get("SystemRoot",r"C:\Windows"))/"System32/taskkill.exe"
        try:
            tree=subprocess.run([str(taskkill),"/PID",str(proc.pid),"/T","/F"],
                                stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=4,
                                creationflags=subprocess.CREATE_NO_WINDOW)
            if tree.returncode==0:
                return
        except (OSError,subprocess.TimeoutExpired):
            pass
    if proc.poll() is None:
        proc.kill()


@dataclass
class Job:
    key:str
    project:str
    cancel:threading.Event=field(default_factory=threading.Event)
    state:dict=field(default_factory=lambda:{"type":"progress","phase":"Queued","percent":0})


class Supervisor:
    def __init__(self,store):
        self.store=store
        self.jobs={}
        self.lock=threading.Lock()
        self.closing=False

    def shutdown(self):
        with self.lock:
            self.closing=True
            for job in self.jobs.values():
                if job.state["type"]=="progress":
                    job.cancel.set()
        deadline=monotonic()+12
        while monotonic()<deadline:
            with self.lock:
                if all(job.state["type"]!="progress" for job in self.jobs.values()):
                    return
            threading.Event().wait(.05)

    def status(self,key):
        with self.lock:
            job=self.jobs.get(key)
            if not job:
                raise KeyError("Analysis job unavailable")
            return {"id":key,"project":job.project,**job.state}

    def cancel(self,key):
        with self.lock:
            job=self.jobs.get(key)
            if not job:
                raise KeyError("Analysis job unavailable")
            if job.state["type"]=="progress":
                job.cancel.set()
        return self.status(key)

    def update(self,job,state):
        with self.lock:
            job.state=state

    def start(self,key,options,upload=None):
        project=self.store.current(key)
        prior=project["analysis"]
        parent=prior["revision"] if prior else None
        if options.get("expected_revision")!=parent:
            raise Conflict("The project changed. Reopen its current revision.")
        action=options["operation"]
        if action not in {"analyse","correct","import-sama","import-evidence","import-conservative"}:
            raise ValueError("Unsupported job operation")
        provider=options.get("provider","reference")
        if provider not in {"reference","source-auto","siddhi"} or (provider!="reference" and action!="analyse"):
            raise ValueError("Unsupported live acoustic provider")
        if action=="correct" and not prior:
            raise ValueError("Analyse a view before applying a correction")
        meta=project["metadata"]
        source=prior["source"] if action=="correct" else source_ref(meta,*options.get("span",meta["span"]))
        commands=options.get("commands",[])
        if not isinstance(commands,list) or len(commands)>48 or any(not isinstance(c,dict) for c in commands):
            raise ValueError("Expected a short list of corrections")
        if prior and action=="correct" and len(commands)+len(prior["correction_history"])>150:
            raise ValueError("This research revision has reached its correction limit")
        control={"source":source,"operation":action,"commands":commands,"channel":options.get("channel"),"provider":provider,
                 "audio_path":str(self.store.audio_path(project)),"parent_revision":parent}
        if action=="correct":
            control["evidence_path"]=str(self.store.evidence_path(project["evidence_ref"]))
        job=Job(uuid.uuid4().hex,key)
        with self.lock:
            if self.closing:
                raise Conflict("The workstation is closing")
            if sum(j.state["type"]=="progress" for j in self.jobs.values())>=MAX_JOBS:
                raise Conflict("An analysis is already running. Wait or cancel it.")
            self.jobs[job.key]=job
            while len(self.jobs)>64:
                previous=next(iter(self.jobs))
                if self.jobs[previous].state["type"]=="progress":
                    break
                self.jobs.pop(previous)
        threading.Thread(target=self.run,args=(job,control,prior,upload),daemon=True).start()
        return self.status(job.key)

    def run(self,job,control,prior,upload):
        try:
            with tempfile.TemporaryDirectory(dir=self.store.root/"jobs") as temp:
                folder=Path(temp)
                (folder/"job.json").write_text(json.dumps(control),encoding="utf-8")
                if prior and control["operation"]=="correct":
                    (folder/"parent.json").write_text(json.dumps(prior),encoding="utf-8")
                if upload is not None:
                    (folder/"upload.json").write_bytes(upload)
                lines=queue.Queue(maxsize=MAX_CONTROLS)
                args=[sys.executable,"-B",str(Path(__file__).with_name("worker_vi.py")),str(folder)]
                env={**os.environ,"OPENBLAS_NUM_THREADS":"1","OMP_NUM_THREADS":"1"}
                with (folder/"stderr.txt").open("w",encoding="utf-8") as stderr:
                    with subprocess.Popen(args,stdout=subprocess.PIPE,stderr=stderr,text=True,
                                          encoding="utf-8",bufsize=1,env=env) as proc:
                        threading.Thread(target=self.logs,args=(proc.stdout,lines),daemon=True).start()
                        try:
                            terminal=self.wait_worker(job,proc,lines)
                        finally:
                            stop_worker(proc)
                if terminal["type"]=="final":
                    if job.cancel.is_set():
                        terminal={"type":"cancelled","phase":"Cancelled before saving"}
                    else:
                        result=json.loads((folder/"analysis.json").read_bytes())
                        evidence=decode((folder/"evidence.json").read_bytes())
                        if result["revision"]!=terminal["revision"]:
                            raise ValueError("Worker revision artifact mismatch")
                        self.store.commit_revision(job.project,result,evidence,control["parent_revision"])
                self.update(job,terminal)
        except (OSError,ValueError,KeyError,subprocess.SubprocessError) as error:
            self.update(job,{"type":"error","error_code":"JOB_FAILED","message":str(error)})

    @staticmethod
    def logs(pipe,lines):
        try:
            for line in pipe:
                lines.put(line)
        finally:
            lines.put(None)

    def wait_worker(self,job,proc,lines):
        deadline=monotonic()+DEADLINE
        terminal=None
        while monotonic()<deadline:
            if job.cancel.is_set():
                stop_worker(proc)
                return {"type":"cancelled","phase":"Cancelled before saving"}
            try:
                line=lines.get(timeout=.1)
            except queue.Empty:
                continue
            if line is None:
                code=proc.wait(timeout=3)
                if terminal is None or (terminal["type"]=="final" and code):
                    raise ValueError("Scientific worker ended without a valid result")
                return terminal
            if len(line)>8192:
                raise ValueError("Oversized worker control message")
            row=json.loads(line)
            if row.pop("schema",None)!="swaralipi-worker-v1" or terminal is not None:
                raise ValueError("Malformed worker message")
            if row["type"]=="progress":
                self.update(job,row)
            elif row["type"] in {"final","error"}:
                terminal=row
            else:
                raise ValueError("Unknown worker message")
        stop_worker(proc)
        return {"type":"error","error_code":"TIMEOUT","message":"Analysis timed out. Try a shorter view."}
