"""Session reconstruction shared by live acquisition and deterministic replay."""
from __future__ import annotations

import csv
import math
from pathlib import Path
import time

import numpy as np

from . import store
from .imaging import Analyzer, Background, FieldMapper, Waveform
from .pose import estimate_burst


def analyzer_from(folder, data):
    t=data["time_s"]
    return Analyzer(Waveform.from_meta(store.read(folder/"session.json")),float(t[0]),
                    round(float(np.median(np.diff(t))),15),len(t),
                    guarded=bool(store.read(folder/"capture.json").get("analog_channels")))


def fixture():
    """Write the source records once, including independent surveyed poses."""
    from .sim_imaging import demo_profiles,demo_pose
    from .imaging import synthetic_trace
    a,layout,bg,cal=demo_profiles()
    folder=store.new_session(layout,"replay-fixture",{"positions":64,"interval_us":50000},True)
    bg.save(folder/"calibration"/"background.npz")
    store.write(folder/"calibration"/"receiver.json",cal)
    # Quantized paired scope records are replayed through the same integrity
    # checks used for an acquisition. The cube is regenerated from the bytes.
    rng=np.random.default_rng(48961)
    wave=dict(start_hz=a.wave.start_hz,step_hz=a.wave.step_hz,steps=a.wave.steps,
              step_rate_hz=a.wave.step_rate_hz,marker="last_step_fall")
    epoch=2**32-400000
    for b in range(8):
        p=folder/f"burst-{b+1:04d}"
        (p/"segments").mkdir(parents=True)
        begin=epoch+400000*b
        markers=[begin+12000+i*50000 for i in range(8)]
        board=dict(status="complete",scope=dict(wave,chirps=8,interval_us=50000),
                   imu=dict(start_us=begin%2**32,sensors={str(s):{"profile":{"odr_hz":hz,
                   "accel_ng_per_lsb":61000,"gyro_udps_per_lsb":8750}} for s,hz in [(1,833),(2,800)]}))
        store.write(p/"session.json",board)
        with (p/"imu.csv").open("w",newline="") as f:
            w=csv.writer(f); w.writerow("sensor_id sequence timestamp_us ax ay az gx gy gz".split())
            for s,hz in ((1,833),(2,800)):
                for i,t in enumerate(np.arange(begin,markers[-1]+5000,1e6/hz)):
                    w.writerow([s,i,int(t)%2**32,0,0,16393,0,0,-1451])
        with (p/"scope_markers.csv").open("w",newline="") as f:
            w=csv.writer(f); w.writerow(["index","timestamp_us"])
            w.writerows((i+1,t%2**32) for i,t in enumerate(markers))
        poses=[]
        for j in range(8):
            index=b*8+j
            pose=demo_pose(np.deg2rad(-20+40*index/63),layout,radius=.72)
            v=synthetic_trace(a,pose,[(-1.15,3.46,0.,.095),(2.,5.48,0.,.12)],rng)
            poses.append(pose)
            seg={"index":j+1,"tag_s":j*.05,"channels":[]}
            for ch in (0,1):
                name=f"{j+1:03d}-ch{ch+1}.bin"
                # Subtract the fixture's known virtual instrument offset.
                y0=0.
                dy=.002
                raw=np.clip(np.rint((v[ch]-y0)/dy+128),0,255).astype("uint8")
                (p/"segments"/name).write_bytes(raw.tobytes())
                seg["channels"].append(dict(file=name,preamble=[0,0,a.n_samples,1,a.dt_s,a.t0_s,0,dy,y0,128]))
            store.write(p/"segments"/f"{j+1:03d}.json",seg)
        store.write(p/"surveyed-poses.json",poses)
        store.write(p/"capture.json",dict(mode="fixture",requested=8,interval_us=50000,accepted=8,
                                        external_trigger_event=True,status="complete"))
        store.add_burst(folder,p,pass_id="simulated-turn",time_s=b*.4,accepted=8,
                        source="synthetic",independent_anchor=True)
    store.change_manifest(folder,state="complete")
    return folder


