"""Target pitch hypotheses from adaptive level evidence and persistent spectra."""
from dataclasses import dataclass
import json

import numpy as np

from backends import base, candidate, sha
from bootstrap import RESEARCH
from acoustic_v2 import acf_proposals, observe, strong_peaks
from scipy.signal import find_peaks


CONFIG = {
    "background_quantile": .22,
    "fit_bins": 40,
    "fit_quantile": .45,
    "relative_floor_db": 34.,
    "numerical_floor_db": -103.,
    "stationary_overlap_cents": 50.,
    "stationary_fraction": .27,
    "residual_fraction": .17,
    "independent_fraction": .105,
    "persistent_bandwidth_hz": 21.,
    "residual_acf_weight": .16,
    "transition": .28,
    "switch": .085,
    "margin": .44,
}


@dataclass(frozen=True)
class Lattice:
    obs: object
    indices: np.ndarray
    potential: np.ndarray
    salience: np.ndarray
    refined_hz: np.ndarray
    residual: np.ndarray
    independent: np.ndarray
    replaced: np.ndarray
    active: np.ndarray
    level_floor: float
    anchors: tuple


def settings():
    return (RESEARCH/"directive_ii/configs/reference_engine.json").read_bytes()


def background_spectrum(spectrum, energetic, config):
    """Scale a robust persistent spectral direction independently in each frame."""
    persistent = np.quantile(spectrum[energetic], config["background_quantile"], axis=0)
    # Broadband components are poor anchors for a persistent harmonic source.
    persistent = np.maximum(0., persistent - np.median(persistent)).astype(np.float32)
    bins = np.argsort(-persistent, kind="stable")[:config["fit_bins"]]
    bins = bins[persistent[bins] > max(1e-7, .08*persistent.max())]
    if not len(bins):
        return persistent, np.zeros_like(spectrum)
    ratios = spectrum[:, bins] / persistent[bins]
    scales = np.quantile(ratios, config["fit_quantile"], axis=1).astype(np.float32)
    return persistent, scales[:, None] * persistent[None, :]


