"""Run a local SwaraLipi workstation with an isolated scientific worker."""
import argparse
from functools import partial
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import json
import mimetypes
import os
from pathlib import Path
import re
from urllib.parse import unquote,urlsplit
import sys
import subprocess
import webbrowser

ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT/"engine"))
from audio import MAX_AUDIO_BYTES
from backends import canonical
from exporting import pitch_midi
from jobs import Supervisor
from project_store import Conflict,Store

ROUTE=re.compile(r"^/api/projects/([a-f0-9]{32})(?:/([a-z-]+))?$")
JOB=re.compile(r"^/api/jobs/([a-f0-9]{32})$")
MIMES={".js":"text/javascript; charset=utf-8",".css":"text/css; charset=utf-8",".json":"application/json",
       ".html":"text/html; charset=utf-8",".wav":"audio/wav",".svg":"image/svg+xml"}
MAX_JSON=32*1024*1024


def byte_range(value,total):
    if value is None:
        return 0,total,False
    match=re.fullmatch(r"bytes=(\d*)-(\d*)",value)
    if match is None or (not match[1] and not match[2]) or total==0:
        raise ValueError("Invalid Range")
    if not match[1]:
        count=int(match[2])
        if count<1:
            raise ValueError("Invalid Range")
        return max(0,total-count),total,True
    start=int(match[1])
    end=min(total,int(match[2])+1) if match[2] else total
    if not 0<=start<end:
        raise ValueError("Range outside recording")
    return start,end,True


class Handler(BaseHTTPRequestHandler):
    server_version="SwaraLipiResearch/1"

    def __init__(self,*args,store,supervisor,static,**kwargs):
        self.store,self.supervisor,self.static=store,supervisor,static
        super().__init__(*args,**kwargs)

    def log_message(self,format,*args):
        # Keep recordings and query inputs out of local server logs.
        return

    def trusted(self,write=False):
        port=self.server.server_port
        host=self.headers.get("Host")
        if host not in {f"127.0.0.1:{port}",f"localhost:{port}"}:
            raise PermissionError("This workstation is local only")
        if write:
            if self.headers.get("X-SwaraLipi-Local")!="1":
                raise PermissionError("Use the local workstation client")
            origin=self.headers.get("Origin")
            if origin and origin!=("http://"+host):
                raise PermissionError("Incorrect workstation origin")

    def headers_end(self,kind,length,code=200,extra=None):
        self.send_response(code)
        self.send_header("Content-Type",kind)
        self.send_header("Content-Length",str(length))
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("Referrer-Policy","no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self'; "
                         "img-src 'self' data:; media-src 'self' blob:; object-src 'none'; base-uri 'none'; frame-ancestors 'none'")
        if self.path.startswith("/api"):
            self.send_header("Cache-Control","no-store")
        for k,v in (extra or {}).items():
            self.send_header(k,v)
        self.end_headers()

    def data(self,val,code=200):
        payload=canonical(val)
        self.headers_end("application/json; charset=utf-8",len(payload),code)
        self.wfile.write(payload)

    def file(self,path,with_range=False):
        length=path.stat().st_size
        val=self.headers.get("Range") if with_range else None
        try:
            a,b,partial=byte_range(val,length)
        except ValueError:
            self.headers_end("text/plain",0,416,{"Content-Range":f"bytes */{length}"})
            return
        mime=MIMES.get(path.suffix,mimetypes.guess_type(path.name)[0] or "application/octet-stream")
        extra={"Accept-Ranges":"bytes"} if with_range else {}
        if partial:
            extra["Content-Range"]=f"bytes {a}-{b-1}/{length}"
        self.headers_end(mime,b-a,206 if partial else 200,extra)
        with path.open("rb") as stream:
            stream.seek(a)
            remaining=b-a
            while remaining:
                chunk=stream.read(min(remaining,65536))
                if not chunk:
                    break
                self.wfile.write(chunk)
                remaining-=len(chunk)

    def content_length(self,cap):
        length=int(self.headers.get("Content-Length",0))
        if not 0<length<=cap:
            raise ValueError("Request body length is missing or exceeds the local limit")
        return length

    def get_json(self):
        return json.loads(self.rfile.read(self.content_length(MAX_JSON)))

    def do_GET(self):
        self.route(False)

    def do_POST(self):
        self.route(True)

    def route(self,write):
        try:
            self.trusted(write)
            url=urlsplit(self.path)
            path=url.path
            if path=="/api/status" and not write:
                self.data({"contract":"swaralipi-workstation-v1","mode":"local-worker","max_view_seconds":15})
            elif path=="/api/projects":
                if write:
                    name=unquote(self.headers.get("X-Audio-Name","Recording"))
                    self.data(self.store.ingest(self.rfile,self.content_length(MAX_AUDIO_BYTES),name),201)
                else:
                    self.data(self.store.catalog())
            elif (m:=JOB.fullmatch(path)):
                self.data(self.supervisor.cancel(m[1]) if write else self.supervisor.status(m[1]))
            elif (m:=ROUTE.fullmatch(path)):
                self.project(m[1],m[2],write)
            elif path.startswith("/api/") or write:
                raise KeyError("Endpoint unavailable")
            else:
                relative=unquote(path).lstrip("/") or "index.html"
                file=(self.static/relative).resolve()
                if not file.is_relative_to(self.static) or not file.is_file():
                    raise KeyError("File unavailable")
                self.file(file,with_range=file.suffix==".wav")
        except (BrokenPipeError,ConnectionResetError):
            pass
        except PermissionError as error:
            self.data({"error":str(error)},403)
        except (KeyError,FileNotFoundError) as error:
            self.data({"error":str(error)},404)
        except Conflict as error:
            self.data({"error":str(error)},409)
        except (ValueError,TypeError,AttributeError,EOFError,IndexError) as error:
            self.data({"error":str(error)},400)

    def project(self,key,action,write):
        project=self.store.current(key)
        if not write and action is None:
            self.data(project)
            return
        if not write and action=="audio":
            self.file(self.store.audio_path(project),with_range=True)
            return
        if not write and action=="evidence":
            ref=project["evidence_ref"]
            if ref is None:
                raise KeyError("No acoustic evidence has been saved")
            self.file(self.store.evidence_path(ref))
            return
        if not write and action=="midi":
            if project["analysis"] is None:
                raise KeyError("No analysis is saved")
            data=pitch_midi(project["analysis"])
            self.headers_end("audio/midi",len(data),extra={"Content-Disposition":'attachment; filename="swaralipi-pitch.mid"'})
            self.wfile.write(data)
            return
        if write and action in {"analyse","correct","import-sama","import-evidence","import-conservative"}:
            args=self.get_json()
            upload=None
            if action in {"import-sama","import-evidence","import-conservative"}:
                upload=canonical(args.pop("evidence"))
            result=self.supervisor.start(key,{**args,"operation":action},upload)
            self.data(result,202)
            return
        if write and action in {"undo","redo"}:
            args=self.get_json()
            self.data(self.store.move(key,-1 if action=="undo" else 1,args.get("expected_revision")))
            return
        if write and action=="rename":
            self.data(self.store.rename(key,self.get_json()["name"]))
            return
        if write and action=="duplicate":
            self.data(self.store.duplicate(key),201)
            return
        raise KeyError("Project action unavailable")


