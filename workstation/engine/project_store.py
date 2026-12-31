"""Local SQLite project history, original WAV custody and evidence references."""
from contextlib import contextmanager
import json
from pathlib import Path
import sqlite3
from tempfile import NamedTemporaryFile
import uuid

from audio import describe
from backends import canonical,sha,validate


class Conflict(ValueError):
    pass


class Store:
    def __init__(self,root):
        self.root=Path(root).resolve()
        (self.root/"audio").mkdir(parents=True,exist_ok=True)
        (self.root/"evidence").mkdir(exist_ok=True)
        (self.root/"jobs").mkdir(exist_ok=True)
        self.database=self.root/"workstation.sqlite3"
        with self.connection() as db:
            db.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS project(
                id TEXT PRIMARY KEY, name TEXT NOT NULL, metadata TEXT NOT NULL, head INT NOT NULL DEFAULT 0);
            CREATE TABLE IF NOT EXISTS revision(
                project_id TEXT NOT NULL REFERENCES project(id), position INT NOT NULL, digest TEXT NOT NULL,
                document TEXT NOT NULL, evidence_ref TEXT NOT NULL, PRIMARY KEY(project_id,position));
            CREATE UNIQUE INDEX IF NOT EXISTS revision_digest ON revision(project_id,digest);
            CREATE TABLE IF NOT EXISTS archived_revision(
                project_id TEXT NOT NULL REFERENCES project(id), digest TEXT NOT NULL,
                document TEXT NOT NULL, evidence_ref TEXT NOT NULL, PRIMARY KEY(project_id,digest));
            """)

    @contextmanager
    def connection(self):
        db=sqlite3.connect(self.database,timeout=5)
        db.row_factory=sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        try:
            with db:
                yield db
        finally:
            db.close()

    def ingest(self,stream,size,name):
        import wave
        with NamedTemporaryFile(dir=self.root/"audio",suffix=".wav",delete=False) as tmp:
            temporary=Path(tmp.name)
        try:
            remaining=size
            with temporary.open("wb") as out:
                while remaining:
                    data=stream.read(min(remaining,65536))
                    if not data:
                        raise ValueError("Incomplete audio upload")
                    out.write(data)
                    remaining-=len(data)
            try:
                info=describe(temporary)
            except (wave.Error,EOFError) as error:
                raise ValueError("Import a supported PCM or IEEE float WAV recording") from error
            target=self.root/"audio"/(info["sha256"]+".wav")
            if not target.exists():
                temporary.replace(target)
            key=uuid.uuid4().hex
            with self.connection() as db:
                db.execute("INSERT INTO project(id,name,metadata) VALUES(?,?,?)",
                           (key,(name.strip() or "Recording")[:120],json.dumps(info)))
            return self.current(key)
        finally:
            temporary.unlink(missing_ok=True)

    def current(self,key):
        with self.connection() as db:
            row=db.execute("SELECT * FROM project WHERE id=?",(key,)).fetchone()
            if row is None:
                raise KeyError("Project unavailable")
            rev=db.execute("SELECT * FROM revision WHERE project_id=? AND position=?",(key,row["head"])).fetchone()
            latest=db.execute("SELECT COALESCE(MAX(position),0) FROM revision WHERE project_id=?",(key,)).fetchone()[0]
        return {"id":key,"name":row["name"],"metadata":json.loads(row["metadata"]),
                "analysis":json.loads(rev["document"]) if rev else None,"evidence_ref":rev["evidence_ref"] if rev else None,
                "can_undo":row["head"]>0,"can_redo":row["head"]<latest}

    def catalog(self):
        with self.connection() as db:
            return [dict(r) for r in db.execute("SELECT id,name,head>0 AS analysed FROM project ORDER BY rowid DESC LIMIT 60")]

    def rename(self,key,name):
        if not isinstance(name,str) or not name.strip() or len(name.strip())>120:
            raise ValueError("Project name must contain 1–120 characters")
        with self.connection() as db:
            if not db.execute("UPDATE project SET name=? WHERE id=?",(name.strip(),key)).rowcount:
                raise KeyError("Project unavailable")
        return self.current(key)

    def duplicate(self,key):
        new=uuid.uuid4().hex
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row=db.execute("SELECT * FROM project WHERE id=?",(key,)).fetchone()
            if row is None:
                raise KeyError("Project unavailable")
            db.execute("INSERT INTO project VALUES(?,?,?,?)",(new,row["name"][:114]+" copy",row["metadata"],row["head"]))
            db.execute("INSERT INTO revision SELECT ?,position,digest,document,evidence_ref FROM revision WHERE project_id=?",(new,key))
            db.execute("INSERT INTO archived_revision SELECT ?,digest,document,evidence_ref FROM archived_revision WHERE project_id=?",(new,key))
        return self.current(new)

    def audio_path(self,project):
        return self.root/"audio"/(project["metadata"]["sha256"]+".wav")

    def evidence_path(self,reference):
        if not isinstance(reference,str) or len(reference)!=64 or set(reference)-set("0123456789abcdef"):
            raise ValueError("Invalid evidence reference")
        return self.root/"evidence"/(reference+".json")

    def commit_revision(self,key,document,evidence,expected):
        validate(evidence,document["source"])
        payload=canonical(evidence)
        ref=sha(payload)
        if ref!=document["acoustic_evidence_sha256"]:
            raise ValueError("Document and evidence hashes disagree")
        check={k:v for k,v in document.items() if k!="revision"}
        if sha(canonical(check))!=document["revision"] or document["parent_revision"]!=expected:
            raise ValueError("Invalid revision or parent identity")
        target=self.evidence_path(ref)
        if not target.exists():
            with NamedTemporaryFile(dir=target.parent,delete=False) as tmp:
                tmp.write(payload)
                temporary=Path(tmp.name)
            try:
                temporary.replace(target)
            finally:
                temporary.unlink(missing_ok=True)
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row=db.execute("SELECT head FROM project WHERE id=?",(key,)).fetchone()
            if row is None:
                raise KeyError("Project unavailable")
            head=row["head"]
            old=db.execute("SELECT digest FROM revision WHERE project_id=? AND position=?",(key,head)).fetchone()
            if expected!=(old["digest"] if old else None):
                raise Conflict("The project changed during analysis. Reopen its current revision.")
            db.execute("INSERT OR IGNORE INTO archived_revision VALUES(?,?,?,?)",
                       (key,document["revision"],canonical(document).decode(),ref))
            db.execute("DELETE FROM revision WHERE project_id=? AND position>?",(key,head))
            db.execute("INSERT INTO revision VALUES(?,?,?,?,?)",
                       (key,head+1,document["revision"],canonical(document).decode(),ref))
            db.execute("UPDATE project SET head=? WHERE id=?",(head+1,key))
        return self.current(key)

    def move(self,key,step,expected):
        if step not in (1,-1):
            raise ValueError("Invalid history step")
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row=db.execute("SELECT head FROM project WHERE id=?",(key,)).fetchone()
            if row is None:
                raise KeyError("Project unavailable")
            position=row["head"]
            prior=db.execute("SELECT digest FROM revision WHERE project_id=? AND position=?",(key,position)).fetchone()
            if expected!=(prior["digest"] if prior else None):
                raise Conflict("History pointer changed")
            next_pos=position+step
            if next_pos==0 or db.execute("SELECT 1 FROM revision WHERE project_id=? AND position=?",
                                         (key,next_pos)).fetchone():
                db.execute("UPDATE project SET head=? WHERE id=?",(next_pos,key))
        return self.current(key)
