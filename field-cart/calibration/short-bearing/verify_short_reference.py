"""Rebuild the 1.7.1 complex empty spectra from two raw, simultaneous-receiver sessions."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import pprint
import sys

os.environ['OPENBLAS_NUM_THREADS'] = '1'
os.environ['OMP_NUM_THREADS'] = '1'

import numpy as np


def aligned_legs(waves, shift, rate, assets):
    """Remove DC on each aligned leg using the timing and windowing of the calibration."""
    period = assets['period_s']
    samples = round(period * .5 * .64 * rate)
    t = np.arange(samples)
    legs = []
    for half in (0., .5):
        phase = (shift + assets['timing_origin']) / assets['bins'] + half + .09
        starts = np.rint((np.arange(-1, 63) + phase) * period * rate).astype(int)
        starts = starts[(starts >= .001 * rate) & (starts + samples < waves.shape[-1] - .001 * rate)]
        if not len(starts):
            raise ValueError('Empty signed leg after alignment')
        leg = waves[:, starts[:, None] + t].astype(float)
        legs.append(leg - leg.mean(-1, keepdims=True))
    return legs


def read_session(session, expected, assets, analog, phase_bearing, store):
    if session.name != expected['session']:
        raise ValueError(f"Expected native session {expected['session']}, got {session}")
    manifest = store.read(session / 'manifest.json')
    if manifest['state'] != 'closed' or manifest.get('synthetic') or manifest['session'] != session.name:
        raise ValueError(f'Expected closed physical session {session.name}')
    windows = sorted((session / 'slope-windows').glob('window-*'))
    triangles = [w for w in windows if store.read(w / 'waveform.json')['condition'] == 'triangle318']
    if len(triangles) != 4:
        raise ValueError(f'Expected four triangle records in {session.name}')
    hashes = {}
    records = []
    for window in triangles:
        hashes[window.name] = {name: hashlib.sha256((window / name).read_bytes()).hexdigest()
                               for name in ('capture.json','waveform.json','analog-ch1.bin','analog-ch2.bin')}
        if hashes[window.name] != expected['member_digests'].get(window.name):
            raise ValueError(f'Physical input checksum differs at {session.name}/{window.name}')
        waveform = store.read(window / 'waveform.json')
        capture = store.read(window / 'capture.json')
        if waveform['status'] != 'complete' or not capture['triggered'] or any(capture['clip_or_hole_samples']):
            raise ValueError(f'Incomplete scope acquisition in {window}')
        rate = 1 / capture['analog_channels'][0]['preamble'][4]
        _, waves, codes = analog.traces(window, capture)
        if rate != assets['clock_hz'] or waves.shape != (2,assets['record_samples']) or np.any((codes==0)|(codes==255)):
            raise ValueError(f'Unexpected raw records in {window}')
        shift = phase_bearing._shift(waves)
        if shift is None:
            raise ValueError(f'Triangle alignment failed in {window}')
        records.append(aligned_legs(waves, shift, rate, assets))
    return dict(session=session.name, member_digests=hashes), records


def cross_spectrum(group, basis):
    rows = []
    for legs in group:
        pairs = []
        for leg in legs:
            coefficients = leg @ basis
            pairs.append(np.mean(coefficients[0] * coefficients[1].conj()))
        rows.append(pairs)
    return [[float(z.real), float(z.imag)] for z in np.mean(rows, axis=0)]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('layout', type=Path, help='Raw field layout containing calibration/parked-range.json')
    parser.add_argument('--app', type=Path, default=Path(__file__).resolve().parents[2],
                        help='Field Cart 1.7.1 source directory containing radar/')
    parser.add_argument('--empty-sessions', type=Path, nargs=2, metavar=('EMPTY','EMPTY_CHECK'),
                        help='Override the two session locations; default is layout/<native session name>')
    parser.add_argument('--write', type=Path, help='Write the reconstructed Python asset to a new file')
    args = parser.parse_args()
    sys.path.insert(0,str(args.app.resolve()))
    from radar import analog, parked_range, phase_bearing, store

    legacy = phase_bearing.bundled_profile()
    expected = phase_bearing.short_reference()
    assets, rule = legacy['assets'], legacy['rule']
    profile = parked_range.load_profile(args.layout / 'calibration/parked-range.json')
    if profile['id'] != assets['range_profile_id'] or store.digest(profile['settings']) != assets['settings_hash']:
        raise ValueError('The measured settings differ from the physical range profile')
    sessions = args.empty_sessions or [args.layout / name for name in assets['empty_sessions']]
    if [s.name for s in sessions] != assets['empty_sessions']:
        raise ValueError('The supplied empty sessions have the wrong names or order')
    evidence, groups = zip(*(read_session(s,e,assets,analog,phase_bearing,store)
                             for s,e in zip(sessions,expected['empty_sessions'],strict=True)))

    cell = rule['range_cell_ft']
    offset = parked_range._experimental_readout(dict(candidates=[[],[]],range_cell_ft=cell),profile)['offset_ft']
    visit_domain = [6.-.5/12.,16.]
    group_domain = [visit_domain[0]-cell/2,visit_domain[1]+cell/2]
    step = assets['if_step_hz']
    factor = 2 * profile['settings']['program']['slope_hz_s'] * parked_range.FT / parked_range.C
    bins = range(math.floor((group_domain[0]+offset)*factor/step),
                 math.ceil((group_domain[1]+offset)*factor/step)+1)
    samples = groups[0][0][0].shape[-1]
    window = np.hanning(samples)
    t = np.arange(samples)
    means, overlap, largest_error = [], 0, 0.
    for index in bins:
        basis = 2 * window * np.exp(-2j*np.pi*(index*step)*t/assets['clock_hz']) / window.sum()
        pair = [cross_spectrum(g,basis) for g in groups]
        recorded = expected['empty_leg_means'][index-expected['first_if_bin']]
        np.testing.assert_allclose(pair,recorded,rtol=1.e-11,atol=1.e-18)
        largest_error = max(largest_error,float(np.max(np.abs(np.array(pair)-recorded))))
        j = index-assets['first_if_bin']
        if 0 <= j < len(assets['empty_leg_means']):
            prior = assets['empty_leg_means'][j]
            np.testing.assert_allclose(pair,prior,rtol=1.e-11,atol=1.e-18)
            if prior != recorded:
                raise ValueError(f'Bundled reference changed a legacy bin at {index}')
            pair = prior
            overlap += 1
        means.append(pair)
    obj = dict(schema='cart-phase-short-empty-v1',legacy_assets_id=assets['id'],range_profile_id=profile['id'],
               input_settings_id=assets['settings_hash'],template_sha256=rule['template_sha256'],
               visit_radius_ft=visit_domain,group_radius_ft=group_domain,if_step_hz=step,first_if_bin=bins.start,
               range_cell_ft=cell,empty_sessions=list(evidence),empty_leg_means=means)
    if {k:v for k,v in obj.items() if k!='empty_leg_means'} != {
            k:v for k,v in expected.items() if k not in ('id','empty_leg_means')}:
        raise ValueError('Reconstructed calibration metadata differ')
    obj['id'] = store.digest(obj)
    if args.write:
        with args.write.open('x',encoding='utf8') as stream:
            stream.write('"""Measured empty-scene cross-power by IF bin and triangle leg, for the stationary short-range fit."""\n\n'
                         +'REFERENCE = '+pprint.pformat(obj,width=120,sort_dicts=False)+'\n')
    print(json.dumps(dict(session_names=[s.name for s in sessions],aligned_windows=[len(g) for g in groups],
                          first_if_bin=bins.start,last_if_bin=bins.stop-1,if_bins=len(bins),legacy_bins=overlap,
                          max_abs_component_difference=largest_error,numerical_parity=True,
                          rebuilt_id=obj['id'],bundled_id=expected['id'],exact_digest=obj['id']==expected['id']),
                     indent=2))


if __name__ == '__main__':
    main()