def raw_preview(folder):
    meta=store.read(folder/"capture.json")
    axes=[]
    for ch in meta.get("analog_channels",[]):
        pre=ch["preamble"]
        path=folder/ch["file"]
        raw=np.memmap(path,dtype="uint8",mode="r")
        # Preserve min/max spikes during display decimation.
        width=max(1,len(raw)//900)
        cut=len(raw)//width*width
        blocks=raw[:cut].reshape(-1,width)
        volts=np.column_stack((blocks.min(axis=1),blocks.max(axis=1))).astype(float)
        volts=(volts-pre[9])*pre[7]+pre[8]
        t=(pre[5]+(np.arange(len(volts))*width-pre[6])*pre[4])*1e3
        axes.append((t,volts))
    return axes


def acquisition_key(meta,board):
    settings=meta.get("scope_settings",meta.get("settings",{}))
    keys=("CHAN1:PROB","CHAN2:PROB","CHAN1:OFFS","CHAN2:OFFS","CHAN1:RANG","CHAN2:RANG",
          "CHAN1:COUP","CHAN2:COUP","TRIG:EDGE:SOUR","TRIG:EDGE:COUP")
    return dict(instrument=meta.get("scope",{}),receiver={k:settings.get(k) for k in keys},
                waveform={k:board["scope"].get(k) for k in ("start_hz","steps","step_hz","step_rate_hz","marker")},
                mode=meta.get("mode"))


class Reconstruction:
    def __init__(self,session,prior=None,channels=(0,1),save_poses=False):
        self.session=Path(session)
        self.manifest=store.read(self.session/"manifest.json")
        self.layout=store.read(self.session/"layout.json")
        self.cal_dir=self.session/"calibration"
        self.mapper=prior
        self.channels=channels
        self.save_poses=save_poses
        self.summary=[]
        self.preview=[]

    def process(self,folder,rec,fault=None):
        from .capture import rebuild_waveforms
        folder=Path(folder)
        meta=store.read(folder/"capture.json")
        if not meta.get("accepted",0):
            self.preview=raw_preview(folder)
            raise ValueError(meta.get("reason",meta.get("status","Raw only")))
        if fault=="disconnect":
            raise ConnectionError("Replay USB disconnect. Burst withheld. Await a fresh field reference.")
        board=store.read(folder/"session.json")
        drops={}
        if fault=="marker": drops["drop_marker"]=2
        if fault=="segment": drops["drop_segment"]=2
        if fault=="imu":
            start=board["imu"]["start_us"]
            drops["interrupt_imu"]=(1,start,start+20_000_000)
        data=rebuild_waveforms(folder,**drops)
        if not len(data["volts"]):
            raise ValueError("No paired chirps survived replay validation.")
        a=analyzer_from(folder,data)
        synthetic=self.manifest.get("synthetic",False)
        recorded=self.cal_dir/"instrument.json"
        key=acquisition_key(meta,board)
        if recorded.exists() and store.read(recorded)!=key:
            raise ValueError("Instrument, waveform or channel settings differ from the saved calibration.")
        if self.mapper is None:
            bg=Background.load(self.cal_dir/"background.npz",None if synthetic else store.digest(self.layout)) if (self.cal_dir/"background.npz").exists() else None
            cal=store.read(self.cal_dir/"receiver.json",{})
            self.mapper=FieldMapper(a,self.layout,bg,cal,self.channels)
        elif self.mapper.analyzer.signature!=a.signature:
            raise ValueError("Scope time grid or RF waveform changed within this map.")
        if synthetic:
            refs=store.read(folder/"surveyed-poses.json")
            poses=[refs[int(i)-1] for i in data["marker_index"]]
        else:
            motion=store.read(folder/"motion.json",dict(mode="rolling",anchor_confirmed=False))
            ticks=data["marker_us"]+int(round(a.effective_time_s*1e6))
            poses=estimate_burst(folder,ticks,store.read(self.cal_dir/"imu.json",{}),motion)
            # Limit cross-chirp phase by independently observed signal timing.
            sigma_s=float(meta.get("analog_timing",{}).get("gate_uncertainty_s",0.))
            for pose in poses:
                timing_path=20.*a.wave.step_hz*a.wave.step_rate_hz/a.center_hz*sigma_s
                pose["path_sigma_m"]=math.hypot(pose.get("path_sigma_m",1000.),timing_path)
                if "path_change_sigma_m" in pose:
                    pose["path_change_sigma_m"]=math.hypot(pose["path_change_sigma_m"],timing_path)
            if self.save_poses and not drops:
                store.write(folder/"poses.json",dict(effective_offset_s=a.effective_time_s,
                            original_marker_us=data["marker_us"],poses=poses))
        for v,pose,delta in zip(data["volts"],poses,data["segment_s"]-data["segment_s"][0]):
            self.mapper.add(v,pose,rec["pass_id"],str(folder),float(rec["time_s"])+float(delta))
        self.summary.append(dict(burst=folder.name,accepted=len(poses),
                                 anchored=sum(bool(p.get("valid")) for p in poses),
                                 rejected=meta["requested"]-len(poses)))
        return self.mapper.snapshot()


def replay(path, callback=None, faults=None, cancel=None, channels=(0,1)):
    path=Path(path)
    rec=Reconstruction(path,channels=channels)
    manifest=rec.manifest
    if store.digest(rec.layout)!=manifest["layout_hash"]:
        raise ValueError("Saved layout checksum mismatch.")
    import hashlib
    for name,h in manifest.get("calibration_files",{}).items():
        if hashlib.sha256((rec.cal_dir/name).read_bytes()).hexdigest()!=h:
            raise ValueError(f"Saved calibration checksum mismatch: {name}")
    events=[]
    snapshot=None
    lost=False
    for i,row in enumerate(manifest["bursts"]):
        if cancel is not None and cancel.is_set():
            break
        fault=(faults or {}).get(i)
        burst=path/row["folder"]
        meta=store.read(burst/"capture.json",{})
        if meta.get("mode")=="continuous two-wire IF" and not fault:
            for k,w in enumerate(meta.get("windows",[]),1):
                if cancel is not None and cancel.is_set():break
                event=dict(burst=i+1,status="raw IF window",window_folder=w["folder"],
                           reason=f"Window {k} · independent scope record")
                events.append(event)
                if callback:callback(snapshot,event,raw_preview(burst/w["folder"]))
            continue
        if lost and not row.get("independent_anchor"):
            events.append({"burst":i+1,"status":"waiting for field re-anchor"})
            continue
        try:
            snapshot=rec.process(path/row["folder"],row,fault)
            lost=False
            events.append({"burst":i+1,"status":"accepted","chirps":snapshot["chirps"]})
        except (OSError,ValueError,RuntimeError,KeyError) as e:
            lost|=isinstance(e,ConnectionError)
            fallback=None
            if not fault and not row.get("accepted") and not manifest.get("synthetic"):
                from .block_range import live_view
                fallback=live_view(rec.layout,path/row["folder"],rec.cal_dir)
            if fallback is not None:
                snapshot=overlay_block(snapshot,fallback)
                events.append({"burst":i+1,"status":"range block","reason":fallback["mode"]})
            else:
                events.append({"burst":i+1,"status":"rejected","reason":str(e)})
        if callback:
            callback(snapshot,events[-1],rec.preview)
    return snapshot,events


def overlay_block(previous,block):
    if previous is None or not np.isfinite(previous["power"]).any():
        return block
    merged=dict(previous)
    for key in ("range_m","range_power","raw_range_power","range_threshold","forward","mode","block_only",
                "corrected_threshold","range_floor","valid_rx","calibrated_rx","calibrated_half_path_m","peak_comparison",
                "novel_range_candidates","operating_range_m","source","residual_power_v2","excess_db"):
        if key in block:merged[key]=block[key]
        elif key in ("calibrated_rx","calibrated_half_path_m","corrected_threshold","range_floor","residual_power_v2","excess_db"):
            merged.pop(key,None)
    for key in tuple(merged):
        if key.startswith("if_") or key=="window_only":merged.pop(key)
    merged["mode"]=block["mode"]+" · prior field geometry retained"
    return merged
