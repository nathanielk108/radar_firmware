# Field Cart 1.7.1 short-range bearing calibration

This calibration supplies a second chance to estimate bearing at 6–16 ft of measured slant range. The live cone first tries its existing middle-range method. On a valid range with unresolved bearing, the new fit compares receiver phase with measured boresight references at similar ranges. If at least three of the four groups support the same side and none strongly opposes it, the app tries the released array response on that side. Its second magnitude estimate fits the background-corrected receiver power ratio and coherence against a range-weighted response for that side. A near-center position requires corroborating phase and receiver features in at least three groups. An unresolved direction remains a range-only result.

## Rebuild and verify

From `field-cart` with the application dependencies installed, run

```powershell
py -B calibration/short-bearing/verify_fit.py
```

The portable verifier checks the four JSON fixture digests, rebuilds the bundled angular profile, and scores all 27 eligible two-receiver visits with both the frozen fit and a fit excluding all examples at the tested coordinates. It verifies that native NumPy receiver pairs and serialized features produce identical estimates and asks the released array for magnitude on the phase-selected side. Each final decision gives the saved 1.7.0 output priority. The earlier output is recorded in `evaluation.json`. The archived physical replay separately verifies the application starting from the waveforms. [Full 1.7.1 replay and field results](../../reports/6%E2%80%9316%20ft%20bearing%20fit.md)

The bundled short model ID is `d0ec64a8fa73e4ab96e598bdc3517bb54d12612ad6be868b29405f90c53f87d6`. The deployed profile uses only `training-observations.json`. No refit incorporated the reserved visits after scoring.

## Evidence by evaluation group

| Evaluation group | Scored visits | Numerical positions | Correct side or center | Mean angular error on numerical outputs | Within 1 ft and 7° on the correct side or at center |
|---|---:|---:|---:|---:|---:|
| 1.7.0 replay, all eligible | 27 | 11 | 11 | 2.36° | 11 |
| 1.7.1 replay, all eligible | 27 | 17 | 17 | 2.78° | 16 |
| 1.7.0 replay, independently placed visits excluded from the new fit | 12 | 5 | 5 | 3.11° | 5 |
| 1.7.1 replay, same 12 visits | 12 | 6 | 6 | 4.07° | 5 |
| All recordings at the tested coordinates excluded from the new fit | 27 | 15 | 15 | 2.99° | 14 |

Mean error covers only numerical positions. A blue center assumption earns no angular credit. Range error uses straight-line tape distance from the receiver midpoint. Ground truth and predicted angles use positive right. These are retrospective checks. Earlier array models and design choices had access to some visits, so coordinate exclusion measures sensitivity of the **new** fit. A field test on fresh placements provides an end-to-end independent check.

The 6 ft center and right training visits gave center and 16.0° right. The left live recording had no accepted range. With all recordings at each tested coordinate removed from training, none of the three 6 ft visits gave a numeric bearing. At 10 ft forward the app emitted bearings on three of seven visits, all on the right. The independent right-hand repeat gave 12.9° against a taped 21.8°. The 12 ft forward, 4 ft right placement supplied a calibration example and replayed at 21.8° against 18.4° on tape.

## What is in the fit

* Sixteen fitting observations come from fourteen 16-window physical recordings and two four-window recordings. The two shorter observations are the 10 ft center reference and a separate acquisition during the 6 ft left placement. Each individual measurement group records whether both receivers cleared the saved background by 6 dB, the selected beat frequency and usable timing-aligned waveforms.
* Four-window control-only coordinates have half the weight of a full-visit coordinate. Repeat visits to the same taped coordinates share one angular anchor. The fitting routine estimates within-coordinate receiver-feature spread and the observed electrical spread of repeated boresight measurements. These temper side decisions when true center varied between visits.
* Thirteen additional live recordings were excluded from the new fit. One, `ext-02`, was taken during the same reflector placement as the four-window fitting control. It remains in overall coverage and coordinate-exclusion scores. The independent-placement count comprises the other twelve.
* `training-observations.json` and `held-out-observations.json` identify each source session, survey geometry, receipt digests and measured receiver groups. `short-profile.json` is the generated parameter set. `evaluation.json` preserves the two candidate magnitude orderings and their per-visit scores. The shipped version first uses the released array when it can estimate an angle on the measured side.
