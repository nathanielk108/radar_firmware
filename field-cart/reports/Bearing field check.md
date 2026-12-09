# Single-reflector angle measurements

The cart stayed parked. Forward and sideways offsets start at the midpoint between the receivers. Left and right are viewed from behind the cart. Survey angles come from the marked offsets.

| Mark | Forward | Sideways | Survey angle | Four independent radar ranges |
|---|---:|---|---:|---|
| center | 15 ft | 0 in | +0.0° | 14 ft 10 in, 14 ft 10 in, 14 ft 10 in, 14 ft 10 in |
| left | 14 ft | 5 ft left | -19.7° | 14 ft 10 in, 14 ft 7 in, 14 ft 10 in, 14 ft 10 in |
| right | 14 ft | 5 ft right | +19.7° | 14 ft 4 in, 14 ft 7 in, 14 ft 7 in, 14 ft 7 in |
| center-repeat | 15 ft | 0 in | +0.0° | 14 ft 4 in, 14 ft 7 in, 14 ft 7 in, 14 ft 7 in |

Each range uses four consecutive dual-receiver triangle records and the saved empty spectra. The four entries use disjoint records. Both receivers also recorded 16 control windows at each mark, four each of two sawtooth speeds, triangle and fixed carrier.

## Bearing calibration

Single-reflector receiver-gain fit · **unqualified**. The measured left, center and right gain envelopes overlap or are not monotone

- **center** · 1 of 4 nonoverlapping four-window groups supplied a range-qualified receiver contrast.
- **left** · 2 of 4 nonoverlapping four-window groups supplied a range-qualified receiver contrast.
- **right** · 2 of 4 nonoverlapping four-window groups supplied a range-qualified receiver contrast.
- **center-repeat** · 3 of 4 nonoverlapping four-window groups supplied a range-qualified receiver contrast.

## Averaging both center visits

The average radial distance across the two visits was **14 ft 9 in** at the 15 ft center mark. Each visit supplied four disjoint range estimates and received equal weight.

The two receivers’ background-corrected electrical phase was **+49.2°** at the left mark, **+10.8°** at the averaged center, and **-12.7°** at the right mark. Each triangle half was aligned to the saved empty signature. Opposite half-sweep signs were aligned before combining them. Electrical phase measures the difference between the receiver waveforms.

A straight-line interpolation on either side of this averaged zero placed the first live center visit beyond the right-hand response and the repeated center visit at 15.2° left. The extra triangle control windows, held out of this interpolation but acquired at the same placements, put the first center at 0.8° right and its repeat at 16.8° left.

A second fit combined the receive-channel power ratio with their waveform correlation. Using the mean response from each complete visit, the two center recordings projected to 0.0° and 1.2° left. The following estimates also require agreement between the independent four-window groups within each visit. All four placements contributed to fitting this table.

| Survey placement | Bearing after the group agreement check |
|---|---|
| 19.7° left | 15.6° left |
| Straight ahead · first | 1.7° right |
| Straight ahead · repeat | Unresolved |
| 19.7° right | 19.4° right |

When the center visits took turns serving as the sole center training visit, neither predicted the other with a qualified bearing. The live release keeps reporting radial distance for this layout. A separate frozen 16-window fit trained on the original three placements also withheld a bearing on the fresh center repeat. Field testing ended after the center repeat. Both interior marks (15 ft forward, 3 ft sideways) remain available for a future independent test. The cart stayed parked for all four placements.

The numerical trials are saved in [Averaged center analysis](Averaged%20center%20analysis.json) and [Angular field evidence](Angular%20field%20evidence.zip).

## Physical recordings

The raw recordings are under the selected cart layout in the laptop’s radar-field-data folder.

- **center** · `20261209T203352.800371Z-live-wall-range-80949` and `20261209T203405.301461Z-bearing-waveform-check-7321e`
- **left** · `20261209T203558.716168Z-live-wall-range-3b883` and `20261209T203611.257867Z-bearing-waveform-check-1bff1`
- **right** · `20261209T203746.797020Z-live-wall-range-d0fc2` and `20261209T203759.310309Z-bearing-waveform-check-7bd71`
- **center-repeat** · `20261209T203947.045420Z-live-wall-range-1a272` and `20261209T203959.520419Z-bearing-waveform-check-b8037`
