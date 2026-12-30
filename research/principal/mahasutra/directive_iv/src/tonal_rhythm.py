"""Tonic uncertainty, contextual target metadata and rational rhythmic phase."""
from dataclasses import dataclass,asdict
from fractions import Fraction
from math import isfinite,log,sqrt
import numpy as np

K=1200/log(2)


@dataclass(frozen=True)
class Tonic:
    id: str
    anchors: tuple
    status: str="hypothesis"
    branch_cost: float=0

    def __post_init__(self):
        if not self.id or not self.anchors or self.branch_cost<0 or not isfinite(self.branch_cost):
            raise ValueError("Invalid tonic branch")
        for sample,hz,sigma in self.anchors:
            if not isinstance(sample,int) or sample<0 or not isfinite(hz) or hz<=0 or (
                    sigma is not None and (not isfinite(sigma) or sigma<0)):
                raise ValueError("Invalid tonic anchor")
        if any(a[0]>=b[0] for a,b in zip(self.anchors,self.anchors[1:])):
            raise ValueError("Tonic anchors must be strictly ordered")

    def evaluate(self,samples):
        x,h,s=zip(*self.anchors)
        log_hz=np.interp(samples,x,np.log(h))
        # Interpolate declared pointwise SD as a heuristic; no independent-anchor assumption.
        sd=np.interp(samples,x,[np.nan if value is None else value for value in s])
        return log_hz,sd


def propagate(sigma_pitch,sigma_sa,covariance):
    if any(not isfinite(x) for x in (sigma_pitch,sigma_sa,covariance)) or min(sigma_pitch,sigma_sa)<0:
        raise ValueError("Invalid uncertainty")
    if abs(covariance)>sigma_pitch*sigma_sa+1e-15:
        raise ValueError("Impossible covariance")
    return K*sqrt(max(0,sigma_pitch*sigma_pitch+sigma_sa*sigma_sa-2*covariance))


@dataclass(frozen=True)
class Rhythm:
    id: str
    rate: int
    tempo: tuple                # (original sample, rational BPM)
    sam: int
    cycle: int
    vibhag: tuple=()
    khali: tuple=()
    layakari: str="1"

    def __post_init__(self):
        if self.rate<=0 or self.cycle<=0 or not self.tempo or self.sam<0 or self.tempo[0][0]!=0:
            raise ValueError("Invalid rhythm context")
        if any(Fraction(bpm)<=0 for _,bpm in self.tempo) or any(
            a[0]>=b[0] for a,b in zip(self.tempo,self.tempo[1:])
        ):
            raise ValueError("Tempo knots must increase with positive BPM")
        if Fraction(self.layakari)<=0:
            raise ValueError("Invalid subdivision")
        if self.vibhag and (self.vibhag[0]!=0 or sorted(set(self.vibhag))!=list(self.vibhag)
                            or self.vibhag[-1]>=self.cycle):
            raise ValueError("Vibhag positions must increase within cycle")
        if not set(self.khali)<=set(self.vibhag):
            raise ValueError("Khali must refer to a Vibhag boundary")

    def integrated(self,sample):
        total=Fraction()
        for i,(left,b) in enumerate(self.tempo):
            if sample<=left:
                break
            right,next_b=self.tempo[i+1] if i+1<len(self.tempo) else (sample,b)
            elapsed=min(sample,right)-left
            tempo0=Fraction(b)
            linear=(Fraction(next_b)-tempo0)*Fraction(elapsed,2*(right-left))
            total+=Fraction(elapsed,60*self.rate)*(tempo0+linear)
        return total

    def beat(self,sample):
        return self.integrated(sample)-self.integrated(self.sam)

    def place(self,sample):
        beat=self.beat(sample)
        return {"matra":str(beat),"cycle_index":int(beat//self.cycle),
                "cycle_phase":str(beat%self.cycle),"hypothesis":self.id}


def tihai(attacks,rhythm,tolerance=Fraction(1,8)):
    """Propose equal translated threefold patterns, independent of Sam validity."""
    output=[]
    for length in range(2,min(8,len(attacks)//3)+1):
        for i in range(len(attacks)-3*length+1):
            groups=[attacks[i+j*length:i+(j+1)*length] for j in range(3)]
            p=[[rhythm.beat(x) for x in group] for group in groups]
            offsets=[[x-row[0] for x in row] for row in p]
            translations=[p[1][0]-p[0][0],p[2][0]-p[1][0]]
            error=max(abs(translations[0]-translations[1]),
                      max(abs(a-b) for row in offsets[1:] for a,b in zip(row,offsets[0])))
            if error<=tolerance:
                phase=p[-1][-1]%rhythm.cycle
                alignment=min(phase,rhythm.cycle-phase)<=tolerance
                output.append({"attack_start":groups[0][0],"attack_end":groups[-1][-1],
                    "attacks_per_repeat":length,"phrase_attack_span":str(offsets[0][-1]),
                    "inter_phrase_attack_gap":str(translations[0]-offsets[0][-1]),
                    "error_beats":str(error),"sam_aligned":alignment,
                    "interpretation":"timing candidate; repetition intent unresolved"})
    return output
