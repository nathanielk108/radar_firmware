"""Stationary, single-reflector angle diagnostic calibrated near the 15 ft arc."""
from collections import deque
from pathlib import Path

import numpy as np

from . import analog, store
from .parked_range import C, FT


def _decimate(waves, factor):
    """Zero-phase Kaiser low-pass and integer decimation; same filter as training."""
    radius = 10 * factor
    n = np.arange(-radius, radius + 1, dtype=float)
    kernel = np.sinc(n / factor) * np.kaiser(len(n), 5.)
    kernel = (kernel / kernel.sum()).astype(waves.dtype)
    padded = np.pad(waves, ((0, 0), (radius, radius)))
    blocks = np.lib.stride_tricks.sliding_window_view(padded, len(kernel), axis=1)[:, ::factor]
    return np.einsum('cti,i->ct', blocks, kernel, optimize=False)


def _covariance(folder, frequency, profile):
    meta = store.read(folder / 'capture.json')
    _, volts, codes = analog.traces(folder, meta)
    fs = 1 / meta['analog_channels'][0]['preamble'][4]
    if (fs != profile['settings']['sample_rate_hz'] or volts.shape != (2, profile['trace_length_samples'])
            or np.any((codes == 0) | (codes == 255))):
        raise ValueError('Incomplete, clipped or incompatible signed IF record')
    factor = round(fs / 500000.)
    y = _decimate(volts, factor)
    rate = fs / factor
    duration = profile['settings']['program']['duration_us'] * 1e-6 * .85
    n = round(rate * duration)
    half = y.shape[1] // 2
    segments = y[:, :2*half].reshape(2, 2, half)[:, :, :n*(half//n)].reshape(2, 2, -1, n)
    points = np.arange(n, dtype=float)
    taper = .5 - .5*np.cos(2*np.pi*points/n)
    basis = taper*np.exp(-2j*np.pi*points*frequency/rate)/taper.sum()
    values = (segments - segments.mean(axis=-1, keepdims=True)) @ basis
    cross = np.mean(values[0]*values[1].conj(), axis=1)
    pr, pl = np.mean(abs(values)**2, axis=2)
    return np.stack((cross.real, cross.imag, pr, pl), axis=-1)


def _projections(x, model):
    nodes = np.asarray(model['anchors'])
    angles = model['angles']
    metric = np.asarray(model['inverse_cov'])
    projections = []
    for j, (start, end) in enumerate(zip(nodes, nodes[1:])):
        leg = end-start
        u = (x-start) @ metric @ leg / (leg @ metric @ leg)
        t = np.clip(u, 0, 1)
        residual = x - start - t*leg
        span = angles[j+1] - angles[j]
        projections.append(dict(angle=float(angles[j]+t*span), distance=float(np.sqrt(residual@metric@residual)),
                                unbounded=float(angles[j]+u*span)))
    return sorted(projections, key=lambda a: a['distance'])


def _reason(projections, m):
    first, second = projections
    if first['distance'] > m['max_off_curve']:
        return 'Receiver response is outside the trained curve'
    if abs(first['unbounded'] - first['angle']) > m['max_extrapolated_angle_deg']:
        return 'Receiver response is beyond the surveyed angle tolerance'
    if (abs(second['angle']-first['angle']) > m['competing_prediction_deg'] and
            second['distance']-first['distance'] < m['competing_distance_difference']):
        return 'Two different angle projections fit the receiver response'
    return ''


class ExperimentalBearing:
    """Evaluate four disjoint four-window paired returns. Positive angles point right."""
    def __init__(self, range_profile):
        from ._bearing_field_profile import PROFILE
        self.profile = PROFILE
        self.model = PROFILE['model']
        self.available = (range_profile.get('id') == PROFILE['range_profile_id'] and
                          range_profile.get('settings') == PROFILE['settings'] and
                          PROFILE['id'] == store.digest({k:v for k,v in PROFILE.items() if k != 'id'}))
        self.floors = np.asarray(PROFILE['empty_covariance'])
        self.reset()

    def reset(self):
        self.paths = deque(maxlen=4)
        self.groups = deque(maxlen=4)
        self.key = None
        self.last_sequence = None
        self.output = self._blank('Waiting for 16 independent triangle windows')

    def _blank(self, reason):
        return dict(experimental_bearing_deg=None, experimental_bearing_centroid_deg=None,
                    experimental_bearing_median_deg=None, experimental_bearing_tentative_deg=None,
                    experimental_bearing_centroid_endpoint=None,
                    experimental_bearing_centroid_eligible=False, experimental_bearing_median_eligible=False,
                    experimental_bearing_tentative_reason='', experimental_bearing_ready=False,
                    experimental_bearing_updated=False, experimental_bearing_reason=reason,
                    experimental_bearing_in_family=0, experimental_bearing_groups=0,
                    experimental_bearing_source_sequence=None, experimental_bearing_group_span_deg=None,
                    experimental_bearing_profile_id=self.profile['model_id'], experimental_bearing_range_ft=None,
                    experimental_bearing_range_profile_id=self.profile['range_profile_id'])

    def _observation(self, frame):
        """Extract one range-matched feature, using the same four windows as the range fit."""
        measured = frame.get('estimate_ft')
        ex = frame.get('experimental') or {}
        if measured is None or ex.get('apparent_ft') is None or ex.get('ambiguous'):
            raise ValueError('A unique paired experimental range is required in each group')
        folders = [Path(d) for d in frame['group_folders']]
        if folders != list(self.paths):
            raise ValueError('Range and bearing did not use the same independent windows')
        frequency = 2*self.profile['settings']['program']['slope_hz_s']*ex['apparent_ft']*FT/C
        grid = self.profile['frequency_step_hz']
        i = round(frequency/grid)
        if not 0 <= i < self.floors.shape[1] or abs(i*grid-frequency) > .0001:
            raise ValueError('Target frequency is outside the matched empty calibration')
        floors = self.floors[:, i, :]
        data = np.array([_covariance(p, frequency, self.profile) for p in folders])
        excess = data.mean(axis=(0, 1)) - floors[0]
        right, left = excess[2:]
        if min(right,left) <= 0 or not np.isfinite(excess).all():
            raise ValueError('Receiver target powers are below the matched empty')
        gain = 10*np.log10(right/left)
        coherence = min(.9999, np.hypot(*excess[:2])/np.sqrt(right*left))
        x = np.array([gain, np.arctanh(coherence)])
        power_db = 10*np.log10(data[:, :, 2:].min(axis=(0,1)) / floors[:, 2:].max(axis=0))
        return dict(feature=x, range_ft=float(measured), min_power_over_empty_db=power_db)

    def _group(self, frame):
        obs = self._observation(frame)
        x, measured, power_db = obs['feature'], obs['range_ft'], obs['min_power_over_empty_db']
        projections = _projections(x, self.model)
        domain = self.model['range_gate_ft'][0] <= measured <= self.model['range_gate_ft'][1]
        strong = min(power_db) >= self.model['min_signal_over_blank_db']
        valid = domain and strong and not _reason(projections, self.model)
        return dict(x=x, range_ft=measured, angle=projections[0]['angle'], in_family=valid,
                    within_domain=domain and strong)

    def _score(self, sequence):
        result = self._blank('Four disjoint groups with usable paired ranges are required')
        result.update(experimental_bearing_groups=len(self.groups), experimental_bearing_updated=True,
                      experimental_bearing_source_sequence=sequence, experimental_bearing_ready=len(self.groups)==4)
        if len(self.groups)<4 or any(g is None for g in self.groups):
            return result
        valid = [g['angle'] for g in self.groups if g['in_family']]
        centroid = _projections(np.mean([g['x'] for g in self.groups],axis=0), self.model)
        center = centroid[0]['angle']
        domain = all(g['within_domain'] for g in self.groups)
        result.update(experimental_bearing_range_ft=float(np.mean([g['range_ft'] for g in self.groups])),
                      experimental_bearing_in_family=len(valid), experimental_bearing_centroid_deg=center,
                      experimental_bearing_group_span_deg=[min(valid),max(valid)] if valid else None)
        if len(valid)<3:
            result['experimental_bearing_reason']='Fewer than three groups fell inside the surveyed response family'
            return result
        median = float(np.median(valid))
        result['experimental_bearing_median_deg']=median
        consistent_sign = min(valid)>0 or max(valid)<0 or max(map(abs,valid))<=5
        result['experimental_bearing_median_eligible']=domain and consistent_sign
        same_side=(min(valid)>0 and center>0) or (max(valid)<0 and center<0) or (max(map(abs,valid))<=5 and abs(center)<=5)
        result['experimental_bearing_centroid_eligible']=bool(domain and consistent_sign and same_side and not _reason(centroid,self.model))
        if center == self.model['angles'][0]:result['experimental_bearing_centroid_endpoint']='left'
        if center == self.model['angles'][-1]:result['experimental_bearing_centroid_endpoint']='right'
        if result['experimental_bearing_centroid_eligible']:
            result.update(experimental_bearing_tentative_deg=center,
                          experimental_bearing_tentative_reason='Whole-visit centroid with at least three same-side groups in the calibrated family')
        if not domain:
            result['experimental_bearing_reason']='At least one group was outside the calibrated range or lacked dual-receiver power'
        elif sum(abs(v-median)<=5. for v in valid)<3:
            result['experimental_bearing_reason']='Fewer than three groups agreed within 5 degrees of their median'
        elif min(valid)<-5. and max(valid)>5.:
            result['experimental_bearing_reason']='Eligible groups support both sides beyond the zero tolerance'
        else:
            result.update(experimental_bearing_deg=median,
                          experimental_bearing_reason='Experimental 16-window estimate passed the group agreement check')
        return result

    def feed(self, frame):
        if not self.available or frame.get('primary_profile_id')!=self.profile['range_profile_id']:
            return self._blank('No matched two-receiver bearing calibration for this range profile')
        path = Path(frame['newest_window'])
        key = (path.parent.parent, frame.get('continuity_epoch'))
        seq = frame.get('capture_sequence')
        if not isinstance(seq,int) or seq<1:
            self.reset(); return self.output.copy()
        if self.key==key and seq==self.last_sequence:
            return dict(self.output,experimental_bearing_updated=False)
        if self.key!=key or frame.get('sequence_gap') or self.last_sequence is None or seq!=self.last_sequence+1:
            self.reset()
        self.key=key
        self.last_sequence=seq
        if not frame.get('new_measurement') or not all(frame.get('rx_valid',[])) or frame.get('windows_used',0)<1:
            self.reset(); return self.output.copy()
        self.paths.append(path)
        if len(self.paths)<4:
            return dict(self.output,experimental_bearing_updated=False)
        try:
            group=self._group(frame)
        except (OSError,KeyError,IndexError,ArithmeticError,TypeError,ValueError):
            group=None
        self.groups.append(group)
        self.paths.clear()
        self.output=self._score(seq)
        return self.output.copy()