def make_server(port,data,static):
    root=Path(static).resolve()
    if not (root/"index.html").is_file():
        raise ValueError("Build the static workstation with build_web.py before launching")
    store=Store(data)
    supervisor=Supervisor(store)
    server=ThreadingHTTPServer(("127.0.0.1",port),partial(Handler,store=store,supervisor=supervisor,static=root))
    server.supervisor=supervisor
    return server


def open_desktop(url,data):
    if os.name=="nt":
        system=Path(os.environ.get("ProgramFiles(x86)",r"C:\Program Files (x86)"))
        edge=system/"Microsoft/Edge/Application/msedge.exe"
        if edge.is_file():
            browser_profile=Path(data).resolve().parent/"desktop-profile"
            subprocess.Popen([str(edge),"--app="+url,"--user-data-dir="+str(browser_profile),"--no-first-run"])
            return
    webbrowser.open(url)


if __name__=="__main__":
    args=argparse.ArgumentParser(description=__doc__)
    args.add_argument("--port",type=int,default=8765)
    args.add_argument("--data",type=Path,default=ROOT/"local/projects")
    args.add_argument("--static",type=Path,default=ROOT/"dist")
    launch=args.add_mutually_exclusive_group()
    launch.add_argument("--open",action="store_true")
    launch.add_argument("--desktop",action="store_true",help="Open the on-device Edge app window when available")
    a=args.parse_args()
    with make_server(a.port,a.data,a.static) as server:
        url=f"http://127.0.0.1:{server.server_port}"
        print(f"SwaraLipi local workstation: {url}",flush=True)
        if a.open:
            webbrowser.open(url)
        elif a.desktop:
            open_desktop(url,a.data)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.supervisor.shutdown()
