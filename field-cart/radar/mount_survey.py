"""Mechanical survey of an unchanged cart; measurements use SI in stored files.

Cart X points right, Y forward, Z up. The origin is the midpoint between
the RX centres. Unknown coordinates and uncertainties stay null in evidence.
"""
from copy import deepcopy
import math
from pathlib import Path
import numpy as np
from . import store


VECTORS=("imu_board_center_m","horn_opening_m")
FIELDS=(*VECTORS,"rx_spacing_m")
ERRORS=(*FIELDS,"imu_chip_from_board_m","tx_phase_from_opening_m")


def _number(value):
    if value is None:return None
    value=float(value)
    if not math.isfinite(value):raise ValueError("A measured length must be finite.")
    return value


def _vector(values):
    if len(values)!=3:raise ValueError("Enter right, forward and up offsets from the RX midpoint.")
    return [_number(v) for v in values]


def _bound(value):
    if value is None:return None
    values=[_number(v) for v in value] if isinstance(value,(list,tuple,np.ndarray)) else [_number(value)]
    if len(values) not in (1,3) or any(v is not None and v<0 for v in values):
        raise ValueError("Uncertainty is a nonnegative length or three axis bounds.")
    return values if len(values)==3 else values[0]


def _safe_radius(bound):
    if isinstance(bound,list):
        return None if any(x is None for x in bound) else float(np.linalg.norm(bound))
    return bound


def current_survey(layout):
    survey=store.read(store.profile_dir(layout)/"mount-survey.json",{})
    if survey and survey["layout_hash"]!=store.digest(layout):
        raise ValueError("Mount survey belongs to another hardware setup.")
    return survey


def save_survey(layout,*,imu_board_center_m=None,horn_opening_m=None,rx_spacing_m=None,
                uncertainty_m=None,source="Operator tape survey",notes="",hardware_unchanged=True):
    """Merge a repeat measurement. Each populated field retains its provenance.

    A None field is omitted from an update. None components within an explicit
    vector mean unmeasured axes. Do not transfer this overlay to a moved rig.
    """
    if not hardware_unchanged:
        raise ValueError("Save the changed physical arrangement under a new layout before recording its survey.")
    inputs=dict(imu_board_center_m=imu_board_center_m,horn_opening_m=horn_opening_m,rx_spacing_m=rx_spacing_m)
    uncertainty_m=uncertainty_m or {}
    if not any(v is not None for v in inputs.values()) and not uncertainty_m:
        raise ValueError("Enter at least one physical measurement or uncertainty.")
    if set(uncertainty_m)-set(ERRORS):
        raise ValueError("Unknown mount-survey uncertainty field.")
    if not isinstance(source,str) or not source.strip():raise ValueError("Describe the measurement source.")
    root=store.profile_dir(layout)
    archive=root/"mount-surveys"
    archive.mkdir(parents=True,exist_ok=True)
    import msvcrt
    with (archive/".write-lock").open("a+b") as lock:
        if not lock.tell():lock.write(b"0");lock.flush()
        lock.seek(0)
        msvcrt.locking(lock.fileno(),msvcrt.LK_LOCK,1)
        try:
            prior=current_survey(layout)
            survey=deepcopy(prior) if prior else dict(schema=1,layout_id=layout["id"],layout_hash=store.digest(layout),
                    frame="RX midpoint; +X right, +Y forward, +Z up",measurements={k:None for k in FIELDS},
                    uncertainty_m={k:None for k in ERRORS},evidence={})
            stamp=store.stamp()
            for name,value in inputs.items():
                if value is None:continue
                v=_vector(value) if name in VECTORS else _number(value)
                if name in VECTORS and all(a is None for a in v):raise ValueError("A surveyed vector needs at least one measured axis.")
                if name=="rx_spacing_m" and v<=0:raise ValueError("RX centre spacing must be positive.")
                survey["measurements"][name]=v
                survey["uncertainty_m"][name]=None
                survey["evidence"][name]=dict(source=source,notes=notes,recorded_utc=stamp)
            for name,value in uncertainty_m.items():
                survey["uncertainty_m"][name]=_bound(value)
                survey["evidence"]["uncertainty_"+name]=dict(source=source,notes=notes,recorded_utc=stamp)
            survey.update(recorded_utc=stamp,source=source,notes=notes,previous_revision=prior.get("revision"))
            survey.pop("revision",None)
            survey["revision"]=store.digest(survey)
            store.write(archive/(stamp+"-"+survey["revision"][:12]+".json"),survey)
            store.write(root/"mount-survey.json",survey)
            return survey
        finally:
            lock.seek(0);msvcrt.locking(lock.fileno(),msvcrt.LK_UNLCK,1)


def bundle(folder):
    """Read only an immutable session snapshot, even during deterministic replay."""
    directory=Path(folder)
    session=directory if (directory/"manifest.json").exists() else directory.parent
    cal=session/"calibration"
    survey=store.read(cal/"mount-survey.json",{})
    if not survey:return {},{},{}
    layout=store.read(session/"layout.json")
    if survey["layout_hash"]!=store.digest(layout):raise ValueError("Survey/layout snapshot mismatch.")
    model=store.read(cal/"receiver.json",{})
    if not model:model=store.read(cal/"fit-frozen.json",{})
    return survey,layout,model


