# Field Cart

Field Cart is a standalone Windows x64 app for a dual-receiver FMCW radar cart. It records simultaneous signed oscilloscope traces, can record both native IMUs on the firmware's digital sweep path, and replays saved observations locally. Its live display estimates range over 0–20 ft. For a single stationary reflector, it also estimates bearing in degrees and distance forward and sideways in feet and inches. Field-fixed localization and independently validated bearing remain open for this layout.

## Use the Windows release

Extract **Field-Cart-1.6.3-Windows-x64.zip** and double-click **Launch Field Cart.cmd**. Leave the launcher beside the extracted **bin** folder. The packaged release uses its bundled Python and starts offline. A Windows VISA driver supporting the Keysight USB scope is required for physical acquisition.

Press **Run** once. **Cone map** plots a single reflector up to 20 ft from the receiver midpoint. Read forward distance, lateral offset and signed angle in the value panel. When bearing is unresolved, a blue marker places the return straight ahead at its measured range. The panel labels those coordinates **assumed**. **Receiver history** shows the signed traces and a background-corrected heatmap over time. The app uses the range from both receivers to select its angular calibration. A separate far fit applies when all four group ranges fall in its working interval of 16 ft 6 in to 20 ft.

Version 1.6.3 includes all six visits in the latest series, bringing the angular refit to 26 distinct placements and repeat visits. The last four gave four ranges and one angular position. [Updated model, results and cone preview](reports/Center%20assumption%20and%20model%20update.md) · [Next field measurements](reports/Field%20measurements%20for%20bearing.md)

An amber dot gives a cart-relative position. A hollow diamond gives the median of at least three individually usable group bearings when their agreement falls short of the position rule. A fresh visit 10 ft forward and 4 ft right returned 12 ft 1 in with bearing unresolved. The same mark's training recording gave 21.8° right. See the [field comparison and cone preview](reports/Mirror%20calibration%20and%20cone.md) for both results, the range rule and the earlier 15 ft regression.

Version 1.6.2 applies a side- and range-dependent response to measured bearings. The archived 10 ft forward, 4 ft right repeat moved from 6.21° to 13.17° right against 21.80° on tape. That visit was used to fit the response. Leaving its tape coordinates out of the response fit gave 7.22° right. The eleven numerical archived visits include both points and labeled diagnostics. [Field results and limitations](reports/Angle%20response%20and%20field%20validation.md) · [Reproduce the response from 22 visit fixtures](calibration/angle-response/README.md)

To score a closed physical recording offline using the same estimator, run `bin\FieldCart.exe --predict-recording "path\to\session" "new-prediction.json"`. The receipt records the first sixteen windows, signed position, diagnostic result, calibration IDs and range groups. It refuses to overwrite a previous prediction. Save it before revealing the tape measurements when evaluating a blind placement.

To rebuild the angular response from the 26 included visit fixtures, run `py calibration/angle-response/verify_six.py` from this directory. To also check all 416 dual-receiver windows, extract the field collection and its supplements into one layout directory, then run `py calibration/verify_combined_profile.py "path\to\cart-j14-right-left"`. [Full field recording index](../data/field_cart_2026_12/README.md) · [Calibration verification](calibration/README.md)

For the field cart used in the release, restore the separate dataset under **Documents\radar-field-data\cart-j14-right-left**. Its **layout.json**, **calibration** directory, and individual session folders must be at this level. Select the layout matching the physical antenna arrangement. A changed cart needs its own measurements. The normal Run button activates the real radar and oscilloscope. Open recording replays a saved session folder.

See the [operator card](Outdoor%20operator%20card.html), [recording format](reports/Recording%20format.md) and [parked range measurements](reports/FIELD-MEASUREMENTS.md). [Bearing field checks](reports/Bearing%20field%20check.md) document the repeated center placement and its effect on angular qualification. The [offline validation](reports/Offline%20launch%20verification.json) identifies the exact tested binaries, network isolation and recorded-data checks.

## Run from source on Windows

Open PowerShell in the directory containing **field_cart.py**, **FieldCart.spec**, **radar** and **tests**. These commands use CPython 3.14 x64 with Tk.

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
.\.venv\Scripts\python field_cart.py
```

## Build and test

```powershell
.\.venv\Scripts\python -m pip install -r requirements-build.txt
.\.venv\Scripts\python -m unittest discover -s tests -v
.\.venv\Scripts\python -m PyInstaller --noconfirm FieldCart.spec
Copy-Item -LiteralPath 'Launch Field Cart.cmd' -Destination dist
& '.\dist\Launch Field Cart.cmd' --self-test (Join-Path $PWD test-output)
& '.\dist\Launch Field Cart.cmd' --smoke (Join-Path $PWD smoke.json)
```

The spec builds **dist\bin\FieldCart.exe** and its adjacent runtime, including the operator card. The self-test writes a synthetic replay and fault-injection results under **test-output**. The smoke test opens the actual Tk interface and exits after recording its version and tab state. Carry the notices from **third-party-notices** when redistributing the bundled runtime. The published asset also includes the field reports and quick-start instructions.
