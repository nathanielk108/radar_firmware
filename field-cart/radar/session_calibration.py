"""Bind session replay to a recorded bearing calibration, or request the bundled rule explicitly."""
import hashlib
from pathlib import Path

from . import combined_bearing, cone_bearing, store

NAME='combined-bearing.json'
CONE_NAME='cone-models.json'


def snapshot_bundled(session):
    """Freeze the installed rule before the first window of a new recording."""
    session=Path(session)
    meta=store.read(session/'manifest.json')
    if meta.get('state')!='open' or any((session/'slope-windows').glob('window-*')):
        raise ValueError('Bearing calibration must be frozen before recording begins')
    rule=combined_bearing.load_profile()
    path=session/'calibration'/NAME
    store.write(path,rule)
    files=dict(meta.get('calibration_files',{}))
    files[NAME]=hashlib.sha256(path.read_bytes()).hexdigest()
    cone=cone_bearing.bundled_profile()
    cone_path=path.with_name(CONE_NAME)
    store.write(cone_path,cone)
    files[CONE_NAME]=hashlib.sha256(cone_path.read_bytes()).hexdigest()
    store.change_manifest(session,calibration_files=files,experimental_bearing_profile_id=rule['id'],cone_model_profile_id=cone['id'])
    return rule


def select_cone(session,*,current=False):
    session=Path(session)
    meta=store.read(session/'manifest.json',{})
    path=session/'calibration'/CONE_NAME
    expected=meta.get('calibration_files',{}).get(CONE_NAME)
    declared=meta.get('cone_model_profile_id')
    if expected or declared or path.exists():
        if not path.is_file() or (expected and hashlib.sha256(path.read_bytes()).hexdigest()!=expected):
            raise ValueError('Recorded cone model snapshot is missing or changed')
        saved=cone_bearing.checked(store.read(path))
        if declared and declared!=saved['id']:
            raise ValueError('Recorded cone model identity mismatch')
        if not current:return saved,'recorded'
    return cone_bearing.bundled_profile(),'current' if current else 'current-on-archive'


def select(session,*,current=False):
    session=Path(session)
    meta=store.read(session/'manifest.json',{})
    path=session/'calibration'/NAME
    bundled=combined_bearing.load_profile()
    saved=None
    checksum=meta.get('calibration_files',{}).get(NAME)
    declared=meta.get('experimental_bearing_profile_id')
    if path.is_file():
        if checksum and hashlib.sha256(path.read_bytes()).hexdigest()!=checksum:
            raise ValueError('Bearing snapshot differs from its recording manifest')
        saved=combined_bearing.load_profile(path)
        if declared and saved['id']!=declared:
            raise ValueError('The recorded bearing profile ID differs from its snapshot')
    elif checksum or declared:
        raise ValueError('The recording is missing its declared bearing calibration snapshot')
    active=bundled if current or saved is None else saved
    mode='current' if current else ('recorded' if saved is not None else 'bundled-fallback')
    provenance=dict(model_selection=mode,recorded_bearing_profile_id=saved['id'] if saved is not None else None,
                    bundled_bearing_profile_id=bundled['id'],applied_bearing_profile_id=active['id'],
                    recording_application=meta.get('settings',{}).get('capture_app_version') or meta.get('software'))
    return active,provenance
