"""Standalone recording and deterministic replay of timed dual-receiver range frames."""
import json
import hashlib
from pathlib import Path
import time

from . import store
from .live_range import LiveRange
from .parked_range import load_profile


def run_stream(layout,pause,cancel,display,log,*,replay_path=None,collector=None):
    replay=replay_path is not None
    if replay:
        path=Path(replay_path)
        manifest=store.read(path/"manifest.json")
        if manifest["purpose"]!="live-wall-range":raise ValueError("Choose a live range recording.")
        source=path/"calibration"/"parked-range.json"
    else:
        source=store.profile_dir(layout)/"parked-range.json"
    if not source.is_file():
        raise ValueError("A compatible parked range calibration is needed. Open Field setup, then Parked wall check.")
    profile=load_profile(source)
    if not replay:
        if profile["settings"]["layout_hash"]!=store.digest(layout):
            raise ValueError("The parked calibration belongs to a different antenna layout.")
        path=store.new_session(layout,"live-wall-range",dict(scene="live observations",waveform="triangle318",
            mode="continuous dual-receiver range history",marker_chirp_joins=False,working_range_ft=[0,20],
            frame_spacing_goal_s=1.,range_profile_id=profile["id"],probe_ratio=10))
        profile=load_profile(path/"calibration"/"parked-range.json")
    bearing_file=path/"calibration"/"live-bearing.json"
    combined_file=path/"calibration"/"combined-bearing.json"
    estimator=LiveRange(profile,bearing_file if bearing_file.is_file() else None,
                        combined_profile=combined_file if combined_file.is_file() else None)
    if not replay and estimator.experimental_bearing.available:
        rule=estimator.experimental_bearing.rule
        store.write(combined_file,rule)
        refs=store.read(path/"manifest.json").get("calibration_files",{})
        refs[combined_file.name]=hashlib.sha256(combined_file.read_bytes()).hexdigest()
        store.change_manifest(path,calibration_files=refs,experimental_bearing_profile_id=rule["id"])
    first_sample=None
    windows=0
    started=time.perf_counter()
    log(("Replay · " if replay else "Recording · ")+str(path))
    def on_window(folder):
        nonlocal first_sample,windows
        folder=Path(folder);wave=store.read(folder/"waveform.json")
        bounds=wave["scope_host_bounds_s"]
        stamp=float(bounds[1])
        if first_sample is None:first_sample=float(bounds[0])
        frame=estimator.feed(folder)
        frame.update(elapsed_s=max(0.,stamp-first_sample),replay=replay,
                     window_host_s=stamp,source_session=path.name)
        windows+=1
        if not replay:
            summary={k:frame.get(k) for k in ("elapsed_s","estimate_ft","display_range_ft","range_display_status",
                    "range_consensus","reason","windows_used","rx_valid",
                    "newest_window","range_cell_ft","window_host_s","source_session","bearing_signature",
                    "bearing_supported","bearing_profile_id","bearing_reason","bearing_interval_deg",
                    "target_forward_ft","target_right_ft","target_bearing_deg")}
            summary.update({k:v for k,v in frame.items()
                            if k.startswith("experimental_bearing_") or k=="experimental_wall_point"})
            with (path/"live-range-readings.jsonl").open("a",encoding="utf8") as output:
                output.write(json.dumps(store.jsonable(summary),allow_nan=False)+"\n")
        display(frame)
    if replay:
        found=False
        for folder in sorted((path/"slope-windows").glob("window-*")):
            if store.read(folder/"waveform.json",{}).get("status")!="complete":continue
            found=True
            while pause.is_set() and not cancel.is_set():cancel.wait(.08)
            if cancel.is_set():break
            on_window(folder)
            cancel.wait(.12)
        if not found:raise ValueError("This recording has no complete receiver windows.")
    else:
        if collector is None:
            from .live_range_capture import collect_windows as collector
        try:
            report=collector(path,cancel,pause,on_window)
            store.change_manifest(path,state="closed",finished_utc=store.stamp(),
                                  windows=windows,elapsed_s=time.perf_counter()-started)
            if report.get("stop_reason"):log(str(report["stop_reason"]))
        except Exception as err:
            store.change_manifest(path,state="partial",finished_utc=store.stamp(),windows=windows,reason=str(err))
            raise
    log(f"{'Replayed' if replay else 'Saved'} {windows} dual-receiver windows · {path.name}")
    return path


def replay_placements(layout,pause,cancel,display,log):
    """Present each real stationary acquisition in its own measurement group."""
    root=store.layout_dir(layout)
    playlist=store.read(root/"calibration"/"range-replay.json",{})
    if not playlist.get("placements"):raise ValueError("This layout has no saved field checks.")
    profile=load_profile(root/"calibration"/"parked-range.json")
    if profile["id"]!=playlist["profile_id"]:raise ValueError("The replay uses a different parked reference.")
    start=None
    for epoch,row in enumerate(playlist["placements"],1):
        folder=root/row["session"]
        if folder.resolve().parent!=root.resolve():raise ValueError("Replay session must belong to the selected layout.")
        bearing_file=folder/"calibration"/"live-bearing.json"
        combined_file=folder/"calibration"/"combined-bearing.json"
        estimator=LiveRange(profile,bearing_file if bearing_file.is_file() else None,
                            combined_profile=combined_file if combined_file.is_file() else None)
        log("Field replay · "+row["name"])
        n=0
        for window in sorted((folder/"slope-windows").glob("window-*")):
            wave=store.read(window/"waveform.json",{})
            if wave.get("condition")!="triangle318" or wave.get("status")!="complete":continue
            while pause.is_set() and not cancel.is_set():cancel.wait(.08)
            if cancel.is_set():return
            n+=1
            if wave.get("live_range"):
                frame=estimator.feed(window)
            else:
                frame=estimator.feed(window,sequence=n,epoch=epoch)
            sample=float(wave["scope_host_bounds_s"][1])
            if start is None:start=sample
            frame.update(elapsed_s=sample-start,replay=True,source_session=folder.name,placement=row["name"])
            display(frame)
            cancel.wait(.40)
