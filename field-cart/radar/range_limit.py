"""Operating half-path range shared by map projections, spectra and peak lists."""
import numpy as np

OPERATING_RANGE_M = 20 * .3048


def contains(meters):
    values = np.asarray(meters)
    return (values >= 0) & (values <= OPERATING_RANGE_M)


def displayed_comparison(comparison, offsets=(0., 0.)):
    """Filter already-extracted peaks, preserving their full-spectrum empty matches."""
    if comparison is None:
        return None
    channels = []
    for channel, offset in zip(comparison["channels"], offsets):
        peaks = []
        for p in channel["peaks"]:
            position = p["apparent_m"] - offset
            if contains(position):
                peaks.append(dict(p, display_range_m=position))
        channels.append(dict(channel, peaks=peaks, calibration_offset_m=float(offset)))
    return dict(comparison, channels=channels, operating_range_m=OPERATING_RANGE_M)
