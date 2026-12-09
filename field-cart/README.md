# Field Cart

Field Cart is a standalone Windows x64 app for a dual-receiver FMCW radar cart. It records simultaneous signed oscilloscope traces, can record both native IMUs on the firmware's digital sweep path, and replays saved observations locally. Its live display estimates range over 0–20 ft. For a single stationary reflector, it also estimates bearing in degrees and distance forward and sideways in feet and inches. Field-fixed localization and independently validated bearing remain open for this layout.

## Use the Windows release

Extract **Field-Cart-1.7.0-Windows-x64.zip** and double-click **Launch Field Cart.cmd**. Leave the launcher beside the extracted **bin** folder. The packaged release uses its bundled Python and starts offline. A Windows VISA driver supporting the Keysight USB scope is required for physical acquisition.

Press **Run** once. **Cone map** shows forward distance, lateral offset and bearing for a single reflector. Each estimate uses a common measured range. The phase difference selects the side and the array calibration supplies the angle. The cone indicates **Near center** when the receiver evidence supports the center band, or **Center assumed** when only range is resolved. Color-coded rows show the separate model estimates. The phase method currently covers measured ranges from about 12 ft 11 in to 16 ft 4 in. The range display covers 0–20 ft. [Live model, replay results and cone preview](reports/Live%20phase%20and%20array%20bearing.md)

Version 1.6.3 includes all six visits in the latest series, bringing the angular refit to 26 distinct placements and repeat visits. The last four gave four ranges and one angular position. [Updated model, results and cone preview](reports/Center%20assumption%20and%20model%20update.md) · [Next field measurements](reports/Field%20measurements%20for%20bearing.md)

In the earlier array-only study, a fresh visit 10 ft forward and 4 ft right returned 12 ft 1 in with bearing unresolved. The same mark's training recording gave 21.8° right. See the [field comparison and cone preview](reports/Mirror%20calibration%20and%20cone.md) for both results, the range rule and the earlier 15 ft regression.

Version 1.6.2 applies a side- and range-dependent response to measured bearings. The archived 10 ft forward, 4 ft right repeat moved from 6.21° to 13.17° right against 21.80° on tape. That visit was used to fit the response. Leaving its tape coordinates out of the response fit gave 7.22° right. The eleven numerical archived visits include both points and labeled diagnostics. [Field results and limitations](reports/Angle%20response%20and%20field%20validation.md) · [Reproduce the response from 22 visit fixtures](calibration/angle-response/README.md)

To score a closed physical recording offline using the same estimator, run `bin\FieldCart.exe --predict-recording "path\to\session" "new-prediction.json"`. Read `live_cone_decision` for the 1.7.0 cone result and `bearing_models` for the individual models. The receipt keeps the historical array-only position fields, input window names and calibration IDs. It refuses to overwrite a previous prediction. Save it before revealing the tape measurements when evaluating a blind placement.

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
