# Reproduce the 1.6.2 angular response

This directory contains all 22 physical visit fixtures used to define the calibration cohort, including visits with unresolved angle or range. Each fixture preserves the measured features for four disjoint groups of four oscilloscope windows, surveyed forward and lateral offsets in feet, signed side, and the 1.6.1 output. CH1 sampled the right receiver and CH2 the left. Rightward angles are positive from the receiver midpoint.

Run the following in the `field-cart` source directory on Windows. The fit uses the Python and NumPy environment in the source build instructions. The input verifier needs only Python 3.11 or newer.

```powershell
py -3 calibration/angle-response/verify_inputs.py
py -3 calibration/angle-response/fit_response.py
```

The first command checks the 22 file hashes and canonical receipt IDs against the fixed visit index. The second rebuilds the pre-correction 13- and 15-anchor profiles, compares every archived output and mark-excluded fit, and verifies the 1.6.2 profile in the application source. To use a separate source tree, append `--app-source "path/to/field-cart"` to the second command.

To check the original signals, assemble the published cart dataset and later supplements under one layout directory, then pass that directory to the verifier. It checks each channel’s ADC bytes, the scope capture metadata and the programmed waveform metadata. Four native windows contribute to each of the 88 group digests. No hardware is opened.

```powershell
py -3 calibration/angle-response/verify_inputs.py --layout "$env:USERPROFILE/Documents/radar-field-data/cart-j14-right-left"
```

| Artifact | Meaning | Canonical SHA-256 |
| --- | --- | --- |
| `visit-index.json` | 22 physical visits, 352 two-channel waveforms | `e0c30acd93fccb05ef7f2254e1a52970491d2f1e29b7cf14910c2261f618c88a` |
| `response-fit.json` | All numerical response fits and mark-excluded errors | `110de6f4f11c8ba22eaec0c744d460589ca9feb773dc1e190e5c983ba076ce76` |
| `calibration.json` | Frozen side- and range-dependent response | `7b6ecd2687444ac4523d1e811432e38dccb87b56daa18f1c994d1fd8ff05545d` |
| Combined profile in the application | Routing, measured geometry, far model and magnitude response | `32fef293df59e8c883f0c23b380c5aa7e7fb9e50e8576eec59d5877a02838ada` |

The fitter takes one value per visit. Nine visits supplied points and two supplied diagnostic medians at half weight. It compared three responses with the uncorrected geometry. All repeats at the held-out nominal coordinates were removed from each response fit. The geometry itself was fitted earlier and can share training recordings with this cohort. Read the field report for angular coverage, numerical errors and the 10 ft right repeat. [Angle response and field validation](../../reports/Angle%20response%20and%20field%20validation.md)