def build_lattice(obs, config=CONFIG, *, absolute_gate=False, background=True):
    observation_config=json.loads(settings())
    analysis_rate=observation_config["rate"]
    fft_size=observation_config["fft_samples"]
    floor = (-46. if absolute_gate else max(config["numerical_floor_db"],
                                             float(np.quantile(obs.energy_db, .90) - config["relative_floor_db"])))
    energetic = obs.energy_db >= floor
    persistent, shaped = background_spectrum(obs.spectrum, energetic, config) if energetic.any() else (
        np.zeros(obs.spectrum.shape[1], dtype=np.float32), np.zeros_like(obs.spectrum))
    persistent_norm = float(np.linalg.norm(persistent))
    anchor_scores = np.zeros(len(obs.grid_hz), dtype=np.float32)
    anchors = ()
    if persistent_norm >= .10 and len(obs.energy_db) >= 35:
        anchor_scores = (obs.templates @ (persistent / persistent_norm))**2
        proposals = strong_peaks(anchor_scores[None, :], obs.grid_hz, 4, 135)[0]
        anchors = tuple((float(obs.grid_hz[i]), float(anchor_scores[i])) for i in proposals
                        if i >= 0 and anchor_scores[i] >= max(.34, .68*float(anchor_scores.max())))

    clean = np.maximum(0, obs.spectrum - shaped) if background else obs.spectrum
    residual = np.linalg.norm(clean, axis=1)
    replaced = np.linalg.norm(obs.spectrum-clean, axis=1)
    independent = residual
    if background and anchors:
        spacing_hz = analysis_rate/fft_size
        peaks, _ = find_peaks(persistent, height=.075*float(persistent.max()), distance=7)
        if len(peaks):
            hz = np.arange(clean.shape[1])*spacing_hz
            centers = peaks*spacing_hz
            widths = config["persistent_bandwidth_hz"] + .012*centers
            occupied = (np.abs(hz[:,None]-centers) <= widths).any(axis=1)
            independent = np.linalg.norm(clean[:,~occupied], axis=1)
    normalized = clean / np.maximum(residual[:, None], 1e-8)
    salience = (normalized @ obs.templates.T)**2
    excess = salience * np.minimum(1., 2.8*residual[:, None])
    # Keep the original harmonic/periodicity evidence as a separate cue. It may
    # rank surviving candidates but cannot independently establish target presence.
    acf_hz,_,periodicity = acf_proposals(clean,observation_config,analysis_rate)
    pitch_distance = np.abs(1200*np.log2(obs.grid_hz[None,:]/acf_hz[:,None]))
    agreement = np.where(np.isfinite(pitch_distance),np.exp(-.5*(pitch_distance/55.)**2),0.)*periodicity[:,None]
    full = .70 * excess + .18 * obs.base + config["residual_acf_weight"] * agreement
    if background:
        overlap = np.zeros(len(obs.grid_hz), dtype=bool)
        for hz, _ in anchors:
            intervals = 1200*np.log2(obs.grid_hz[:,None]/(hz*np.array([1/3,1/2,1,2,3,4])))
            overlap |= (np.abs(intervals) < config["stationary_overlap_cents"]).any(axis=1)
        full -= .26 * replaced[:, None] * overlap[None, :]
    indices = strong_peaks(full, obs.grid_hz, 8, 45)
    row = np.arange(len(indices))[:, None]
    potential = full[row, indices]
    # Three-point interpolation on the log-frequency grid. Leave the coarse
    # frequency intact if this branch has no local concave residual peak.
    left = salience[row,np.maximum(0,indices-1)]
    peak = salience[row,indices]
    right = salience[row,np.minimum(len(obs.grid_hz)-1,indices+1)]
    curvature = left-2*peak+right
    surrounded = (indices > 0) & (indices < len(obs.grid_hz)-1) & (peak >= left) & (peak >= right)
    offset = np.divide(.5*(left-right),curvature,out=np.zeros_like(peak),where=surrounded & (curvature < -1e-5))
    grid_ratio = obs.grid_hz[1]/obs.grid_hz[0]
    refined = obs.grid_hz[indices] * grid_ratio**offset
    available = (energetic & (residual >= config["residual_fraction"]) &
                 (independent >= config["independent_fraction"]))[:, None]
    active = available & (indices >= 0)
    if background and anchors:
        active &= ~((replaced[:, None] >= config["stationary_fraction"]) & overlap[indices])
    return Lattice(obs, indices, potential, peak, refined, residual, independent, replaced, active, floor, anchors)


def select(lattice, margin, config=CONFIG, *, temporal=True):
    """Maximize paired emission and transition scores including an abstain state."""
    indices = lattice.indices
    k = indices.shape[1]
    good = lattice.active & (lattice.potential >= margin)
    scores = np.column_stack((np.where(good, lattice.potential-margin, -np.inf), np.zeros(len(indices))))
    if not temporal:
        best = scores.argmax(axis=1)
        return np.where(best == k, -1, best)
    cents = 1200*np.log2(lattice.obs.grid_hz[indices])
    switches = np.full((k+1, k+1), config["switch"])
    switches[k,k] = 0.
    pointers = np.zeros(scores.shape, dtype=np.int8)
    value = scores[0]
    choices = np.arange(k+1)
    for t in range(1,len(scores)):
        switches[:k,:k] = config["transition"] * np.minimum(1., np.abs(cents[t-1,:,None]-cents[t,None,:])/500.)
        paths = value[:, None] - switches
        pointers[t] = paths.argmax(axis=0)
        value = scores[t] + paths[pointers[t], choices]
    best = np.empty(len(scores), dtype=int)
    best[-1] = value.argmax()
    for t in range(len(scores)-1,0,-1):
        best[t-1] = pointers[t,best[t]]
    return np.where(best == k, -1, best)


def pitch_for(lattice, local_path, *, refine=True):
    values = lattice.refined_hz if refine else lattice.obs.grid_hz[lattice.indices]
    return np.where(local_path < 0, np.nan, values[np.arange(len(local_path)),local_path])


