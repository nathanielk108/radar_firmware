"""Independent board-clock motion for live scans when IF joins are unavailable."""
import csv
import math
import io
import re
from pathlib import Path

import numpy as np
from . import pose, store
from .mount_survey import bundle,profile_geometry,motion_geometry,add_landmarks


SENSORS={"ISM330IS":(1,), "BMI323":(2,), "fused":(1,2)}


def _degrees_change(before,after):
    return (after-before+180.)%360.-180.


def _calibration(profile):
    if isinstance(profile,(str,Path)):
        path=Path(profile)
        return store.read(path/"imu.json" if path.is_dir() else path,{})
    return profile or {}


def _motion_model(calibration,motion):
    anchored=bool(motion.get("anchor_confirmed")) and "heading_deg" in motion
    mode=motion.get("mode")
    position_ok=(anchored and "pivot_xy_m" in motion and mode=="fixed") or (
        anchored and mode=="rolling" and calibration.get("observable_rolling") and
        (motion.get("stop_confirmed") or "start_velocity_mps" in motion))
    use=dict(motion)
    if not position_ok:
        use.update(mode="fixed",anchor_confirmed=True,heading_deg=motion.get("heading_deg",0.) if anchored else 0.,
                   start_xy_m=[0.,0.],pivot_xy_m=[0.,0.],stop_confirmed=False)
    use.setdefault("heading_sigma_deg",1. if anchored else .01)
    return anchored,bool(position_ok),use


def preview_state(folder,calibration,motion):
    """Motion-only preview at the latest mutually supported native MCU tick.

    Scope-window arrivals trigger a redraw, never a timestamp association.
    Use complete CSV records only. All filter predictions are recomputed from
    the same train anchor, allowing a dropped redraw without state corruption.
    """
    folder=Path(folder)
    out={"valid":False,"source":"native DRDY clock; motion only"}
    try:
        cfg=_calibration(calibration)
        survey,layout,rf=bundle(folder)
        cfg=profile_geometry(cfg,survey)
        motion=motion_geometry(motion or {},layout,survey,rf)
        if not cfg.get("observable_yaw"):
            raise ValueError("signed IMU calibration required")
        with (folder/"board-wire.bin").open("rb") as handle:
            header=handle.read(32_768)
        begin=re.search(rb"# imu_usb=1,start_us=(\d+),duration_ms=\d+\r?\n",header)
        profiles=re.findall(rb"# imu_profile=([12]),odr_hz=(\d+),accel_ng_per_lsb=(\d+),gyro_udps_per_lsb=(\d+)\r?\n",header)
        if not begin or len(profiles)!=2:
            raise ValueError("waiting for native timestamp and both scale profiles")
        origin=int(begin[1])
        sensors={str(int(s)):{"profile":dict(odr_hz=int(h),accel_ng_per_lsb=int(a),gyro_udps_per_lsb=int(w))}
                 for s,h,a,w in profiles}
        report={"imu":{"start_us":origin,"sensors":sensors}}
        raw=(folder/"imu.csv").read_bytes()
        end=raw.rfind(b"\n")
        if end<=raw.find(b"\n"):
            raise ValueError("waiting for complete IMU rows")
        samples=np.loadtxt(io.BytesIO(raw[:end+1]),dtype=np.int64,delimiter=",",skiprows=1,ndmin=2)
        support=[]
        for sid in (1,2):
            ticks=samples[samples[:,0]==sid,2]
            if len(ticks)<3:
                raise ValueError(f"waiting for sensor {sid}")
            p=cfg["sensors"][str(sid)]
            support.append(float((int(ticks[-1])-origin)%pose.U32)-max(p["gyro_delay_us"],p["accel_delay_us"]))
        end_us=math.floor(min(support))-100
        if end_us<2000:
            raise ValueError("waiting for common IMU time support")
        if abs(support[0]-support[1])>7000:
            raise ValueError("one IMU stream is stale")
        anchored,_,use=_motion_model(cfg,motion or {})
        ticks=list(range(origin+50000,origin+end_us,50000))+[origin+end_us]
        p=pose.estimate_train(samples,ticks,report,cfg,use)[-1]
        if not p["valid"]:
            raise ValueError(", ".join(p["flags"]))
        h=math.degrees(p["heading_rad"])
        change=_degrees_change(0.,h+float(use.get("heading_deg",0.)))
        out.update(valid=True,mcu_tick_us=ticks[-1],time_since_train_start_s=end_us*1e-6,
                   turn_right_deg=change,yaw_sigma_deg=p["yaw_sigma_deg"],field_anchored=anchored,
                   samples={str(sid):int(np.sum(samples[:,0]==sid)) for sid in (1,2)})
        absolute=""
        if anchored:
            out["field_heading_right_deg"]=h
            absolute=f"  ·  field heading {h:+.2f}°"
        out["display"]=f"Dual IMU  ·  {abs(change):.2f}° {'right' if change>=0 else 'left'} this train{absolute}  ·  yaw σ {p['yaw_sigma_deg']:.2f}°"
    except (OSError,ValueError,KeyError,IndexError) as exc:
        out["display"]="Dual IMU  ·  "+str(exc)
    return out


