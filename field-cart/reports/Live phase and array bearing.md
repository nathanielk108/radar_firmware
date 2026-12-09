# Live phase and array bearing in Field Cart 1.7.0

Open **Launch Field Cart.cmd** and press **Run**. The cart-relative cone shows distance forward, distance to the side and signed bearing for one reflector. Each display update uses both receivers and the saved empty reference. The first bearing decision needs 16 consecutive usable receiver windows. Updates then arrive every four new windows. **Pause** suspends acquisition and **Stop** closes the recording.

## How to read the cone

* **Position estimate** uses the phase difference between the receivers to pick the side. The array model estimates magnitude on that side. If its original signed estimate disagrees, Field Cart fits the receiver data against the measured array response on the phase-selected side. A failed fit leaves bearing unresolved.
* **Near center** needs a phase estimate within 7° of straight ahead, corroborated by the receiver response. The marker sits at the midpoint of that band. At the calibrated middle distance, the local power ratio can distinguish a small real phase offset from evidence for center. A weak phase offset can select a side only if both the local response and an accepted array estimate support that side.
* **Center assumed** means range is available and the direction remains unresolved. A blue marker shows the range at 0° for display. The receipt preserves the unresolved direction. The model rows show the available evidence, including any tentative side.
* **No supported range** leaves the cone without a target marker. A receiver dropout, pause or old reading clears stale positions.

The phase calibration covers measured slant ranges from about **12 ft 11 in to 16 ft 4 in** for this receiver layout. The range display extends to 20 ft. Outside the measured phase interval, a valid range can still show a blue center marker. The individual array and power models can also supply separately labeled diagnostics where their own calibration applies.

## What the six 14 ft placements showed

| Tape mark from the RX midpoint | First visit | Repeat visit |
| --- | --- | --- |
| 14 ft forward, centered | Near center at 13 ft 8 in range | Near center at 13 ft 4 in range |
| 14 ft forward, 4 ft left | 17.9° left at 14 ft 7 in range | Phase favored left, array angle unresolved at 13 ft 6 in range |
| 14 ft forward, 4 ft right | 19.0° right at 13 ft 10 in range | 19.0° right at 14 ft 3 in range |

The side marks were nominally 15.95° from boresight. The three numeric off-center estimates had errors of 1.9°, 3.1° and 3.1°. Both center marks were recognized within the center band. The six visits informed the design, and the first visit at each mark set the local power-ratio reference. They show how the implemented rule behaves on these recordings. Fresh placements are needed to establish accuracy elsewhere. The separate empty-scene run covered 48 dual-channel windows. None produced a target marker.

On five earlier recordings replayed through the same rule, the cone reported two signed angles. Their errors were 0.5° and 6.3°. It used **Center assumed** on the other three, including one genuinely centered visit and two off-center visits. The blue marker indicates a usable range even when the side remains ambiguous.

![Replay of the second right visit showing the reported angle and the individual model readings.](Live%20phase%20and%20array%20cone.png)

New recordings save the range calibration, array model, phase references, power-ratio model and selection policy before the first window. For replay, the app uses the stored model snapshot when available. Older recordings can show the current comparison models alongside their original array evidence. The live decision is recorded in `live_cone_decision`. The existing array-only fields remain available for historical comparisons.

The [field study and original predictions](https://github.com/nathanielk108/radar_firmware/tree/main/data/field_cart_2026_12/14ft_repeatability) and [both receivers' raw recordings](https://github.com/nathanielk108/radar_firmware/releases/tag/field-cart-163-bearing-repeatability-data-2026-12-09) are available on GitHub.
