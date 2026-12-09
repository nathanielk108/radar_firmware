"""Continuously acquire independent parked triangle windows for range-only replay."""
import json
import math
import os
from pathlib import Path
import shutil
import threading
import time

from . import store
from .parked_capture import PROGRAMS, SPAN, acquire, bench_rig, set_rf_ready
from .range_limit import OPERATING_RANGE_M


def collect_windows(session,cancel,pause,on_window,*,max_windows=None,interval_s=1.,
                    reserve_bytes=256*1024*1024):
    """Publish each committed Path in order on a separate processing thread.

    Saved BYTE traces and both WAV:PRE records reproduce signed IF without
    keeping a redundant floating-point cache. The journal points to each
    completed window even if analysis fails. Re-arming is at a stationary
    window boundary; a pause starts a new four-window epoch on resume.
    """
    session=Path(session)
    if (not math.isfinite(interval_s) or interval_s<=0 or reserve_bytes<0 or
            max_windows is not None and (max_windows<1 or int(max_windows)!=max_windows)):
        raise ValueError("Supply a positive interval and window count.")
    layout=store.read(session/"layout.json")
    manifest=store.read(session/"manifest.json")
    if (manifest.get("synthetic") or manifest.get("layout_hash")!=store.digest(layout) or
            layout.get("channel_map")!=["CH1 J14B right","CH2 J14A left"]):
        raise ValueError("This capture requires a physical session with the recorded right and left receivers.")
    from .parked_range import load_profile
    profile=load_profile(session/"calibration"/"parked-range.json")
    if profile["settings"]["layout_hash"]!=manifest["layout_hash"]:
        raise ValueError("Saved parked calibration uses a different cart layout.")
    expected=profile["settings"]["program"]
    root=session/"slope-windows"
    root.mkdir(exist_ok=False)
    started=time.perf_counter()
    report=dict(schema=1,mode="live triangle range",started_utc=store.stamp(),status="opening",
                sequence_field="capture_sequence",epoch_field="continuity_epoch",scope_window_s=SPAN,
                requested_interval_s=float(interval_s),completed_windows=0,notified_windows=0,
                raw_bytes=0,raw_encoding="BYTE codes with independent scope preambles",
                storage_reserve_bytes=reserve_bytes,operating_range_m=OPERATING_RANGE_M,
                marker_association=False,imu_observed=False,bearing_observed=False,profile_id=profile["id"])
    dest=root/"live-capture.json"
    store.write(dest,report)
    condition=threading.Condition()
    finished=False
    callback_error=[]
    def publish():
        index=1
        try:
            while True:
                with condition:
                    condition.wait_for(lambda: finished or index<=report["completed_windows"])
                    if index>report["completed_windows"]:return
                if on_window is not None:
                    on_window(root/f"window-{index:06d}")
                report["notified_windows"]=index
                index+=1
        except BaseException as error:
            callback_error.append(error)
    worker=threading.Thread(target=publish,name="saved radar range windows",daemon=False)
    worker.start()
    try:
        if cancel.is_set():
            report.update(status="stopped",stop_reason="Operator stopped before acquisition")
            return report
        with (root/"board-dialogue.jsonl").open("x",encoding="utf8") as log, \
             (root/"live-windows.jsonl").open("x",encoding="utf8") as journal, \
             bench_rig(log,report,enable_on_open=False) as (board,rig):
            if rig.identity["idn"]!=profile["settings"]["scope"] or any(
                    rig.actual.get(k)!=v for k,v in profile["settings"]["vertical"].items()):
                raise ValueError("Scope identity or channel settings differ from the parked calibration.")
            report["status"]="acquiring"
            store.write(dest,report)
            epoch=1
            in_epoch=0
            due=time.perf_counter()
            next_bytes=max(1_000_000,round(2*SPAN*profile["settings"]["sample_rate_hz"])+131072)
            while not cancel.is_set():
                if callback_error:raise callback_error[0]
                if pause.is_set():
                    if report["rf_ready"]["ready"]:
                        report["rf_ready"]=set_rf_ready(board,False)
                    report.update(status="paused",pause_count=report.get("pause_count",0)+1,
                                  last_pause_utc=store.stamp())
                    store.write(dest,report)
                    while pause.is_set() and not cancel.wait(.05):
                        if callback_error:raise callback_error[0]
                    epoch+=1
                    in_epoch=0
                    due=time.perf_counter()
                    if not cancel.is_set():
                        report["status"]="acquiring"
                    continue
                wait_s=due-time.perf_counter()
                if wait_s>0:
                    cancel.wait(min(.05,wait_s))
                    continue
                if shutil.disk_usage(root).free<reserve_bytes+next_bytes:
                    report.update(status="stopped",stop_reason="Storage reserve reached before arming.")
                    break
                if not report["rf_ready"]["ready"]:
                    report["rf_ready"]=set_rf_ready(board,True)
                    if cancel.is_set() or pause.is_set():continue
                index=report["completed_windows"]+1
                row=dict(window=f"window-{index:06d}",condition="triangle318",repeat=1+in_epoch%4,
                         command=PROGRAMS["triangle318"],capture_sequence=index,continuity_epoch=epoch,
                         live_range=True,scene_stationary=None)
                t0=time.perf_counter()
                wf=acquire(board,rig,root,row,save_volts=False,cancel=cancel,expected_program=expected)
                p=root/row["window"]
                raw_bytes=sum((p/f"analog-ch{i}.bin").stat().st_size for i in (1,2))
                meta=store.read(p/"capture.json")
                event=dict(folder=row["window"],capture_sequence=index,continuity_epoch=epoch,repeat=row["repeat"],
                           first_sample_host_bounds_s=meta["first_sample_host_bounds_s"],
                           last_sample_host_bounds_s=meta["last_sample_host_bounds_s"],
                           scope_host_bounds_s=wf["scope_host_bounds_s"],raw_ready_host_s=meta["raw_ready_host_s"],
                           clip_or_hole_samples=wf["clip_or_hole_samples"],valid_rx=wf["valid_rx"],
                           sample_rate_hz=wf["sample_rate_hz"],points_per_rx=wf["points_per_rx"],
                           scope_settings_file="capture.json",waveform_file="waveform.json",raw_bytes=raw_bytes)
                journal.write(json.dumps(event)+"\n")
                journal.flush()
                os.fsync(journal.fileno())
                with condition:
                    report.update(completed_windows=index,raw_bytes=report["raw_bytes"]+raw_bytes,
                                  last_window=event,measured_raw_gb_per_hour_at_requested_cadence=raw_bytes*3600/(interval_s*1e9))
                    condition.notify()
                in_epoch+=1
                if max_windows is not None and index>=max_windows:
                    report.update(status="complete",stop_reason="Requested window count reached")
                    break
                due=t0+interval_s
            if cancel.is_set():
                report.update(status="stopped",stop_reason="Operator stopped acquisition")
    except InterruptedError as error:
        if not cancel.is_set():
            report.update(status="partial",stop_reason=str(error))
            raise
        report.update(status="stopped",stop_reason="Operator stopped acquisition")
    except BaseException as error:
        report.update(status="partial",stop_reason=str(error) or type(error).__name__)
        raise
    finally:
        with condition:
            finished=True
            condition.notify()
        worker.join()
        if callback_error:
            report.update(status="partial",stop_reason=f"Range processing stopped: {callback_error[0]}")
        report.update(finished_utc=store.stamp(),elapsed_s=time.perf_counter()-started)
        store.write(dest,report)
    if callback_error:raise callback_error[0]
    return report
