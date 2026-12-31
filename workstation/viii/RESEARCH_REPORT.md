# SwaraLipi Siddhi

## Abstract

We tested whether an audio-only decoder could recover more pitch frames in drone-accompanied mixtures without a large increase in false target selections. Siddhi estimates a persistent spectral background and ranks residual pitch candidates on the original recording clock. In a frozen, paired set of 44 synthetic mixtures it recovered 6,414 of 9,102 target-present frames within 50 cents, compared with 2,771 for the v0.7.1 optional automatic decoder. False selections were 5 and 4 of 2,910 target-absent frames, respectively. The four authentic excerpts had no independent F0 references. They showed limited coverage and no ranked Sa output. The research preview retains musician-assisted transcription.

## Problem and related work

A tanpura and a singer can share partials. A stationary pitch peak can be a drone, a sustained melody note, or both. Octave and source errors propagate to relative pitch and Swara notation. Melodia tracks harmonic salience and contour evidence. pYIN assigns probabilities to candidate periodicities and tracks them over time. RP-style separation methods model recurring background. Indian art music studies use multiple pitches for tonic estimation and temporal melodic structure for Raga recognition. Our comparison concerns selective source-linked transcription on short local Windows views. [Melodia](https://doi.org/10.1109/TASL.2012.2188515), [pYIN](https://www.eecs.qmul.ac.uk/~simond/pub/2014/MauchDixon-PYIN-ICASSP2014.pdf), [REPET](https://doi.org/10.1109/TASL.2012.2213249), [Indian art music tonic](https://www.justinsalamon.com/uploads/4/3/9/4/4394963/gulati_tonicid_jnmr_14.pdf), [Raga contours](https://sertansenturk.com/uploads/publications/gulati2016ragaRecognition_ismir.pdf)

## Method

The inherited short-time analyzer builds candidate frequencies on an approximately 20-cent grid. Let `S[t,f]` be a normalized magnitude spectrum. Keep frame energies above `max(-103 dBFS, q90(E) - 34 dB)`. For each bin, fit a persistent direction `B[f] = max(q22(S[:,f]) - median_f(q22), 0)` on those frames. Fit `a[t]` as the 45th percentile of `S[t,f] / B[f]` in up to 40 high-support bins. The residual is `R[t,f] = max(S[t,f] - a[t] B[f], 0)`. Measure how much of the residual also lies outside the persistent peak bands. This avoids interpreting every small mismatch in a drone harmonic as evidence for a new source.

The unary score is 0.70 times residual harmonic evidence, 0.18 times the original pitch evidence, and 0.16 times a residual autocorrelation vote. Penalize candidates that overlap supported stationary harmonics. Include an abstain state. Select the highest total of eligible unary scores minus a capped pitch-jump penalty and a voiced-state switching penalty. Ineligible states have score negative infinity. Dynamic programming is exact for the resulting candidate graph, with `O(T K²)` transitions for `T` frames and `K` candidates per frame. A three-point interpolation refines local, concave residual peaks while retaining the original frequency. The scores have no probability calibration.

Persistent harmonic peaks offer conditional Sa and related pitch alternatives. A musician can confirm one or enter a drifting reference. The engine stores `1200 log₂(F0 / Sa)` alongside Hz. The notation layer separates measurement, hypothesis and correction, and replays revisions against the original sample clock. The contribution is this particular evidence model and reversible transcription integration. Spectral subtraction, autocorrelation, harmonic templates and dynamic programming are established techniques.

## Evaluation

The 44 development and 44 confirmation clips came from separate predeclared seeds of the same generator, with varied gain, timbre, tuning and native sample rates. Freeze commit `cfa48f8` preceded confirmation. No truth, clean stem or supplied drone enters either automatic route. The known-tonic comparison is explicitly assisted. The cached RVC RMVPE and librosa pYIN runs matched all 44 confirmation audio hashes. The evaluated mixtures are not a representative sample of performers or recordings. [Protocol](PROTOCOL.md), [implementation attribution](UPSTREAM.md)

| Method | ≤50 cents of 9,102 target frames | False selections of 2,910 absent frames | Octave errors |
|---|---:|---:|---:|
| v0.7.1 automatic | 2,771 (30.4%) | 4 | 0 |
| Siddhi, frozen 0.44 margin | 6,414 (70.5%) | 5 | 10 |
| Autocorrelation | 3,686 (40.5%) | 1,817 | 35 |
| pYIN | 3,141 (34.5%) | 1,800 | 71 |
| Cached RVC RMVPE | 7,502 (82.4%) | 1,082 | 14 |
| Legacy pair with supplied nominal tonic | 2,995 (32.9%) | 6 | 0 |

Siddhi selected 6,426 target-present frames. The accuracy among those selections was 99.8%, and overall target coverage was 70.6%. Within 1, 5, 10 and 25 cents it matched 969, 3,497, 5,189 and 6,270 frames, respectively. Ten selected errors exceeded 100 cents. The gain over v0.7.1 was 40.0 percentage points. A paired, scenario-stratified clip bootstrap gave a 95% interval of 29.1 to 50.7 points within this generator. The candidate oracle reached 9,070/9,102 and measures availability only. The earlier supplied-drone 26-track result (4,539/4,899) used a different, exposed set.

| Confirmation ablation | 50-cent matches | False selections | Octave errors |
|---|---:|---:|---:|
| Frozen Siddhi | 6,414 | 5 | 10 |
| Fixed absolute level gate | 3,524 | 5 | 2 |
| No persistent-background accounting | 3,401 | 1,817 | 0 |
| No temporal continuity | 6,747 | 5 | 67 |
| No grid refinement | 6,414 | 5 | 10 |

The framewise route gained accuracy through greater coverage while adding 57 octave errors. Refinement helped at 5 cents (3,497 vs 2,821) and left the 50-cent count unchanged. Known unison had zero selections on its 724 present frames. The below-drone case reached 36.5%, whereas ornaments and rapid passages reached 90.0% and 80.9%. Tonic top-1 was within 50 cents in all 36 cases with a deliberately defined backing tonic. The generator ties the persistent source to tonic by construction. This tests that mechanism under controlled conditions.

The post-freeze margin sweep illustrates the tradeoff without changing the shipping configuration. Margins 0.12, 0.25 and 0.44 gave 88.0%, 87.1% and 70.5% overall accuracy with 2.92%, 1.62% and 0.17% false selection rates. Development favored 0.44 for its lower false selection rate. The frozen configuration took 35.65 seconds for all 44 clips in its benchmark timer (120.12 seconds of audio). Peak process working set for the full paired and ablation run was 191,090,688 bytes. External comparisons shared a separate process with a 992,514,048-byte peak. These measurements are local and exclude extrapolation to whole tracks.

## Authentic evidence and scientific limits

In four exposed six-second ROD excerpts, the old automatic route selected 0, 14, 0 and 0 of 600 frames. Siddhi selected 1, 44, 15 and 78 respectively. The absolute-gate ablation selected 0, 18, 0 and 0. None of the four windows yielded a ranked Siddhi Sa proposal. The ROD annotations identify expressive events. They provide no independent frame-level F0, singer identity, or tonic labels for these tests. The counts describe execution and coverage only. Target/drone unison is underdetermined where the observable mixture admits multiple source explanations. Meaningful release accuracy requires artist-disjoint, independently annotated recordings and musician review. [ROD v4](https://doi.org/10.5281/zenodo.17851882)

## Reproduce and use

From a clean checkout with the scientific dependencies installed, run `python -B workstation/viii/benchmark.py confirmation --output <new-file>`. The benchmark writes new JSON containing seeds, code hashes, input hashes, per-scenario counts and ablations. For the private comparison, use the checked cached RMVPE adapter path and `--external-only --rmvpe <adapter> --pyin` in a compatible environment. The authorized ROD data is supplied locally via `--audio-directory` with the `authentic` partition. Apply manual Sa in the workstation, inspect editable register-aware events, and use JSON for full continuous evidence. The CSV is an event projection. Pulse suggestions are onset intervals and do not assign Taal or Sam. Gesture labels and Raga clues require musician review. [Demonstration](DEMONSTRATION.md)

## Credit and disclosure

Neil Meher initiated and directed SwaraLipi. The research and software were developed with substantial AI assistance, including implementation, testing and drafting. The tables report executed experiments and independently compared media hashes. The present report is a project research report and has no peer-reviewed publication status.
