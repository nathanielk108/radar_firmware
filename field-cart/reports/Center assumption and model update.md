# Field Cart 1.6.3

The cart-relative cone can now plot a reflector as soon as both receivers give a usable range. A filled light-blue marker on the centerline places it at the measured distance. The panel labels the forward distance, zero lateral offset and 0° bearing as **assumed**. The arc shows other directions consistent with the same range. As a signed position becomes available, the app draws it at the calculated forward and lateral coordinates. A hollow amber diamond denotes a diagnostic group median.

The blue marker uses the current range only. Pause, loss of a receiver, stale data or a missing range clears it. A finished replay can show the marker for its last recorded frame. Assumed coordinates exist only in the cone display. The field map, prediction files, calibration fit and bearing success counts use the underlying observations.

## What the four latest placements showed

| Tape placement from the receiver midpoint | Range on the recording | Bearing before the update |
| --- | --- | --- |
| 14 ft forward, 3 ft left | 14 ft 3 in | Unresolved |
| 14 ft forward, 3 ft right | 14 ft 7 in | 18.55° right |
| 18 ft forward, 4 ft left | 18 ft 6 in | Unresolved |
| 18 ft forward, 4 ft right | 18 ft 1 in | Unresolved |

All four radial readings agreed with the tape geometry within 5 in. All three unresolved bearings came from known off-center placements. The blue marker on the 18 ft forward, 4 ft left replay therefore sits at 18 ft 6 in straight ahead even though the reflector stood to the left.

![A filled blue marker displays the measured 18 ft 6 in range at the assumed center of the cone.](Assumed%20center%20cone.png)

## What changed in the model

The fit uses 26 distinct visits. This includes all six visits from the latest series. Two already belonged to the previous 22-visit fit, and the update added the other four. All remain available for auditing range, angular coverage and abstentions. Only visits that produced a numerical bearing constrain its magnitude.

Refitting changed two right-side angular corrections at intermediate distances. On the 14 ft forward, 3 ft right training visit, the estimate moved from 18.55° to 18.36° right against a nominal tape bearing of 12.09°. Holding that entire tape mark out gives 18.55° right. Across the eight marks that yielded a position, mean absolute error when holding each mark out of the magnitude fit changed from 2.45° to 2.50°. This checks the magnitude correction only, since the underlying receiver calibration also used earlier field data. Across the 26 visits the counts stayed at ten position estimates, two diagnostic angles and fourteen without a numerical bearing.

For the next physical tests, see the [placement sequence and decision criteria](Field%20measurements%20for%20bearing.md).
