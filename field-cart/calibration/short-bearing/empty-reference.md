# Rebuilding the short-range empty reference

From the Field Cart source directory, run the verifier on the extracted native field dataset. It reads the range calibration in the layout directory and uses the same signed receiver timing alignment as the application.

```powershell
py -B calibration/short-bearing/verify_short_reference.py "$env:USERPROFILE/Documents/radar-field-data/cart-j14-right-left"
```

The two inputs are `20261209T194612.457928Z-slope-empty-69cf1` and `20261209T194643.588675Z-slope-empty-check-4c857`, in that order. Each contains four complete simultaneous triangle acquisitions, numbered 0003, 0008, 0010 and 0013. The verifier checks the SHA-256 digest of each scope capture record, waveform record and both receivers’ original ADC files. It also checks the capture timing, sample count, clipping and chirp alignment. It recomputes the complex cross-power on each sweep leg at each selected beat frequency.

The 1.7.1 reference contains **53 frequency bins**, from index 24 through 76 at 305.17578125 Hz spacing. Seventeen bins overlap the 1.7.0 phase reference. Every overlap is compared with the recomputation before its archived coefficients are retained. The signed field result is in [the rebuild receipt](empty-reference-verification.json).

Use `--app PATH` for another 1.7.1 source directory, or `--empty-sessions FIRST SECOND` if the native session directories are elsewhere. To materialize the rebuilt module, add `--write rebuilt_reference.py` with a new output filename. The report identifies numerical agreement and gives both exact digests, which also expose any last-bit floating-point differences on another platform.
