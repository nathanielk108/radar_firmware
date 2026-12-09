# Field Cart 1.6.1 · Live cone and field results

Press **Run** to open a 20 ft, cart-relative cone. The receiver midpoint is the origin, with straight ahead at the top and cart right on the right. Both axes use the same scale. The display measures radial distance and bearing, then calculates forward distance as range × cos(bearing) and lateral distance as range × sin(bearing). Whole inches on the screen express rounding precision. Field accuracy is assessed separately.

![Recorded right-hand return on the cone](Live%20cone.png)

An amber dot shows the estimated position. The projection lines label its forward and lateral offsets. A hollow diamond shows the median of at least three usable group angles when agreement falls short of the position rule. A full-width range arc places the reflection at a distance with its direction unresolved. Pause, Stop and a radar-data timeout retire the live point. **Receiver history** shows the two signed traces and their weaker background-relative return by range and time. The ±30° cone is the viewport extent. Calibrated bearing coverage varies by distance.

## Two visits to the right mark

Both visits placed the reflector approximately 10 ft forward and 4 ft right. That geometry gives 10 ft 9 in radial range and 21.8° right.

| Recording | Role for the updated angle model | Range | Angle | Forward | Lateral |
|---|---|---:|---:|---:|---:|
| First right visit | Training after the tape reveal | 11 ft 5 in | 21.8° right | 10 ft 7 in | 4 ft 3 in right |
| Fresh visit to the same right mark | Held out of the angle fit | 12 ft 1 in | Unresolved | — | — |
| Opposite mark, 10 ft forward and 4 ft left | Labeled training | 11 ft 7 in | Unresolved | — | — |

The original blind call put the first return on the wrong side. Adding the revealed right measurement and its measured left counterpart expanded the model to 15 calibration points. Reproducing the first right recording is an in-sample check. The second visit tested repeatability of the frozen angle model. Three strong groups found the same peak at 12 ft 1 in, about 1 ft 4 in beyond the tape range. The four groups did not establish a bearing.

The updated range rule was evaluated retrospectively on these recordings. A provisional range can appear after four consecutive usable windows. Each full decision examines four disjoint groups of four windows. Three or more groups must show a paired peak at least 6 dB above the empty background on **both** receivers, with all strong groups within one measured range cell. The 1 ft 5 in peak on the second right visit fell below that threshold. The stored receipt retains every group, including those rejected. Bearing has separate agreement and calibration checks.

The earlier 18 ft center, left and right decisions reproduced under the updated angular fit. An earlier independent 15 ft left recording that gave 19.2° left under version 1.6.0 no longer produces a position. The additional measured responses make more than one angle plausible. The calibration directory includes historical comparisons and frozen inputs.

## Where to measure next

For a single parked reflector, a practical next batch is **six labeled placements**. Revisit 10 ft forward and 4 ft to either side, then measure 14 ft forward and 3 ft to either side, and 18 ft forward and 4 ft to either side. Lift and replace the reflector for each visit. The first pair tests repeatability at the troublesome mark. The remaining pairs test interpolation and both angle signs at other ranges.

Freeze the resulting fit, then take **ten fresh blind placements** spread over the operating range. Record the predicted range, angle and offsets before revealing the tape. Report angle coverage out of ten as well as errors on the calls made. Count unresolved visits when assessing how often the display gives a useful point. About 1 ft radial error and 5° angular error are working targets for that test. The current data do not establish those accuracies. Tracking a stationary object during a moving-cart scan and separating two reflectors require their own tests.
