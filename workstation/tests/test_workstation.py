import copy
from fractions import Fraction
from hashlib import sha256
import io
import json
from pathlib import Path
import sys
import tempfile
import threading
from time import monotonic,sleep
import unittest
from urllib.request import Request,urlopen

import numpy as np
from scipy.io import wavfile

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
sys.path.insert(0,str(ROOT/"engine"))

from bootstrap import V,digest
from analysis import compile_project,extract_rhythm
from audio import describe,prepare,source_ref,waveform
from backends import canonical,decode,from_packet,from_sama,from_external,manual,to_packet,validate,attach_separated_track
from evidence import Packet
from exporting import notation_svg,notation_text,pitch_midi
from project_store import Conflict,Store
from run import make_server,byte_range

FIXTURE=V/"fixtures/demo"


def sample():
    old=json.loads((FIXTURE/"clean.evidence.json").read_bytes())
    track=Packet.from_record(old["packet"])
    source=json.loads((FIXTURE/"clean.analysis.json").read_bytes())["source"]
    result=from_packet(track,source,track.revision,digest({"purpose":"contract-test"}))
    return result


def sa(source,hz=196.):
    return {"op":"set_sa","anchors":[[source["span"][0],hz]]}


class AcousticTests(unittest.TestCase):
    def test_float_wav_preserves_original_clock_and_level(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/"float.wav"
            signal=np.array([[.1,-.2],[.3,.4],[1.25,.6],[.7,-.8]],dtype=np.float32)
            wavfile.write(path,8000,signal)
            meta=describe(path)
            identity=sha256(path.read_bytes()).hexdigest()
            source=source_ref(meta,1,3)
            pcm,transform=prepare(path,source,0)
            self.assertEqual(source["sha256"],identity)
            self.assertEqual(meta["audio_encoding"],"ieee-float")
            self.assertEqual(transform["mapping"],"identity")
            self.assertEqual(transform["original_span"],[1,3])
            np.testing.assert_array_equal(pcm,signal[1:3,0])
            signal[1,0]=np.inf
            wavfile.write(path,8000,signal)
            with self.assertRaisesRegex(ValueError,"non-finite"):
                prepare(path,source_ref(describe(path),1,3),0)

    def test_hash_stable_acoustic_roundtrip(self):
        x=sample()
        self.assertEqual(canonical(decode(canonical(x))),canonical(x))
        rows=to_packet(x).frames
        self.assertEqual(rows[2].candidates[0].hz,x["frames"][2]["candidates"][0]["original_hz"])
        self.assertEqual([f.sample for f in rows],[f["sample"] for f in x["frames"]])

    def test_invalid_clock_duplicate_and_calibration(self):
        x=sample()
        for patch in [{"sample":x["source"]["span"][1]},{"support":[0,0]},{"selected":"unavailable"}]:
            wrong=copy.deepcopy(x);wrong["frames"][0].update(patch)
            with self.assertRaises(ValueError):validate(wrong)
        wrong=copy.deepcopy(x);wrong["score_semantics"]="calibrated-probability"
        with self.assertRaises(ValueError):validate(wrong)
        with self.assertRaises(ValueError):decode(b'{"repeat":1,"repeat":2}')

    def test_missing_multif0_and_alternative_trajectory(self):
        x=sample()
        frame=x["frames"][1]
        keep=frame["candidates"][0]
        frame["candidates"].append({**keep,"id":"secondary","rank":2,"original_hz":173.12,"role":"shared"})
        frame["selected"]=None
        frame["status"]="ambiguous"
        x["trajectories"]=[{"id":"possible-secondary","points":[{"sample":frame["sample"],"candidate":"secondary"}]}]
        validate(x)
        a=compile_project(x,[],[sa(x["source"])])
        self.assertIsNone(a["contour"][1]["conditional_f0_hz"])
        self.assertIsNone(a["contour"][1]["estimator_f0_hz"])
        revised=compile_project(x,[],[sa(x["source"]),{"op":"select_source_candidate","sample":frame["sample"],"candidate":"secondary"}])
        self.assertIsNone(revised["contour"][1]["estimator_f0_hz"])
        self.assertEqual(revised["contour"][1]["conditional_f0_hz"],173.12)

    def test_enriched_external_preserves_confidence_and_abstention(self):
        x=sample()
        s=x["source"]
        rows=[
          {"f0_hz":196,"voiced":True,"sample":0,"confidence_type":"raw_score","confidence":2.3,
           "candidates":[{"frequency_hz":196,"score":.75,"source_hypothesis":"melody","score_type":"raw_score"}]},
          {"f0_hz":391,"voiced":True,"abstained":True,"sample":160,"source_hypothesis":"ambiguous",
           "alternative_sources":["melody","drone"],"candidates":[{"frequency_hz":391,"score":.88,
           "source_hypothesis":"ambiguous"}]},
        ]
        imported=from_external(rows,s,{"id":"fixture","revision":"pinned-data-model","configuration_sha256":"b"*64})
        self.assertIsNone(imported["frames"][1]["selected"])
        self.assertEqual(imported["frames"][1]["voicing"]["alternative_sources"],["melody","drone"])
        self.assertEqual(imported["frames"][0]["voicing"]["confidence"],2.3)
        self.assertEqual(to_packet(imported).frames[1].candidates[0].role,"shared")

    def test_sama_original_refined_and_identity(self):
        x=sample(); s=x["source"]
        native={"schema_version":"1.0.0","score_semantics":"uncalibrated_salience","source_id":"synthetic label",
                "source_sha256":s["sha256"],"sample_count":s["sample_count"],"sample_rate":s["sample_rate"],
                "estimator_checkpoint":"pin","estimator_sha256":"c"*64,"penalty_policy":"reference",
                "frames":[{"centre_sample":160,"analysis_start_sample":30,"analysis_end_sample":420,
                          "candidates":[{"candidate_id":"c","original_hz":199.4,"original_salience":.75,
                             "penalized_salience":.5,"rank":1,"estimator":"sama","supported_peaks_hz":[201.5,399.6],
                             "retained_fraction":.8,"refinement":{"original_hz":199.4,"refined_hz":200.15,"accepted":True}}]}]}
        adapted=from_sama(native,s)
        frame=adapted["frames"][0]
        self.assertEqual(frame["support"],[30,420])
        self.assertIsNone(frame["selected"])
        self.assertEqual(frame["candidates"][0]["original_hz"],199.4)
        self.assertEqual(to_packet(adapted).frames[0].candidates[0].hz,200.15)
        with self.assertRaises(ValueError):from_sama(native,{**s,"sha256":"b"*64})

    def test_audio_original_clock_crop_and_waveform(self):
        wav=FIXTURE/"clean.wav"
        data=describe(wav)
        s=source_ref(data,31,1890)
        pcm,mapping=prepare(wav,s)
        self.assertEqual(mapping["mapping"],"identity")
        self.assertEqual(len(pcm),1859)
        peaks=waveform(pcm,31,10)
        self.assertEqual(peaks[0][0],31)
        self.assertEqual(peaks[-1][1],1890)
        self.assertEqual(data["sha256"],sha256(wav.read_bytes()).hexdigest())

    def test_separated_provenance_requires_identity_clock(self):
        e=sample()
        s=e["source"]
        adapted=attach_separated_track(e,derived_sha256="a"*64,original_count=s["sample_count"],
                                      original_rate=s["sample_rate"],provenance="authorized fixture")
        self.assertEqual(adapted["source"],s)
        self.assertEqual(adapted["preparation"]["derived_sha256"],"a"*64)
        with self.assertRaises(ValueError):
            attach_separated_track(e,derived_sha256="a"*64,original_count=s["sample_count"]+1,
                                   original_rate=s["sample_rate"],provenance="invalid")


class MusicalTests(unittest.TestCase):
    def setUp(self):
        self.e=sample()
        self.s=self.e["source"]
        self.seed=[sa(self.s)]
        self.a=compile_project(self.e,[],self.seed)
        self.note=next(n for n in self.a["notation"]["bhatkhande"] if n["swara"])

    def test_register_held_until_confirmed_contour_exact(self):
        e=copy.deepcopy(self.e)
        e["drone_hypotheses"]=[{"id":"known","hz":98,"score":None,"provenance":"synthetic fixture"}]
        ambiguous=compile_project(e,[])
        self.assertFalse(ambiguous["tonic"]["confirmed_register"])
        self.assertTrue(all(n["register"] is None for n in ambiguous["notation"]["roman"]))
        values=[x for x in self.a["contour"] if x["conditional_f0_hz"]]
        self.assertTrue(values)
        from math import log2
        for x in values:
            self.assertAlmostEqual(x["conditional_cents"],1200*log2(x["conditional_f0_hz"]/196),places=8)

    def test_sa_pitch_overlay_and_acoustic_identity(self):
        j=self.a["contour"][4]
        ops=[sa(self.s,392),{"op":"confirm_pitch","sample":j["sample"],"hz":205.75}]
        a=compile_project(self.e,[],ops,parent=self.a["revision"],previous=self.a)
        self.assertEqual(a["contour"][4]["estimator_f0_hz"],j["estimator_f0_hz"])
        self.assertEqual(a["contour"][4]["conditional_f0_hz"],205.75)
        self.assertEqual(a["acoustic_evidence_sha256"],self.a["acoustic_evidence_sha256"])
        self.assertTrue(a["provenance"]["manual_pitch_overlay"])
        self.assertEqual(a,compile_project(self.e,[],ops,parent=self.a["revision"],previous=self.a))

    def test_locked_source_and_note_edits(self):
        locked=self.seed+[{"op":"lock","id":self.note["id"]}]
        a=compile_project(self.e,[],locked)
        self.assertTrue(next(n for n in a["notation"]["roman"] if n["id"]==self.note["id"])["confirmed"])
        with self.assertRaisesRegex(ValueError,"locked"):
            compile_project(self.e,[],locked+[{"op":"confirm_pitch","sample":self.note["start"],"hz":203}],
                            parent=a["revision"],previous=a)
        with self.assertRaises(ValueError):
            compile_project(self.e,[],locked+[{"op":"change_note","id":self.note["id"],"coordinate":4}])
        b=compile_project(self.e,[],locked+[{"op":"reopen","id":self.note["id"]},{"op":"change_note",
                            "id":self.note["id"],"coordinate":6}],parent=a["revision"],previous=a)
        self.assertEqual(next(n for n in b["notation"]["roman"] if n["id"]==self.note["id"])["swara"],"M")

    def test_raga_revision_cannot_invent_evidence(self):
        c={"op":"set_raga_profile","profile":{"id":"wrong clue","active":["n"],"weight":1,"reference":"test fixture"}}
        b=compile_project(self.e,[],self.seed+[c],parent=self.a["revision"],previous=self.a)
        self.assertEqual(b["raga"]["status"],"unknown")
        self.assertGreater(b["raga"]["ranked_clues"][0]["contradiction"],0)
        self.assertEqual(b["acoustic_evidence_sha256"],self.a["acoustic_evidence_sha256"])
        self.assertTrue(all(b["contour"][i]["estimator_f0_hz"]==a["estimator_f0_hz"]
                            for i,a in enumerate(self.a["contour"])))

    def test_rhythm_sam_khali_and_tihai(self):
        s={"sample_rate":1000,"sample_count":9000}
        notes={"events":[{"id":str(i),"start":v,"end":v+100,"swara":"S"} for i,v in enumerate([0,500,1000,1500,2000,2500])]}
        cfg={"sam":2500,"mode":"cycle","cycle":4,"tempo":[[0,"60"]],"layakari":"3/2","vibhag":[0,2],"khali":[2]}
        r=extract_rhythm(cfg,s,notes)
        self.assertTrue(r["event_positions"]["5"]["sam"])
        self.assertTrue(r["event_positions"]["1"]["khali"])
        self.assertTrue(any(t["sam_aligned"] for t in r["tihai"]))
        first=list(r["event_positions"].values())[0]
        self.assertEqual(Fraction(first["matra"]),Fraction("-5/2"))
        with self.assertRaises(ValueError):extract_rhythm({**cfg,"tempo":[[0,"0"]]},s,notes)

    def test_export_roundtrip_and_descriptive_gesture(self):
        old=json.loads((FIXTURE/"meend.evidence.json").read_bytes())
        p=Packet.from_record(old["packet"])
        s=json.loads((FIXTURE/"meend.analysis.json").read_bytes())["source"]
        a=compile_project(from_packet(p,s,p.revision,digest({"meend":True})),[],[sa(s)])
        self.assertTrue(a["gestures"])
        self.assertTrue(all(g["label"] is None for g in a["gestures"]))
        self.assertTrue(any(abs(v["conditional_cents"]%100)>1 for v in a["contour"] if v["conditional_cents"] is not None))
        self.assertEqual(json.loads(canonical(self.a))["revision"],self.a["revision"])
        self.assertIn("Times refer to the original recording",notation_text(a,"bhatkhande"))
        self.assertIn("<svg",notation_svg(a,"paluskar"))
        self.assertEqual([(r["start"],r["end"]) for r in a["notation"]["roman"]],
                         [(r["start"],r["end"]) for r in a["notation"]["bhatkhande"]])

    def test_midi_bend_and_explicit_gap(self):
        import struct
        from math import log2
        source={"span":[100,180],"sample_rate":1000}
        track=[{"sample":100+20*i,"conditional_f0_hz":v} for i,v in enumerate([445.3,None,452.6])]
        midi=pitch_midi({"source":source,"contour":track})
        self.assertEqual(midi[:4],b"MThd")
        self.assertEqual(struct.unpack(">IHHH",midi[4:14]),(6,0,1,1000))
        self.assertEqual(struct.unpack(">I",midi[18:22])[0],len(midi)-22)
        data=midi[22+7:];events=[];clock=0
        while data and data[1]!=255:
            delta,status,lsb,msb=data[:4];data=data[4:]
            clock+=delta;events.append((clock,status,lsb,msb))
        self.assertEqual([v[0] for v in events if v[1]==128],[20,60])
        bend=next(v for v in events if v[1]==224)
        estimated_semitones=((bend[2]|bend[3]<<7)-8192)/4096
        self.assertAlmostEqual(estimated_semitones,12*log2(445.3/440),places=3)


class LocalServiceTests(unittest.TestCase):
    def test_persisted_revision_history_and_conflict(self):
        with tempfile.TemporaryDirectory() as folder:
            store=Store(folder)
            data=(FIXTURE/"clean.wav").read_bytes()
            project=store.ingest(io.BytesIO(data),len(data),"test.wav")
            ref=project["metadata"]
            s=source_ref(ref,*ref["span"])
            rows=[{"sample":k,"hz":196} for k in range(0,s["span"][1],160)]
            e=manual(s,rows)
            d=compile_project(e,[],[sa(s)])
            self.assertEqual(store.commit_revision(project["id"],d,e,None)["analysis"]["revision"],d["revision"])
            other=Store(folder)
            self.assertEqual(other.current(project["id"])["analysis"]["revision"],d["revision"])
            self.assertIsNone(other.move(project["id"],-1,d["revision"])["analysis"])
            self.assertEqual(other.move(project["id"],1,None)["analysis"]["revision"],d["revision"])
            with self.assertRaises(Conflict):other.commit_revision(project["id"],d,e,None)

    def test_ranges(self):
        self.assertEqual(byte_range("bytes=0-9",8),(0,8,True))
        self.assertEqual(byte_range("bytes=-3",8),(5,8,True))
        self.assertEqual(byte_range(None,8),(0,8,False))
        with self.assertRaises(ValueError):byte_range("bytes=9-",8)

    def test_end_to_end_worker_substitution_correction_and_cancel(self):
        with tempfile.TemporaryDirectory() as folder:
            with make_server(0,folder,ROOT/"dist") as server:
                thread=threading.Thread(target=server.serve_forever,daemon=True)
                thread.start()
                self.addCleanup(thread.join,2)
                base=f"http://127.0.0.1:{server.server_port}"
                def http(path,body=None,raw=False,headers=None):
                    headers=headers or {}
                    if body is not None:
                        headers={**headers,"X-SwaraLipi-Local":"1"}
                        if not raw:body=canonical(body)
                    with urlopen(Request(base+path,data=body,headers=headers),timeout=15) as result:
                        return (result.read(),result.status) if raw else json.load(result)
                def wait(job):
                    deadline=monotonic()+35
                    while monotonic()<deadline:
                        status=http("/api/jobs/"+job["id"])
                        if status["type"]!="progress":return status
                        sleep(.06)
                    self.fail("Job did not finish")
                try:
                    self.assertEqual(http("/api/status")["mode"],"local-worker")
                    wav=(FIXTURE/"clean.wav").read_bytes()
                    body,_=http("/api/projects",wav,True,{"X-Audio-Name":"Synthetic%20test.wav"})
                    stored=json.loads(body);path="/api/projects/"+stored["id"]
                    chunk,status=http(path+"/audio",raw=True,headers={"Range":"bytes=0-11"})
                    self.assertEqual((chunk,status),(wav[:12],206))
                    initial=wait(http(path+"/analyse",{"expected_revision":None,"commands":[sa(stored["metadata"])]}))
                    self.assertEqual(initial["type"],"final",initial)
                    result=http(path)
                    a=result["analysis"]
                    self.assertTrue(a["contour"])
                    self.assertEqual(a["backend"]["id"],"MAHASUTRA-II-adaptive")
                    live=wait(http(path+"/analyse",{"expected_revision":a["revision"],"provider":"source-auto",
                                                     "commands":[sa(a["source"])]}))
                    self.assertEqual(live["type"],"final",live)
                    a=http(path)["analysis"]
                    self.assertEqual(a["backend"]["id"],"swaralipi-source-auto-1")
                    siddhi=wait(http(path+"/analyse",{"expected_revision":a["revision"],"provider":"siddhi",
                                                       "commands":[sa(a["source"])]}))
                    self.assertEqual(siddhi["type"],"final",siddhi)
                    a=http(path)["analysis"]
                    self.assertEqual(a["backend"]["id"],"siddhi-persistent-spectrum-v1")
                    corrected=wait(http(path+"/correct",{"expected_revision":a["revision"],"commands":[sa(a["source"],198)]}))
                    self.assertEqual(corrected["type"],"final",corrected)
                    b=http(path)["analysis"]
                    self.assertEqual(a["acoustic_evidence_sha256"],b["acoustic_evidence_sha256"])
                    self.assertEqual(http(path+"/undo",{"expected_revision":b["revision"]})["analysis"]["revision"],a["revision"])
                    self.assertEqual(http(path+"/redo",{"expected_revision":a["revision"]})["analysis"]["revision"],b["revision"])
                    alternate=manual(b["source"],[{"sample":r["sample"],"hz":197.55} for r in b["contour"]])
                    swapped=wait(http(path+"/import-evidence",{"expected_revision":b["revision"],"span":b["source"]["span"],
                                                            "evidence":alternate,"commands":[sa(b["source"])]}))
                    self.assertEqual(swapped["type"],"final",swapped)
                    c=http(path)["analysis"]
                    self.assertEqual(c["backend"]["id"],"user-contour")
                    self.assertEqual(c["source"],b["source"])
                    active=http(path+"/analyse",{"expected_revision":c["revision"]})
                    http("/api/jobs/"+active["id"],{})
                    self.assertEqual(wait(active)["type"],"cancelled")
                    self.assertEqual(http(path)["analysis"]["revision"],c["revision"])
                finally:
                    server.shutdown()


if __name__=="__main__":
    unittest.main()
