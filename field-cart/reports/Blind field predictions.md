# Blind field predictions

The operator chose a placement and withheld its coordinates. Predictions and ground truth are separate, timestamped records. The reference point is the receiver midpoint; positive lateral distance points right.

## blind-01

**First locked prediction** · Range 10 ft 4 in. The 15 ft model withheld a bearing.

**Exploratory prediction before the angular reveal** · 10 ft 4 in forward, 5 in left, 2.4° left. The operator had said that the radial prediction was close. The short-range calculation then used the paired peak at the observed delay, the raised 10 ft center recording for electrical zero, and the angular slopes measured near 15 ft. The separate covariance transfer also pointed left and lay outside its measured response envelope.

**Revealed placement** · 10 ft forward and 2 ft left, giving a radial tape distance of 10 ft 2 in and a bearing of 11.3° left.
The radial estimate was 2 in long.
The exploratory bearing missed by 8.9°. Its lateral estimate differed from the tape by 1 ft 7 in and its plan position by 1 ft 7 in.

The original estimate and its error are retained. After the reveal, the operator authorized the scene for use as labeled short-range training.

Prediction SHA-256 · `a231161db526a9c781705ad94730e265a50b47328785225a69d3ea16e0683d62`.

## blind-02

The frozen short-range model returned a radial distance of **13 ft**. The measured range lay between the previously surveyed angular ranges. The model withheld its standard bearing.

Before the survey was disclosed, two exploratory calculations interpolated the 10 ft and 15 ft training responses at this return’s measured range.

| Method | Forward | Sideways | Bearing | Angular error against survey |
|---|---:|---|---|---:|
| Strength and correlation | 12 ft 9 in | 2 ft 7 in right | 11.3° right | 7.1° |
| Receiver phase | 12 ft 7 in | 3 ft 5 in right | 15.2° right | 3.2° |

The operator then reported approximately **12 ft forward and 4 ft right**. That corresponds to 12 ft 8 in radially and 18.4° right. The radar range was 5 in long.

The primary estimate reached the angular edge of the common training interval. A near-center receiver response also fit. The secondary phase estimate extended beyond the common angular interval. Both correctly predicted the side. After the reveal, the operator authorized the placement for training; future checks need a fresh placement.

Primary exploratory SHA-256 · `b0db7abcea0ab7a021fdf08609a828e163e0e161a452bef087afda9335fa698b`. Secondary exploratory SHA-256 · `dd943af2184c35ea5854b6bd943e61636462b2d8e909a624994e465987d4cd3a`.
