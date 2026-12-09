"""Lock a prediction for one parked reflector from the first sixteen recorded windows."""
import json
import os
from pathlib import Path
import tempfile

from . import VERSION, paired_range, session_calibration, store
from .live_range import LiveRange
from .target_coordinates import diagnostic_position


def predict_recording(session,*,current=False):
    session = Path(session).resolve()
    manifest = store.read(session / 'manifest.json')
    if (manifest.get('purpose') != 'live-wall-range' or manifest.get('state') != 'closed'
            or manifest.get('synthetic') or manifest.get('session') != session.name):
        raise ValueError('Choose a closed physical live range recording.')
    rule,provenance = session_calibration.select(session,current=current)
    cone,source=session_calibration.select_cone(session,current=current)
    engine = LiveRange(session / 'calibration' / 'parked-range.json',combined_profile=rule,cone_profile=cone)
    if manifest.get('layout_hash') != engine.profile['settings']['layout_hash']:
        raise ValueError('The antenna layout differs from the recorded range calibration.')
    folders = sorted((session / 'slope-windows').glob('window-*'))[:16]
    if len(folders) != 16:
        raise ValueError('The recording needs sixteen consecutive live windows.')

    groups = []
    for i, folder in enumerate(folders):
        meta = store.read(folder / 'waveform.json')
        sequence = meta['capture_sequence']
        if i == 0:
            first = sequence
            epoch = meta['continuity_epoch']
        if (sequence != first + i or meta['continuity_epoch'] != epoch or not meta.get('live_range')
                or meta.get('condition') != 'triangle318' or meta.get('status') != 'complete'):
            raise ValueError('The first sixteen windows are incomplete or their sequence is interrupted.')
        frame = engine.feed(folder)
        if (i + 1) % 4 == 0:
            observed = paired_range.observation(frame)
            groups.append(dict(end_sequence=sequence, range_ft=frame.get('estimate_ft'),
                               reason=frame.get('reason'), rx_valid=frame.get('rx_valid'),
                               paired_contrast_db=observed['paired_contrast_db'],strong=observed['strong'],
                               strength_reason=observed['reason'],used=False))

    consensus = frame['range_consensus']
    range_ft = consensus['range_ft'] if consensus['ready'] and consensus['updated'] else None
    # Raw groups remain readable even when a clipped window restarted the live consensus.
    details = {row['end_sequence']:row for row in consensus['groups']}
    for group in groups:
        row = details.get(group['end_sequence'])
        if row:group['used'] = row['used']
    point = frame.get('experimental_wall_point') if range_ft is not None else None
    evidence = {k: v for k, v in frame.items() if k.startswith('experimental_bearing_')}
    result = store.jsonable(dict(session=session.name, application=VERSION, recorded_windows=[p.name for p in folders],
        range_profile_id=engine.profile['id'], created_utc=store.stamp(), groups=groups, range_ft=range_ft,
        range_consensus=consensus,
        bearing_deg=point['bearing_deg'] if point else None, forward_ft=point['forward_ft'] if point else None,
        right_ft=point['right_ft'] if point else None, status=point['status'] if point else 'unresolved',
        point=point, diagnostic_position=diagnostic_position(frame) if point is None and range_ft is not None else None,
        bearing_evidence=evidence,bearing_models=frame.get('bearing_models',{}),live_cone_decision=frame.get('live_cone_decision'),
        cone_model_selection=source,cone_model_profile_id=cone['id'],operator_coordinates_used=False,**provenance))
    result['id'] = store.digest(result)
    return result


def lock_prediction(session, destination,*,current=False):
    path = Path(destination)
    if path.exists():
        raise FileExistsError(path)
    result = predict_recording(session,current=current)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf8', dir=path.parent, delete=False) as file:
        temporary = Path(file.name)
    try:
        with temporary.open('w', encoding='utf8') as file:
            json.dump(result, file, indent=2, allow_nan=False)
            file.flush()
            os.fsync(file.fileno())
        os.link(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
    return result
