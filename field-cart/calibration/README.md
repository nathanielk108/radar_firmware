# Field Cart calibration

Version 1.7.1 adds a local phase and array fit for the 6–16 ft operating region. It uses paired target peaks above two measured empty references and preserves established middle-range positions. The portable fixtures distinguish training holds, separately placed repeats, and same-placement controls. [Reproduce the short-range calibration](short-bearing/README.md)

Field Cart estimates an experimental bearing for a single stationary reflector from two signed receiver channels. Its measured range and surveyed bearing mesh contains 15 physical marks and 18 triangles. When all four measured ranges fall inside the far calibration interval, the app uses the original far rule. Other visits use the mesh. Both paths retain the four-group acceptance tests.

## Version 1.6.2 angular response

Version 1.6.2 calibrates the magnitude on each side as a function of measured range. At middle ranges above the support of the new short outer anchors, it uses the 13-anchor geometry. The far calibration still uses its separately surveyed range. To reproduce 1.6.2, run `py calibration/angle-response/fit_response.py --app-source PATH_TO_1.6.2` in the field-cart source directory. Its 22 fixtures yielded nine points, two diagnostics and eleven unresolved observations. [Reproduction steps and hashes](angle-response/README.md) · [Angular field results](../reports/Angle%20response%20and%20field%20validation.md)

## Version 1.6.3 six-placement refit

Run `py calibration/angle-response/verify_six.py` to rebuild the released coefficients, replay all 26 visits, check each excluded-mark comparison and validate the combined profile. The six cone placements occur once each. Ten visits supplied points, two supplied diagnostic angles and fourteen withheld both. Across eight nominal marks with an accepted point, the refit gave 2.50° mean absolute error in mark-excluded testing. The previous fitting procedure gave 2.45°. [Six-placement inputs, results and hashes](angle-response/six-placement/README.md)

## Reproduce the release

Version 1.7.0 also stores a separate `cone-models.json` snapshot before a new live recording starts. It binds the phase calibration, matched empty references, local power-ratio anchors, amplitude model and center-selection policy. The retained 26-visit array supplies angles on the phase-selected side. The combined cone snapshot for this version has ID `b20523e32006baecaedbd49feda31889016ac04c3a2ba4107f75490e2de1c217`. To replay a closed recording from the package, run `bin\FieldCart.exe --predict-recording SESSION NEW_RESULT.json` and inspect `live_cone_decision`, `bearing_models` and `cone_model_selection`. [Field performance and supported domain](../reports/Live%20phase%20and%20array%20bearing.md)

Run these commands from the `field-cart` source directory. The full check requires NumPy and the extracted cart layout. Combine the base field dataset and its six-placement extension under the same `cart-j14-right-left` directory. The two new measured training receipts are included here.

```powershell
py -3 calibration/verify_combined_profile.py "$env:USERPROFILE/Documents/radar-field-data/cart-j14-right-left"
```

This rebuilds the parent mesh, replays the mirror update, checks the far rule, validates 416 signed native window pairs and verifies the complete 1.6.3 response. Supply the base data and all supplements containing the 26 visits. For a separate installation, append `--app-source "path/to/RadarMapper"`. Select a historical release with `--release 1.6.2 --app-source "path/to/1.6.2/source"` or the corresponding older version.

| Frozen component | Canonical SHA-256 |
|---|---|
| 1.6.0 parent mesh | `548a373b539aed6228d56a5b7a695a7366397d431f148a964dd94e2b5c7422e0` |
| 1.6.1 measured mesh | `23e14974de031224570a5908fb67f7154b235588759cab01f963a811e190b59a` |
| Far calibration | `1b61ecf64957c2b5ed85a5a611e36f5bb149652652434389826a022fd666b805` |
| Complete 1.6.2 profile | `32fef293df59e8c883f0c23b380c5aa7e7fb9e50e8576eec59d5877a02838ada` |
| Complete 1.6.3 profile | `b45a402b75a936dcf6955e7e102ab307e9a61c90022382490ffaefed6b7790cc` |
| Complete 1.6.1 profile | `527a771520d4e2777b8bdd352244767787c3c5216555457ae2e2f322ad617761` |

For a standalone check from the archived JSON, run the following command. It needs only Python's standard library. Add `--routed "path/to/combined-bearing.json"` to also compare a saved routing profile. Receipt IDs hash the sorted, compact JSON object with its own `id` field removed.

```powershell
py -3 calibration/mirror/verify_mirror_profile.py
```

If the extracted layout also contains the two mirror training sessions, verify their raw channel bytes, independent scope preambles, waveform readbacks, four calibrated paired ranges and receiver features against the receipts. This check reads the recordings offline. It accepts the same `--app-source` override.

```powershell
py -3 calibration/mirror/verify_recordings.py "$env:USERPROFILE/Documents/radar-field-data/cart-j14-right-left"
```

## What changed at the short arc

The reflector stood 10 ft forward and 4 ft sideways at each outer mark, giving surveyed bearings of 21.80° left and right from the receiver midpoint. The builder uses each group’s measured radar radius and matched-empty receiver features. Each accepted group contains four independent triangle windows. Each receiver must exceed both empty references by 6 dB. The selected radius must agree with the surveyed calibration mark to within half a measured resolution cell. Three groups are sufficient to register a training anchor.

| New mark | Accepted training groups | Mean measured radius | Source session |
|---|---:|---:|---|
| Left | 3 of 4 | 11 ft 7 in | `20261209T215842.585823Z-live-wall-range-98a4c` |
| Right | 4 of 4 | 11 ft 5 in | `20261209T215340.288794Z-live-wall-range-b64ae` |

The third left group selected a weak return at 1 ft 5 in. The original numbers for all four groups remain in the receipt. The four additional triangles connect each new node to its neighbors on the same side. The previous triangles, distance metric, far rule and operating thresholds retain their original values. A point influenced by a new outer node can be shown at most as tentative.

The two live receipts, training policy, parent mesh and resulting mesh are the inputs and expected output for the pure-JSON check. The separate control records, independent right revisit and assessment document the field evaluation. The `phase-side-rule.json` experiment classifies eligible electrical phase observations as left or right. The deployed position estimator uses covariance. Its release profile contains the measured nodes and the routing rule.

## Independent checks

The original right visit yielded a tentative 21.80° right. A separate four-window group at the same mark measured 19.96° right. The separate left group was 4.21 noise units from the response curve, beyond its three-unit admission threshold. An independent re-placement on the right produced three strong ranges of 12 ft 1 in and one weak return at 1 ft 5 in. The estimator withheld a bearing. That visit establishes a repeatability limit for the new points.

The previous near-center control projected at 0.00° in both releases and contains one four-window group. The three previous far visits reproduced the original outputs. One previously accepted 15-ft left repeat changed from 19.18° left to an abstention after the additional outer triangles introduced a competing bearing. The per-group decisions and complete comparisons are recorded in [the frozen field assessment](mirror/assessment.json).