def _merged(reference,vector):
    return [float(old if new is None else new) for old,new in zip(reference,vector)]


def _field_landmark(origin,rotation,body):
    """Preserve measured components when an unmeasured axis cannot affect them."""
    missing=np.array([v is None for v in body])
    estimate=origin+rotation@np.asarray([0. if v is None else v for v in body])
    mixed=np.any(abs(rotation[:,missing])>1e-8,axis=1)
    return [None if unknown else float(value) for value,unknown in zip(estimate,mixed)]


def fit_mount(layout,survey):
    """Build mechanical priors for a NEW fit, never edit an existing RF model."""
    if not survey:return {}
    if survey["layout_hash"]!=store.digest(layout):raise ValueError("Survey and fitting layout differ.")
    measured=survey["measurements"]
    out={"survey_revision":survey["revision"]}
    if measured["rx_spacing_m"] is not None:
        old=np.asarray(layout["rx_m"],float)
        baseline=old[1]-old[0]
        norm=np.linalg.norm(baseline)
        if norm<1e-8:raise ValueError("Establish receiver order and baseline direction before using measured spacing.")
        half=.5*measured["rx_spacing_m"]*baseline/norm
        out["rx_m"]=[(-half).tolist(),half.tolist()]
        out["rx_spacing_uncertainty_m"]=survey["uncertainty_m"]["rx_spacing_m"]
    if measured["horn_opening_m"] is not None:
        out["tx_m"]=_merged(layout["tx_m"],measured["horn_opening_m"])
        out["tx_reference"]="Mechanical opening prior; electrical phase centre estimated by reflector fit."
        mechanical=_safe_radius(survey["uncertainty_m"]["horn_opening_m"])
        electrical=_safe_radius(survey["uncertainty_m"]["tx_phase_from_opening_m"])
        # Unknown opening-to-electrical displacement retains the fit's existing
        # geometry search allowance and cannot qualify a phase centre.
        radius=layout.get("tx_uncertainty_m",.12) if electrical is None else electrical
        out["tx_uncertainty_m"]=float(radius)+(mechanical or 0.)
        out["tx_height_uncertainty_m"]=max(out["tx_uncertainty_m"],layout.get("tx_height_uncertainty_m",0.))
        out["electrical_offset_uncertainty_measured"]=electrical is not None
    return out


def profile_geometry(calibration,survey):
    if not survey or not calibration:return calibration
    center=survey["measurements"]["imu_board_center_m"]
    if center is None:return calibration
    cfg=deepcopy(calibration)
    board_err=_safe_radius(survey["uncertainty_m"]["imu_board_center_m"])
    chip_err=_safe_radius(survey["uncertainty_m"]["imu_chip_from_board_m"])
    for p in cfg.get("sensors",{}).values():
        # Retain specifically measured die locations, including legacy nonzero
        # offsets, rather than downgrading them to a shared board-centre proxy.
        old=p.get("lever_m",[0.,0.,0.])
        if p.get("lever_reference")=="individual sensor" or (p.get("lever_reference") in (None,"unspecified") and any(old)):
            continue
        p["lever_m"]=_merged(old,center)
        allowance=p.get("lever_sigma_m",.30)
        p["lever_sigma_m"]=(board_err+chip_err if board_err is not None and chip_err is not None and None not in center
                            else max(allowance,(board_err or 0.)+(chip_err or 0.)))
        p["lever_reference"]="board centre proxy"
        p["lever_uncertainty_measured"]=board_err is not None and chip_err is not None and None not in center
    cfg["mount_survey_revision"]=survey["revision"]
    return cfg


def motion_geometry(motion,layout,survey,rf_model=None):
    if not survey:return motion
    prior=fit_mount(layout,survey)
    result=dict(motion)
    if rf_model:
        # Existing fit delay and differential phase belong to its receiver
        # geometry. The mapper applies its fitted TX shift from layout TX.
        result["rx_body_m"]=rf_model.get("rx_m",layout["rx_m"])
        result["tx_body_m"]=layout["tx_m"]
    elif "rx_m" in prior:
        result["rx_body_m"]=prior["rx_m"]
    result["mount_survey_revision"]=survey["revision"]
    return result


def add_landmarks(poses,layout,survey,rf_model=None):
    if not survey:return poses
    prior=fit_mount(layout,survey)
    m=survey["measurements"]
    for p in poses:
        p["mount_survey_revision"]=survey["revision"]
        if not p["valid"]:continue
        r=np.asarray(p["rotation_body_to_field"])
        origin=np.asarray(p["midpoint_m"])
        for key,body in (("horn_opening_field_m",m["horn_opening_m"]),("imu_board_center_field_m",m["imu_board_center_m"])):
            if body is not None:
                p[key]=_field_landmark(origin,r,body)
        if "rx_m" in prior:p["surveyed_rx_centres_field_m"]=(origin+np.asarray(prior["rx_m"])@r.T).tolist()
        if rf_model and "tx_m" in rf_model:
            p["fitted_effective_tx_field_m"]=(origin+r@rf_model["tx_m"]).tolist()
    return poses