def tonic_hypotheses(lattice):
    """Return octave and fourth/fifth alternatives conditional on persistent pitches."""
    hypotheses = []
    for hz, support in lattice.anchors:
        for factor, penalty, relationship in ((1., 1., "same pitch"), (.5, .86, "lower octave"),
                                               (2/3, .79, "anchor a fifth above"), (.75, .75, "anchor a fourth above")):
            proposal = hz * factor
            if not 70 <= proposal <= 350:
                continue
            if any(abs(1200*np.log2(proposal/old[0])) < 35 for old in hypotheses):
                continue
            hypotheses.append((proposal, support * penalty, relationship))
    return sorted(hypotheses,key=lambda item:-item[1])[:6]


def render(source, samples, preparation):
    cfg = settings()
    provider = {"id":"siddhi-persistent-spectrum-v1", "version":"research-preview-1",
                "configuration_sha256":sha(cfg+json.dumps(CONFIG,sort_keys=True).encode()),
                "configuration":CONFIG,
                "provenance":"Adaptive digital level and independently fitted persistent spectral background. Uncalibrated scores."}
    if len(samples) < source["sample_rate"] * .1:
        return base(source,provider,[],preparation=preparation)
    obs = observe(samples,source["sample_rate"],json.loads(cfg))
    lattice = build_lattice(obs)
    selected = select(lattice,CONFIG["margin"])
    unary = select(lattice,CONFIG["margin"],temporal=False)
    rows, main, alternate = [], [], []
    provider["analysis_floor_dbfs"] = lattice.level_floor
    provider["tonic_alternatives"] = [{"hz":h,"score":s,"condition":r} for h,s,r in tonic_hypotheses(lattice)]
    for i, seconds in enumerate(obs.centers_s):
        native = source["span"][0]+round(float(seconds)*source["sample_rate"])
        if native >= source["span"][1]:
            continue
        bank = [candidate(str(j),float(obs.grid_hz[j]),r+1,score=float(lattice.potential[i,r]),
                          refined_hz=float(lattice.refined_hz[i,r]),
                          refinement_accepted=bool(lattice.refined_hz[i,r]!=obs.grid_hz[j]),
                          harmonic={"residual_salience":float(lattice.salience[i,r])})
                for r,j in enumerate(lattice.indices[i]) if j>=0]
        chosen = str(lattice.indices[i,selected[i]]) if selected[i]>=0 else None
        frame_choice = str(lattice.indices[i,unary[i]]) if unary[i]>=0 else None
        reason = ("independent-template-path" if chosen is not None else
                  "below-level-floor" if obs.energy_db[i] < lattice.level_floor else
                  "little-independent-spectrum" if lattice.residual[i] < CONFIG["residual_fraction"] else
                  "persistent-partial-overlap" if lattice.independent[i] < CONFIG["independent_fraction"] else
                  "weak-or-source-ambiguous")
        rows.append({"sample":native,"support":None,"selected":chosen,"candidates":bank,
                     "status":"observed" if chosen is not None else "ambiguous" if bank else "no-candidate",
                     "voicing":{"energy_db":float(obs.energy_db[i]),"periodicity":float(obs.periodicity[i]),
                                "residual_fraction":float(lattice.residual[i]),
                                "independent_fraction":float(lattice.independent[i])},"articulation":None,
                     "ledger":[["source",reason,chosen]]})
        main.append({"sample":native,"candidate":chosen})
        alternate.append({"sample":native,"candidate":frame_choice})
    anchors = [{"id":f"stationary-{i+1}","hz":h,"score":s,
                "provenance":"Persistent harmonic energy. Instrument role and tonic are unresolved."}
               for i,(h,s) in enumerate(lattice.anchors)]
    return base(source,provider,rows,drones=anchors,preparation=preparation,
                trajectories=[{"id":"persistent-spectrum","points":main},{"id":"framewise-alternative","points":alternate}])
