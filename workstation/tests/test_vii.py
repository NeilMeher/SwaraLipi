"""Focused regression tests for VII release features."""
import copy
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest

import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parent))
from test_workstation import sample,sa,FIXTURE
from analysis import compile_project
from backends import from_conservative,candidate
from conservative import choose
from project_store import Store


class ViiTests(unittest.TestCase):
    def test_frozen_gate_covers_supported_octave_without_filling_absent(self):
        matrix=np.vstack((np.full((13,3),110.),np.full((13,3),220.)))
        baseline=np.array([220.,np.nan,220.])
        pitch,selected=choose(matrix,[True]*13+[False]*13,baseline,[.3,.3,.3],[.1,.2,.0999],110.)
        np.testing.assert_equal(pitch,[110.,np.nan,220.])
        self.assertEqual(selected.tolist(),[0,-1,-1])
        # A conflicting true octave over the same evidence cannot be distinguished by this gate.
        self.assertNotEqual(pitch[0],220.)

    def test_import_conservative_retains_native_evidence_and_baseline(self):
        e=sample()
        for f in e["frames"]:
            f["candidates"]=[candidate("low",110.,1),candidate("high",220.,2)]
            f["selected"]="high"
        f=e["frames"][2]
        f["selected"]=None
        f["status"]="ambiguous"
        bundle={"schema":"swaralipi-conservative-input-v1","evidence":e,"supplied_drone_hz":110.,
                "features":[{"sample":f["sample"],"residual_ratio":.2,"odd_envelope_deviation_80ms":.2}
                            for f in e["frames"]],
                "tracks":[{"branch":branch,"candidate_ids":[id]*len(e["frames"])}
                          for branch,id in ([("raw","low")]*13+[("reconstructed","high")]*13)]}
        observed=from_conservative(bundle,e["source"])
        self.assertEqual(observed["frames"][0]["selected"],"low")
        self.assertEqual(e["frames"][0]["selected"],"high")
        self.assertIsNone(observed["frames"][2]["selected"])
        self.assertEqual(observed["trajectories"][-1]["points"][0]["candidate"],"high")
        self.assertEqual(observed["frames"][0]["candidates"],e["frames"][0]["candidates"])
        with self.assertRaises(ValueError):
            from_conservative({**bundle,"reference_pitch_hz":110.},e["source"])

    def test_project_rename_duplicate_and_reopen(self):
        with tempfile.TemporaryDirectory() as directory:
            s=Store(directory)
            data=(FIXTURE/"clean.wav").read_bytes()
            original=s.ingest(io.BytesIO(data),len(data),"Original")
            renamed=s.rename(original["id"],"Practice")
            another=s.duplicate(original["id"])
            self.assertNotEqual(another["id"],renamed["id"])
            self.assertEqual(another["metadata"],renamed["metadata"])
            self.assertEqual(s.audio_path(renamed),s.audio_path(another))
            self.assertEqual(Store(directory).current(original["id"])["name"],"Practice")

    def test_note_insertion_clear_preserve_original_clock_and_pitch(self):
        e=sample();base=[sa(e["source"])]
        a=compile_project(e,[],base)
        note=next(row for row in a["notation"]["roman"] if row["swara"] is not None)
        lo,hi=note["start"],note["end"]
        op={"op":"insert_note","id":note["id"],"start":lo+(hi-lo)//3,"end":lo+2*(hi-lo)//3,"coordinate":6}
        b=compile_project(e,[],base+[op],parent=a["revision"],previous=a)
        inserted=next(row for row in b["notation"]["roman"] if row["start"]==op["start"] and row["end"]==op["end"])
        self.assertEqual(inserted["swara"],"M")
        c=compile_project(e,[],base+[op,{"op":"clear_note","id":inserted["id"]}],parent=b["revision"],previous=b)
        self.assertTrue(any(row["id"]==inserted["id"] and row["swara"] is None for row in c["notation"]["roman"]))
        self.assertEqual([x["conditional_f0_hz"] for x in a["contour"]],[x["conditional_f0_hz"] for x in c["contour"]])
        self.assertEqual(c["acoustic_evidence_sha256"],a["acoustic_evidence_sha256"])


if __name__=="__main__":
    unittest.main()
