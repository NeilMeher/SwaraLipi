"""Frozen development gate for vetted, same-clock source evidence.

This is a correction to a supplied baseline trajectory, not an automatic
estimator of the nominal drone or of target presence.
"""
import numpy as np

PARAMETERS = {"odd_envelope_threshold": 0.1, "raw_support_threshold": 0.85,
              "clean_octave_support_threshold": 0.5, "analysis_window": 80}
CONFIG_SHA256 = "2540b13b2a5ec15651af5df4d061f483714592a54535e4f72c493843bad343ea"


def choose(candidates, raw_tracks, baseline, residual_ratio, odd_deviation, supplied_drone):
    """Return the frozen result and the selected replacement row (or -1)."""
    candidates = np.asarray(candidates, dtype=float)
    raw_tracks = np.asarray(raw_tracks, dtype=bool)
    baseline = np.asarray(baseline, dtype=float)
    residual_ratio = np.asarray(residual_ratio, dtype=float)
    odd_deviation = np.asarray(odd_deviation, dtype=float)
    n = len(baseline)
    if (baseline.ndim != 1 or candidates.ndim != 2 or candidates.shape[1] != n
            or raw_tracks.shape != (len(candidates),) or not raw_tracks.any() or raw_tracks.all()
            or residual_ratio.shape != (n,) or odd_deviation.shape != (n,)
            or not np.isfinite(supplied_drone) or supplied_drone <= 0):
        raise ValueError("Expected both branches on one clock and a supplied positive drone frequency")
    with np.errstate(divide="ignore", invalid="ignore"):
        raw_dist = abs(1200*np.log2(candidates[raw_tracks]/supplied_drone))
        clean_dist = abs(1200*np.log2(candidates[~raw_tracks]/(2*supplied_drone)))
        old_dist = abs(1200*np.log2(baseline/(2*supplied_drone)))
    def support(distance):
        return np.mean(np.exp(-.5*(np.where(np.isfinite(distance),distance,np.inf)/25)**2),axis=0)

    eligible = ((old_dist<=50) & (residual_ratio>=.15)
                & (support(raw_dist)>=PARAMETERS["raw_support_threshold"])
                & (support(clean_dist)>=PARAMETERS["clean_octave_support_threshold"])
                & (odd_deviation>=PARAMETERS["odd_envelope_threshold"]))
    estimate = baseline.copy()
    replacement = np.full(n,-1,dtype=int)
    for index in np.flatnonzero(eligible):
        rows = np.flatnonzero(raw_tracks)[raw_dist[:,index]<=35]
        if len(rows):
            logs = np.log(candidates[rows,index])
            row = rows[np.argmin(abs(logs-np.median(logs)))]
            estimate[index] = candidates[row,index]
            replacement[index] = row
    return estimate,replacement
