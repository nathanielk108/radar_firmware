"""Immutable acquisition settings, append-only sessions and restartable outdoor work."""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import tempfile
from uuid import uuid4

import numpy as np

from . import VERSION
from .range_limit import OPERATING_RANGE_M

ROOT = Path.home() / "Documents" / "radar-field-data"
DEFAULT_NAME = "cart-j14-right-left"


def stamp():
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")


def read(path, default=None):
    path = Path(path)
    if not path.exists() and default is not None:
        return default
    return json.loads(path.read_text(encoding="utf-8-sig"))


def jsonable(value):
    if isinstance(value, dict):
        return {str(k): jsonable(v) for k, v in value.items()}
    if isinstance(value, (np.ndarray, tuple, list)):
        return [jsonable(v) for v in value]
    if isinstance(value, (np.integer, np.bool_)):
        return value.item()
    if isinstance(value, (np.floating, float)):
        return float(value) if np.isfinite(value) else None
    if isinstance(value, Path):
        return str(value)
    return value


def write(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf8", dir=path.parent, delete=False) as f:
        json.dump(jsonable(data), f, indent=2, allow_nan=False)
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name, path)


def digest(data):
    return hashlib.sha256(json.dumps(jsonable(data), sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def defaults():
    return dict(id=DEFAULT_NAME, version=1, tx_m=[0., 0., 0.], rx_m=[[.0127,0.,0.],[-.0127,0.,0.]],
                height_m=0., plane_z_m=0., half_beam_deg=30., horn_deg=0.,
                baseline_deg=0., channel_map=["CH1 J14B right","CH2 J14A left"],
                mount="Current cart, operator to verify offsets", probe_ratio=10., span_v=8., offset_v=1.65,
                receiver_height_difference_m=0., trigger="two IF channels / analog timing evidence",
                left_deg=-20., right_deg=20., geometry_measured=False)


def layout_dir(layout):
    name = layout["id"]
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,79}",name):
        raise ValueError("Use letters, digits, hyphens or underscores for the layout ID.")
    return ROOT / name


def save_layout(layout):
    p = layout_dir(layout) / "layout.json"
    if p.exists() and digest(read(p)) != digest(layout):
        layout = dict(layout, id=layout["id"].split("-rev-")[0] + "-rev-" + digest(layout)[:8])
        p = layout_dir(layout) / "layout.json"
    write(p,layout)
    write(ROOT / "selected-layout.json", {"id":layout["id"]})
    return layout


def selected_layout():
    name = read(ROOT/"selected-layout.json", {"id":DEFAULT_NAME})["id"]
    return read(layout_dir({"id":name})/"layout.json", defaults())


def profile_dir(layout):
    return layout_dir(layout)/"calibration"


def new_session(layout, purpose, settings, synthetic=False):
    if synthetic:
        root = ROOT / "_simulation"
    else:
        root = layout_dir(layout)
        if not (root/"layout.json").exists():
            write(root/"layout.json",layout)
    path = root/(stamp()+"-"+purpose+"-"+uuid4().hex[:5])
    path.mkdir(parents=True)
    write(path/"layout.json",layout)
    cal = profile_dir(layout)
    ids = {}
    if not synthetic:
        for name in ("background.npz","imu.json","receiver.json","fit-frozen.json","instrument.json",
                     "block-background.json","block-fit-frozen.json","block-receiver.json","mount-survey.json","parked-range.json","live-bearing.json"):
            if (cal/name).exists():
                dst = path/"calibration"/name
                dst.parent.mkdir(exist_ok=True)
                shutil.copyfile(cal/name,dst)
                ids[name] = hashlib.sha256(dst.read_bytes()).hexdigest()
    write(path/"manifest.json",dict(schema=1,software=VERSION,created_utc=stamp(),session=path.name,
        purpose=purpose,synthetic=synthetic,layout_id=layout["id"],layout_hash=digest(layout),
        calibration_files=ids,settings=settings,state="open",bursts=[],operating_range_m=OPERATING_RANGE_M))
    return path


def change_manifest(path, **items):
    obj=read(path/"manifest.json")
    obj.update(items)
    write(path/"manifest.json",obj)


def add_burst(path, folder, **info):
    manifest = read(path/"manifest.json")
    manifest["bursts"].append(dict(folder=folder.name, **info))
    write(path/"manifest.json",manifest)


def planned_positions(layout, sweep_deg, pivot_xy, mode, requested=64):
    from .mount_survey import current_survey,fit_mount
    survey=current_survey(layout)
    prior=fit_mount(layout,survey)
    mouth=survey.get("measurements",{}).get("horn_opening_m")
    measured_span="rx_m" in prior and mouth is not None and None not in mouth[:2]
    if mode == "rolling" or not (layout.get("geometry_measured") or measured_span):
        return max(2,int(requested))
    r=max(np.linalg.norm(np.array(v[:2])-pivot_xy) for v in [prior.get("tx_m",layout["tx_m"]), *prior.get("rx_m",layout["rx_m"])])
    return max(2,math.ceil(r*math.radians(abs(sweep_deg))/.010)+1)


def counts(n, stepped=False):
    q=n*(2 if stepped else 1)
    return dict(background=192,stationary=576,validation=10*q,angular=6*q,total=768+16*q,
                optional_wall=8*q)


def stages(layout):
    L,R = layout["left_deg"], layout["right_deg"]
    return [
        *[dict(key=f"bg{i}",kind="background",label=f"Clear direction {i} of 3") for i in range(1,4)],
        *[dict(key=k,kind="fit",label=label,bearing_deg=b,distance_m=d) for k,label,b,d in [
            ("cn","Center · near",0,3),("repeat","Center · near, PLL restart",0,3),
            ("cf","Center · far",0,6),("ln","Left · near",L,3),("lf","Left · far",L,6),
            ("rn","Right · near",R,3),("rf","Right · far",R,6)]],
        dict(key="checkL",kind="check",label="Held-out check · left",bearing_deg=L,distance_m=4),
        dict(key="checkR",kind="check",label="Held-out check · right",bearing_deg=R,distance_m=5)]


def load_train(directory):
    from .imaging import Analyzer, Waveform
    path=Path(directory)
    with np.load(path/"waveforms.npz",allow_pickle=False) as archive:
        data={k:archive[k] for k in archive.files}
    t=data["time_s"]
    wave=Waveform.from_meta(read(path/"session.json"))
    return Analyzer(wave,float(t[0]),round(float(np.median(np.diff(t))),15),len(t),
                    guarded=bool(read(path/"capture.json").get("analog_channels"))),data


def evidence_dir(layout):
    return profile_dir(layout)/"outdoor-work.json"


def finish_stage(layout,stage,folder,distance,height):
    from .imaging import make_background, Background, fit_calibration, check_calibration
    target=profile_dir(layout)
    state=read(evidence_dir(layout),{"records":{}})
    records=state["records"]
    analyzer, current=load_train(folder)
    from .engine import acquisition_key
    key_now=acquisition_key(read(Path(folder)/"capture.json"),read(Path(folder)/"session.json"))
    if (target/"instrument.json").exists() and read(target/"instrument.json") != key_now:
        raise ValueError("Calibration attempt uses a different instrument, channel setting or waveform.")
    if len(current["volts"]) != 64:
        raise ValueError("Saved attempt. A stationary stage requires 64 verified chirps.")
    if not np.all(np.isfinite(current["volts"])):
        raise ValueError("Saved attempt contains invalid IF samples.")
    key=stage["key"]
    if key in records:
        raise ValueError("This calibration stage is already recorded.")
    rec=dict(folder=str(folder),distance_m=distance,height_m=height,bearing_deg=stage.get("bearing_deg",0))
    records[key]=rec
    def train(key):
        r=records[key]
        a,data=load_train(r["folder"])
        if a.signature != analyzer.signature:
            raise ValueError("Scope time grid or waveform changed between calibration views.")
        return dict(r,volts=data["volts"])
    if key=="bg3":
        profile=make_background(analyzer,[train(k)["volts"] for k in ("bg1","bg2","bg3")],digest(layout))
        profile.save(target/"background.npz")
        write(target/"background-report.json",profile.report)
    if key=="rf":
        from .mount_survey import bundle,fit_mount
        bg=Background.load(target/"background.npz",digest(layout))
        survey,_,_=bundle(folder)
        model=fit_calibration(analyzer,bg,layout,[train(k) for k in ("cn","cf","ln","lf","rn","rf")],train("repeat"),
                              geometry_prior=fit_mount(layout,survey))
        write(target/"fit-frozen.json",model)
    if key=="checkR":
        bg=Background.load(target/"background.npz",digest(layout))
        model=check_calibration(analyzer,bg,layout,read(target/"fit-frozen.json"),[train("checkL"),train("checkR")])
        write(target/"receiver.json",model)
    write(target/"instrument.json",key_now)
    write(evidence_dir(layout),state)
