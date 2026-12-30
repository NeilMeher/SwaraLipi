"""Reference invariants for pitch coordinates, segment inference and rhythm."""
from dataclasses import dataclass
from fractions import Fraction
from math import log

import numpy as np
from scipy.integrate import cumulative_trapezoid

CENTS_PER_NEPER = 1200 / log(2)


def relative_cents(melody, tonic):
    melody, tonic = np.asarray(melody), np.asarray(tonic)
    if (np.any(~np.isfinite(melody) | (melody <= 0))
            or np.any(~np.isfinite(tonic) | (tonic <= 0))):
        raise ValueError("Frequencies must be positive and finite")
    return CENTS_PER_NEPER * (np.log(melody) - np.log(tonic))


def dynamic_tonic_covariance(covariance):
    """Input ordering is melody log-Hz series followed by tonic log-Hz series."""
    covariance = np.asarray(covariance)
    n = len(covariance) // 2
    if covariance.shape != (2 * n, 2 * n):
        raise ValueError("Expected an equally sized melody and tonic covariance block")
    transform = CENTS_PER_NEPER * np.hstack((np.eye(n), -np.eye(n)))
    return transform @ covariance @ transform.T


def hertz_density_from_cents(p_cents, hertz, tonic_hz):
    return p_cents(relative_cents(hertz, tonic_hz)) * CENTS_PER_NEPER / hertz


def phase_integral(time, frequency):
    """Phase at the supplied sample times, zero at the first sample."""
    return 2 * np.pi * cumulative_trapezoid(frequency, x=time, initial=0)


def harmonic_frequency_information(time, f0, amplitudes, phases, variance):
    """Profile out unknown quadrature coefficients at each harmonic in real AWGN."""
    time = np.asarray(time, dtype=float)
    amplitudes, phases = np.asarray(amplitudes, dtype=float), np.asarray(phases, dtype=float)
    if amplitudes.ndim != 1 or amplitudes.shape != phases.shape or variance <= 0:
        raise ValueError("Expected one phase per harmonic and positive variance")
    h = np.arange(1, len(amplitudes) + 1)
    omega = 2 * np.pi * time[:, None] * h
    angle = f0 * omega + phases
    nuisance = np.column_stack((np.cos(angle), np.sin(angle)))
    derivative = (-omega * amplitudes * np.sin(angle)).sum(axis=1)
    residual = derivative - nuisance @ np.linalg.lstsq(nuisance, derivative, rcond=None)[0]
    return float(residual @ residual / variance)


@dataclass(frozen=True)
class Segment:
    start: int
    end: int
    state: str
    cost: float


def segment_top_k(segments, length, transition, k):
    """Return distinct event-ID paths sorted by cost, then path, on a finite DAG."""
    if length < 0 or k < 1:
        raise ValueError("Length must be nonnegative and k positive")
    segments = tuple(segments)
    if any(not 0 <= event.start < event.end <= length for event in segments):
        raise ValueError("Invalid segment interval")
    charts = [{} for _ in range(length + 1)]
    charts[0][None] = [(0, ())]
    for index, event in sorted(enumerate(segments), key=lambda item: item[1].end):
        incoming = charts[event.start]
        outgoing = charts[event.end].setdefault(event.state, [])
        for previous, paths in incoming.items():
            edge = transition(previous, event.state)
            if np.isfinite(edge):
                outgoing.extend((cost + edge + event.cost, path + (index,))
                                for cost, path in paths)
        outgoing.sort()
        del outgoing[k:]
    return sorted((cost + transition(state, None), path)
                  for state, paths in charts[length].items()
                  if np.isfinite(transition(state, None))
                  for cost, path in paths)[:k]


def tihai_attacks(phrase, inter_phrase_interval):
    """Translate a phrase's exact attack coordinates twice by span plus interval."""
    attacks = tuple(Fraction(position) for position in phrase)
    gap = Fraction(inter_phrase_interval)
    if not attacks or attacks[0] != 0 or any(a >= b for a, b in zip(attacks, attacks[1:])):
        raise ValueError("Expected increasing attack coordinates beginning at zero")
    if gap <= 0:
        raise ValueError("Consecutive repeated phrases need a positive inter-attack interval")
    shift = attacks[-1] + gap
    return tuple(repetition * shift + attack for repetition in range(3) for attack in attacks)