def preview_turn(folder,calibration,motion):
    return preview_state(folder,calibration,motion)["display"]


def _markers(folder,origin):
    with (Path(folder)/"scope_markers.csv").open(encoding="ascii",newline="") as handle:
        rows=[(int(r["index"]),int(r["timestamp_us"])) for r in csv.DictReader(handle)]
    times=[origin+((t-origin)%pose.U32) for _,t in rows]
    if any(j<=i for i,j in zip(times,times[1:])) or any(j[0]<=i[0] for i,j in zip(rows,rows[1:])):
        raise ValueError("Ambiguous MCU marker order.")
    return rows,times


def digital_motion(folder,calibration,motion,*,save=False):
    """Score every recorded hardware chirp marker against the native IMU clock.

    Pass calibration as a profile dict, file, or per-session calibration folder.
    An independently anchored burst may report field heading and position.
    Relative-only bursts report their internal yaw change and no position.
    """
    folder=Path(folder)
    calibration=_calibration(calibration)
    motion=motion or {}
    out={"schema":1,"source":"MCU end-of-ramp markers and native IMU DRDY timestamps",
         "rf_scope_association":"independent of IF association","heading_sign":"right positive",
         "status":"unavailable","field_anchored":False,"markers":[],"comparison":{}}
    try:
        survey,layout,rf=bundle(folder)
        calibration=profile_geometry(calibration,survey)
        motion=motion_geometry(motion,layout,survey,rf)
        samples,report=pose._read(folder)
        origin=int(report["imu"]["start_us"])
        rows,times=_markers(folder,origin)
        out["imu_counts"]={str(s):int((samples[:,0]==s).sum()) for s in (1,2)}
        if not rows:
            raise ValueError("No digital chirp markers.")
        out["recorded_markers"]=len(times)
        out["missing_marker_numbers"]=[i for i in range(rows[0][0],rows[-1][0]+1) if i not in {r[0] for r in rows}]
        if not calibration.get("observable_yaw"):
            raise ValueError("Complete both signed IMU turns to measure yaw.")
        anchored,position_ok,use=_motion_model(calibration,motion)
        runs={k:pose.estimate_train(samples,times,report,calibration,use,v) for k,v in SENSORS.items()}
        if position_ok and survey:
            for sequence in runs.values():add_landmarks(sequence,layout,survey,rf)
        for i,((number,tick),unwrapped) in enumerate(zip(rows,times)):
            record={"index":number,"timestamp_us":tick,"unwrapped_us":unwrapped,
                    "time_since_train_start_s":(unwrapped-origin)*1e-6,"estimators":{}}
            for name,sequence in runs.items():
                p=sequence[i];e={"valid":p["valid"],"flags":p["flags"]}
                if p["valid"]:
                    accumulated=math.degrees(p["heading_rad"])+float(use.get("heading_deg",0.))
                    e.update(turn_from_train_start_deg=_degrees_change(0.,accumulated),
                             yaw_sigma_deg=p["yaw_sigma_deg"])
                    if anchored:
                        e["field_heading_deg"]=math.degrees(p["heading_rad"])
                    if position_ok:
                        e.update(midpoint_m=p["midpoint_m"],tx_m=p["tx_m"],rx_m=p["rx_m"],
                                 position_sigma_m=p["position_sigma_m"],constraints=p["constraints"])
                        for field in ("horn_opening_field_m","imu_board_center_field_m","surveyed_rx_centres_field_m",
                                      "fitted_effective_tx_field_m","mount_survey_revision"):
                            if field in p:e[field]=p[field]
                record["estimators"][name]=e
            out["markers"].append(record)
        for name in SENSORS:
            ok=[r for r in out["markers"] if r["estimators"][name]["valid"]]
            if not ok:
                out["comparison"][name]={"valid_markers":0}
                continue
            first,last=ok[0],ok[-1]
            a,b=(r["estimators"][name] for r in (first,last))
            out["comparison"][name]=dict(valid_markers=len(ok),first_marker=first["index"],last_marker=last["index"],
                                        within_marker_window_turn_deg=_degrees_change(a["turn_from_train_start_deg"],b["turn_from_train_start_deg"]),
                                        train_start_to_last_marker_deg=b["turn_from_train_start_deg"],
                                        last_yaw_sigma_deg=b["yaw_sigma_deg"])
            if anchored:
                out["comparison"][name]["last_field_heading_deg"]=b["field_heading_deg"]
        fused=out["comparison"]["fused"]
        if not fused["valid_markers"]:
            raise ValueError("No marker with supported dual-IMU pose.")
        out["field_anchored"]=anchored
        out["position_available"]=bool(position_ok)
        out["status"]="anchored MCU pose" if position_ok else "anchored heading" if anchored else "within-train heading change"
        deg=fused["train_start_to_last_marker_deg"]
        move="right" if deg>=0 else "left"
        info=(f"Dual IMU  ·  {fused['valid_markers']}/{len(rows)} digital markers  ·  "
              f"{abs(deg):.2f}° {move} this train")
        if anchored:
            info+=f"  ·  heading {fused['last_field_heading_deg']:+.2f}° right-positive"
        info+=f"  ·  yaw σ {fused['last_yaw_sigma_deg']:.2f}°"
        out["display"]=info
    except (OSError,ValueError,KeyError,IndexError) as exc:
        out["display"]="Dual IMU  ·  "+str(exc)
    if save:
        store.write(folder/"digital-motion.json",out)
    return out


