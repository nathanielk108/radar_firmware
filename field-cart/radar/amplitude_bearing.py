"""Independent two-receiver power-ratio bearing diagnostic for the measured cart."""
from bisect import bisect_right
import math
from pathlib import Path
from statistics import median

from . import store
from ._amplitude_profile import PROFILE

PROFILE_ID = '4189e7fefb575fbedaeeca4d988e074ae699d93b82d955fc59525c4a79e91c76'
RANGE_PROFILE_ID = '007c1bcc974dcf622b02cf93c9d8ba2f1af6da2b458e0b142f1e73a7fa44fc1e'


def load_profile(source=None):
    rule = PROFILE if source is None else source
    if isinstance(rule, (Path, str)):
        rule = store.read(rule)
    if (not isinstance(rule, dict) or rule.get('id') != PROFILE_ID or
            store.digest({k: v for k, v in rule.items() if k != 'id'}) != PROFILE_ID):
        raise ValueError('Amplitude calibration integrity check failed')
    return rule


def _finite(value):
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _observation(group):
    if not isinstance(group, dict):
        return None
    try:
        gain = _finite(group['feature'][0])
        radius = _finite(group['range_ft'])
        margins = [_finite(v) for v in group['min_power_over_empty_db']]
    except (KeyError, TypeError, IndexError):
        return None
    if (gain is None or radius is None or not 0 < radius <= 20 or len(margins) != 2
            or any(m is None or m < 6 for m in margins)):
        return None
    return radius, gain


def amplitude_estimate(groups, radius, range_profile_id, profile=None):
    """Use exactly four disjoint groups and the independent, accepted visit range."""
    radius = _finite(radius)
    result = dict(profile_id=PROFILE_ID, range_profile_id=range_profile_id, status='unavailable',
                  range_ft=radius, bearing_deg=None, interval_deg=None, side_supported=None, gain_db=None,
                  strong_groups=0, group_degrees=[], forward_ft=None, right_ft=None, reason='')
    if range_profile_id != RANGE_PROFILE_ID:
        return dict(result, reason='Different range calibration or receiver layout')
    try:
        rule = load_profile(profile)
    except (ValueError, TypeError, OSError):
        return dict(result, reason='Amplitude calibration unavailable')
    if groups is None or len(groups) != 4:
        return dict(result, reason='Waiting for four disjoint receiver groups')
    usable = [sample for g in groups if (sample := _observation(g)) is not None]
    result['strong_groups'] = len(usable)
    if radius is None or not 0 < radius <= 20 or len(usable) < 3:
        return dict(result, reason='No supported paired range with three strong receiver groups')
    radii, gains = zip(*usable)
    if max(radii) - min(radii) > rule['range_cell_ft']:
        return dict(result, reason='Paired groups disagree by more than one range cell')
    gain = median(gains)
    result['gain_db'] = gain
    idx = min(len(rule['strata']) - 1, bisect_right(rule['range_edges_ft'][1:], radius))
    curve = rule['strata'][idx]
    if not curve or not curve['stable_slope']:
        return dict(result, status='out_of_domain', reason='Insufficient bilateral amplitude calibration at this range')
    if not curve['radius_bounds_ft'][0] <= radius <= curve['radius_bounds_ft'][1]:
        return dict(result, status='out_of_domain', reason='Range outside measured amplitude calibration')
    lo, hi = curve['angle_bounds_deg']
    a, b = curve['a'], curve['b']

    def inversion(db):
        sine = (db - a) / b
        value = math.degrees(math.asin(sine)) if -1 <= sine <= 1 else None
        return value if value is not None and lo <= value <= hi else None

    def envelope_edge(db):
        sine = max(-1., min(1., (db - a) / b))
        return max(lo, min(hi, math.degrees(math.asin(sine))))

    result['group_degrees'] = [inversion(g) for g in gains]
    angle = inversion(gain)
    if angle is None:
        return dict(result, status='out_of_domain', reason='Power ratio outside the trained angular response')
    error = curve['max_excluded_mark_residual_db']
    lower, upper = sorted((envelope_edge(min(gains) - error), envelope_edge(max(gains) + error)))
    side = 'right' if lower > 0 else 'left' if upper < 0 else None
    theta = math.radians(angle)
    return dict(result, status='estimate', bearing_deg=angle, interval_deg=[lower, upper], side_supported=side,
                forward_ft=radius * math.cos(theta), right_ft=radius * math.sin(theta),
                reason='Amplitude estimate; side uncertain' if side is None else 'Amplitude estimate within the measured sector')
