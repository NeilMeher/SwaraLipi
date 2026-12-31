"""Siddhi regressions for level, source ambiguity, and exact path decoding."""
from itertools import product
from math import log2
from types import SimpleNamespace
import unittest

import numpy as np

from test_workstation import canonical, decode
from siddhi import CONFIG, Lattice, select, render
from pulse import pulse_candidates


def evidence(signal):
    source={"id":"a"*64,"sha256":"a"*64,"sample_rate":8000,"sample_count":len(signal),"span":[0,len(signal)]}
    return render(source,signal,{"mapping":"identity"})


class SiddhiTests(unittest.TestCase):
    def test_pulse_suggestions_leave_cycle_unresolved(self):
        source={"sample_rate":8000,"span":[120,48120]}
        samples=np.zeros(48000)
        for n in range(1600,48000,4000):
            samples[n:n+80]=np.exp(-np.arange(80)/13)
        suggestions=pulse_candidates(samples,source)
        self.assertTrue(any(abs(s["bpm"]-120)<2 for s in suggestions))
        self.assertTrue(all("sam" not in s and "taal" not in s for s in suggestions))
        self.assertEqual(pulse_candidates(np.ones(48000)*.3,source),[])

    def test_level_change_keeps_supported_path_and_native_samples(self):
        t=np.arange(8000)/8000
        phase=2*np.pi*(188*t+42*t*t)
        signal=.18*np.sin(phase)+.10*np.sin(2*phase)+.04*np.sin(3*phase)
        loud=evidence(signal)
        quiet=evidence(signal*.001)
        self.assertEqual(canonical(decode(canonical(quiet))),canonical(quiet))
        p=[r["selected"] for r in loud["frames"]]
        q=[r["selected"] for r in quiet["frames"]]
        self.assertGreater(sum(v is not None for v in q),70)
        self.assertGreaterEqual(sum(a==b for a,b in zip(p,q)),96)
        self.assertEqual([r["sample"] for r in quiet["frames"]],list(range(0,8000,80)))

    def test_digital_silence_stays_unresolved(self):
        packet=evidence(np.zeros(6400))
        self.assertTrue(packet["frames"])
        self.assertTrue(all(r["selected"] is None for r in packet["frames"]))
        self.assertEqual(packet["drone_hypotheses"],[])

    def test_small_path_matches_exhaustive_objective(self):
        f=np.array([110.,165.])
        potential=np.array([[.8,.3],[.25,.52],[.75,.42]])
        active=np.array([[True,True],[True,True],[False,True]])
        indices=np.tile([0,1],(3,1))
        bank=Lattice(SimpleNamespace(grid_hz=f),indices,potential,potential,np.tile(f,(3,1)),
                     np.ones(3),np.ones(3),np.zeros(3),active,-85.,())
        threshold=.24

        def score(path):
            if any(j>=0 and (not active[t,j] or potential[t,j]<threshold) for t,j in enumerate(path)):
                return -np.inf
            value=sum(potential[t,j]-threshold for t,j in enumerate(path) if j>=0)
            for a,b in zip(path,path[1:]):
                if (a<0)!=(b<0):
                    value-=CONFIG["switch"]
                if a>=0 and b>=0:
                    value-=CONFIG["transition"]*min(1,abs(1200*log2(f[b]/f[a]))/500)
            return value

        selected=select(bank,threshold)
        self.assertAlmostEqual(score(selected),max(score(p) for p in product((-1,0,1),repeat=3)))


if __name__=="__main__":
    unittest.main()