def check_finish(monitor,marker_index,*,heading_right_deg=None,turn_right_deg=None,midpoint_m=None):
    """Compare a held-out survey at this actual MCU marker without applying it."""
    row=next((r for r in monitor["markers"] if r["index"]==marker_index),None)
    if row is None:
        raise ValueError("Selected marker is absent.")
    out={"marker_index":marker_index,"survey":{"heading_right_deg":heading_right_deg,"turn_right_deg":turn_right_deg,
         "midpoint_m":midpoint_m},"estimators":{}}
    for name,v in row["estimators"].items():
        score={}
        if v["valid"]:
            if heading_right_deg is not None and "field_heading_deg" in v:
                score["heading_error_deg"]=_degrees_change(heading_right_deg,v["field_heading_deg"])
            if turn_right_deg is not None:
                score["turn_error_deg"]=_degrees_change(turn_right_deg,v["turn_from_train_start_deg"])
            if midpoint_m is not None and "midpoint_m" in v:
                score["position_error_m"]=float(np.linalg.norm(np.asarray(v["midpoint_m"][:2])-np.asarray(midpoint_m)[:2]))
        out["estimators"][name]=score
    for unit in ("heading_error_deg","turn_error_deg","position_error_m"):
        scores=[out["estimators"][k].get(unit) for k in SENSORS]
        if all(s is not None for s in scores):
            out["fused_minus_better_single_"+unit]=abs(scores[2])-min(abs(scores[0]),abs(scores[1]))
    return out
