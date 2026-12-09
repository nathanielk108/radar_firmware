"""Phase-independent stationary IF block analysis for two-wire acquisition.

The simultaneous IF channels themselves must show one RF-on plateau matching
the complete finite train. Candidate ramp windows sample all offsets within
the cadence. No individual waveform receives a chirp number or pose here.
"""
import csv
import math
from pathlib import Path

import numpy as np

from .analog import traces
from .imaging import C, Waveform, db, fingerprint, mark_xyz, mount
from . import store


def _plateau(volts,dt,duration):
    size=max(4,round(.00025/dt))
    n=volts.shape[1]//size
    centers=[]
    detail=[]
    for row in volts:
        # First differences reject slow post-shutdown settling while retaining
        # the broadband change in IF activity when the cart's PLL is powered.
        blocks=row[:n*size].reshape(n,size)
        feature=np.sqrt(np.mean(np.diff(blocks,axis=1)**2,axis=1))
        guard=max(3,round(.0015/(size*dt)))
        low=float(np.median(np.r_[feature[:guard],feature[-guard:]]))
        high=float(np.quantile(feature,.9))
        mad=float(np.median(abs(feature[:guard]-low)))
        detail.append(dict(pre_activity_v=low,on_activity_v=high,qualified=False))
        if high-low < max(8*mad,.5*low):
            continue
        edges=[]
        for frac in (.35,.5,.65):
            on=feature>low+(high-low)*frac
            d=np.diff(np.r_[False,on,False].astype(int))
            runs=[(s,e) for s,e in zip(np.flatnonzero(d==1),np.flatnonzero(d==-1))
                  if s>=guard and e<=n-guard and abs((e-s)*size*dt-duration)<=max(.003,.05*duration)]
            if len(runs)!=1:
                break
            edges.append(np.array(runs[0])*size*dt)
        if len(edges)==3:
            centers.extend(edges)
            detail[-1]["qualified"]=True
    if not centers:
        raise ValueError("Neither simultaneous IF channel shows an interval matching the complete MCU recording.")
    edges=np.asarray(centers)
    if np.max(np.ptp(edges,axis=0))>max(.001,duration*.01):
        raise ValueError("Receiver activity edges disagree across channels or thresholds.")
    return np.max(edges[:,0]),np.min(edges[:,1]),detail


def _decimate(v,rate):
    # Three cascaded boxcars suppress the MHz-wide IF outside the analysis band.
    # Use a fixed number of physical seconds per filter to preserve repeatability.
    stride=max(1,int(round(rate/400000)))
    if stride==1:
        return v,rate
    out=v.astype(float)
    for _ in range(3):
        acc=np.r_[0.,np.cumsum(out)]
        out=(acc[stride:]-acc[:-stride])/stride
    return out[::stride],rate/stride


def observe_block(folder):
    path=Path(folder)
    meta=store.read(path/"capture.json")
    board=store.read(path/"session.json")
    if not meta.get("triggered") or board.get("status")!="complete" or board["scope"].get("status")!="complete":
        raise ValueError("Complete simultaneous scope and board records are required.")
    axis,volts,codes=traces(path,meta)
    dt=float(meta["analog_channels"][0]["preamble"][4])
    if dt>1.0001/4e6:
        raise ValueError("Raw IF is below 4 MSa/s.")
    wave=Waveform.from_meta(board)
    n=int(board["scope"]["chirps"])
    interval=float(board["scope"]["interval_us"])*1e-6
    with (path/"scope_markers.csv").open(newline="") as f:
        marks=list(csv.DictReader(f))
    ticks=np.array([int(r["timestamp_us"]) for r in marks],dtype=np.int64)
    if (n<4 or len(marks)!=n or [int(r["index"]) for r in marks]!=list(range(1,n+1))
        or np.any(abs((np.diff(ticks)%2**32)*1e-6-interval)>5e-6)):
        raise ValueError("Incomplete or irregular digital train.")
    duration=((int(board["imu"]["end_us"])-int(board["imu"]["start_us"]))%2**32)*1e-6
    start,end,details=_plateau(volts,dt,duration)
    ramp=wave.steps/wave.step_rate_hz
    # The RF plateau includes PLL start-up before the train. Use only the
    # central train population, excluding guard times around its measured end.
    first=max(start+.002,end-(n-1)*interval+max(.001,interval/2))
    last=end-max(.002,interval)
    if interval>5*ramp:
        # A four-chirp progressive burst can have long RF-idle gaps between
        # ramps. Keep every possible window in the observed train interior.
        # The MCU end timestamp bounds the expected *population*, never the
        # exact RF phase or a per-chirp scope sample.
        tail=((int(board["imu"]["end_us"])-int(ticks[-1]))%2**32)*1e-6
        if not 0<=tail<=interval+.005:
            raise ValueError("Last marker and MCU train end do not bracket the IF acquisition.")
        first=max(start+.001,end-tail-(n-1)*interval-ramp-.003)
        last=min(end-.001,end-tail+.003)
    if last-first<max(1.5*interval,4*ramp):
        raise ValueError("Too few guarded active windows for phase-independent range.")
    slope=wave.step_hz*wave.step_rate_hz
    ranges=np.arange(0,12.001,.05)
    blocks=[]
    # Hold statistics for chronological blocks before combining them. Marginalize
    # all possible alignments, including the quiet part of each chirp period.
    for channel,row in enumerate(volts):
        lo,hi=int(np.ceil(first/dt)),int(np.floor(last/dt))
        cut=row[lo:hi]
        rails=(codes[channel]<2)|(codes[channel]==255)
        details[channel].update(full_rail_codes=int(rails.sum()),analysis_rail_codes=int(rails[lo:hi].sum()))
        filtered,rate=_decimate(cut,1/dt)
        width=round(.85*ramp*rate)
        hop=max(1,round(.20*ramp*rate))
        win=np.hanning(width)
        fft=1<<math.ceil(math.log2(max(16*width,1024)))
        grid=np.fft.rfftfreq(fft,1/rate)*C/(2*slope)
        windows=np.lib.stride_tricks.sliding_window_view(filtered,width)[::hop]
        if len(windows)<16:
            raise ValueError("Too few usable overlapping ramp windows.")
        groups=[]
        for part in np.array_split(windows,8):
            spectra=np.fft.rfft((part-part.mean(axis=1,keepdims=True))*win,n=fft,axis=1)
            power=np.mean(abs(spectra)**2,axis=0)*(2/win.sum())**2
            groups.append(np.interp(ranges,grid,power))
        blocks.append(groups)
        details[channel].update(active_rms_v=float(np.std(cut)),
                               pre_rms_v=float(np.std(row[:int(start/dt)//2])))
    settings=meta.get("scope_settings",{})
    # Aperture duration and scope horizontal position can change. Spectral
    # statistics depend on sampling, window, sweep cadence, probes and gain.
    key=dict(scope={k:meta.get("scope",{}).get(k) for k in ("idn","resource")},dt_s=dt,interval_us=round(interval*1e6),
             wave=vars(wave),channel_settings={f"CHAN{ch}:{k}":settings.get(f"CHAN{ch}:{k}") for ch in (1,2) for k in ("COUP","PROB","RANG","OFFS")},
             input_scale=[c["preamble"][7:10] for c in meta["analog_channels"]])
    powers=np.moveaxis(np.asarray(blocks),1,0)
    valid_rx=[r["analysis_rail_codes"]==0 for r in details]
    if not any(valid_rx):
        raise ValueError("Both receiver analysis windows contain rail codes.")
    return dict(version=1,source=str(path),method="RF-on block power; unknown ramp phase",valid_rx=valid_rx,
                instrument_key=fingerprint(key),settings=key,range_m=ranges.tolist(),
                block_power=powers.tolist(),power=powers.mean(axis=0).tolist(),
                nominal_resolution_m=C/(2*wave.bandwidth_hz),window_resolution_m=C/(2*.85*wave.bandwidth_hz),
                plateau_start_s=float(start),plateau_end_s=float(end),guarded_start_s=float(first),
                guarded_end_s=float(last),rx=details,sample_rate_hz=1/dt,board_markers=n,
                associated_chirps=0,associated_poses=0)


def fit_block_background(folders,layout):
    observations=[observe_block(f) if not isinstance(f,dict) else f for f in folders]
    if len(observations)!=3 or len({o["instrument_key"] for o in observations})!=1:
        raise ValueError("Collect three compatible RF-active clear-direction blocks.")
    if any(o["board_markers"]!=64 for o in observations):
        raise ValueError("Each background view requires a complete 64-marker train.")
    if any(not all(o.get("valid_rx",[True,True])) for o in observations):
        raise ValueError("A background receiver window is clipped.")
    fit=np.concatenate([np.asarray(o["block_power"]) for o in observations[:2]])
    floor=np.maximum(np.mean(fit,axis=0),1e-25)
    axis=np.asarray(observations[0]["range_m"])
    valid=(axis>=1.5)&(axis<=10)
    ratio=np.max((fit/floor)[...,valid],axis=2)
    # Prespecified 3 dB minimum excess on top of the maximum empty-block
    # excursion. Avoid reporting random fluctuations of a broadband floor.
    threshold=np.maximum(2.,ratio.max(axis=0))
    held=np.asarray(observations[2]["block_power"])
    violations=np.sum(np.max((held/floor)[...,valid],axis=2)>threshold,axis=0)
    return dict(version=1,layout_hash=store.digest(layout),instrument_key=observations[0]["instrument_key"],
        sources=[o["source"] for o in observations],range_m=axis.tolist(),floor=floor.tolist(),
        empty_peak_views=[dict(instrument_key=o["instrument_key"],power=o["power"],source=o["source"]) for o in observations],
        threshold_ratio=threshold.tolist(),heldout_exceedances_of_8=violations.tolist(),
        usable_rx=(violations<=1).tolist(),coherent_subtraction=False)


def apply_block(background,observation,model=None):
    o=observation
    powers=np.asarray(o["power"])
    valid=np.asarray(o.get("valid_rx",[True,True]),bool)
    axis=np.asarray(o["range_m"])
    if not background:
        return dict(range_m=axis,range_power=np.where(valid[:,None],powers,np.nan),raw_range_power=powers,
                    valid_rx=valid.tolist(),mode="RF-on block · apparent half-path range",supported=False)
    if o["instrument_key"]!=background["instrument_key"]:
        raise ValueError("Block interval, acquisition settings or waveform differ from the background.")
    if model and model.get("background_id")!=fingerprint(background):
        raise ValueError("Stored range fit uses another block background.")
    floor=np.asarray(background["floor"])
    excess=powers/np.maximum(floor,1e-25)
    qualified=valid & np.array(model.get("range_valid",[False,False]) if model else [False,False])
    offsets=model["half_path_correction_m"] if model else [0.,0.]
    corrected_axis=[axis-offset if ok else axis for offset,ok in zip(offsets,qualified)]
    threshold=np.asarray(background["threshold_ratio"])[:,None]*floor
    # Power excess is a derived display statistic. Preserve signed voltages,
    # raw spectral power and the frozen decision rule independently.
    corrected=np.maximum(powers-floor,0.)
    return dict(range_m=axis,range_power=np.where(valid[:,None],corrected,np.nan),raw_range_power=powers,
                excess_db=np.where(valid[:,None],db(excess),np.nan),
                range_floor=floor,corrected_threshold=np.maximum(threshold-floor,0.),valid_rx=valid.tolist(),
                calibrated_rx=qualified.tolist(),
                threshold=np.asarray(background["threshold_ratio"])[:,None]*floor,
                mode="RF-on block · phase-independent power",supported=bool(qualified.any()),
                calibrated_half_path_m=np.asarray(corrected_axis),half_path_correction_m=None if not model else model.get("half_path_correction_m"))


def _measurement(mark,obs,bg,layout,offset):
    tx,rx=mount(layout)
    xyz=mark_xyz(mark)
    paths=(np.linalg.norm(xyz-tx)+np.linalg.norm(xyz-rx,axis=1))/2
    bounds=mark.get("distance_interval_m",[mark["distance_m"],mark["distance_m"]])
    if len(bounds)!=2 or not 0<bounds[0]<=bounds[1]:
        raise ValueError("Distance interval must have increasing positive bounds.")
    endpoints=np.asarray([mark_xyz(dict(mark,distance_m=d)) for d in bounds])
    paths_at_bounds=(np.linalg.norm(endpoints-tx,axis=1)[:,None]+
                     np.linalg.norm(endpoints[:,None]-rx,axis=2))/2
    result=apply_block(bg,obs)
    axis=result["range_m"]
    from .novel_peaks import analyze
    matching=analyze(obs,bg,bg["empty_peak_views"]) if bg.get("empty_peak_views") else None
    rows=[]
    for ch in range(2):
        expected=np.sort(paths_at_bounds[:,ch])+offset[ch]
        contrast=result["excess_db"][ch]
        # Select resolved raw peaks absent from all empty views before using
        # survey coordinates. Descriptive subthreshold bumps remain in the UI.
        novel=[] if matching is None else matching["channels"][ch]["peaks"]
        peaks=np.asarray([int(np.argmin(abs(axis-p["apparent_m"]))) for p in novel
                          if p["kind"]=="raw" and p["no_empty_peak_one_cell"] and p["above_threshold"]
                          and 1.5<=p["apparent_m"]<=10],dtype=int)
        margin=min(1.25,1.5*obs["window_resolution_m"]) if bounds[0]==bounds[1] else 0.
        peaks=peaks[(axis[peaks]>=expected[0]-margin)&(axis[peaks]<=expected[1]+margin)]
        best=int(peaks[np.argmax(contrast[peaks])]) if len(peaks) else None
        rows.append(dict(detected=best is not None and bool(bg["usable_rx"][ch]) and result["valid_rx"][ch],expected_half_path_m=float(paths[ch]),
                         expected_half_path_interval_m=np.sort(paths_at_bounds[:,ch]).tolist(),
                         observed_m=None if best is None else float(axis[best]),excess_db=None if best is None else float(contrast[best])))
    return rows


def fit_block_ranges(background,marks,layout,geometry_prior=None):
    if len(marks)!=6 or background["layout_hash"]!=store.digest(layout):
        raise ValueError("Require six fitting placements in the same layout.")
    geometry=dict(layout,**(geometry_prior or {}))
    rows=[_measurement(m,observe_block(m["folder"]),background,geometry,[0.,0.]) for m in marks]
    valid=[all(row[ch]["detected"] for row in rows) for ch in range(2)]
    correction=[]
    for ch in range(2):
        if not valid[ch]:
            correction.append(0.)
            continue
        bounds=np.sort([row[ch]["observed_m"]-p for row in rows for p in row[ch]["expected_half_path_interval_m"]])
        # L1 distance to the measured intervals is minimized across the middle
        # pair of sorted endpoints. Retain the smallest supported correction.
        correction.append(float(np.clip(0.,bounds[len(rows)-1],bounds[len(rows)])))
    model=dict(layout_hash=store.digest(layout),background_id=fingerprint(background),
               fit_xyz=[mark_xyz(m).tolist() for m in marks],fitting=rows,fit_valid=valid,
               half_path_correction_m=correction,range_valid=[False,False],phase_valid=False)
    if geometry_prior:model["mechanical_prior"]=geometry_prior
    model["frozen_id"]=fingerprint(model)
    return model


def check_block_ranges(model,background,heldout,layout):
    if (len(heldout)!=2 or fingerprint({k:v for k,v in model.items() if k!="frozen_id"})!=model["frozen_id"]
        or model["layout_hash"]!=store.digest(layout) or model["background_id"]!=fingerprint(background)):
        raise ValueError("Use the frozen block fit and its matching two held-out placements.")
    if any(np.min(np.linalg.norm(np.asarray(model["fit_xyz"])-mark_xyz(m),axis=1))<.025 for m in heldout):
        raise ValueError("Held-out block check overlaps fitting mark.")
    geometry=dict(layout,**model.get("mechanical_prior",{}))
    rows=[_measurement(m,observe_block(m["folder"]),background,geometry,model["half_path_correction_m"]) for m in heldout]
    valid=[]
    for ch in range(2):
        offset=model["half_path_correction_m"][ch]
        valid.append(model["fit_valid"][ch] and all(row[ch]["detected"] and
            row[ch]["expected_half_path_interval_m"][0]-.5<=row[ch]["observed_m"]-offset<=row[ch]["expected_half_path_interval_m"][1]+.5
            for row in rows))
    return dict(model,checks=rows,range_valid=valid)


def process_stage(layout,stage,folder,distance_m,height_m):
    """Register the actual complete stationary block on the same outdoor plan."""
    path=Path(folder)
    target=store.profile_dir(layout)
    obs=observe_block(path)
    if obs["board_markers"]!=64:
        raise ValueError("Stationary block requires 64 board chirps.")
    state=store.read(store.evidence_dir(layout),{"records":{}})
    records=state["records"]
    key=stage["key"]
    if key in records and Path(records[key]["folder"])!=path:
        raise ValueError("Stage already has a committed recording.")
    rec=dict(folder=str(path),distance_m=distance_m,height_m=height_m,bearing_deg=stage.get("bearing_deg",0),
             block_only=True,board_markers=64,associated_chirps=0)
    records[key]=rec
    store.write(path/"block-observation.json",obs)
    if key=="bg3":
        bg=fit_block_background([records[k]["folder"] for k in ("bg1","bg2","bg3")],layout)
        store.write(target/"block-background.json",bg)
    elif key=="rf":
        from .mount_survey import bundle,fit_mount
        bg=store.read(target/"block-background.json")
        survey,_,_=bundle(path)
        prior=fit_mount(layout,survey)
        model=fit_block_ranges(bg,[records[k] for k in ("cn","cf","ln","lf","rn","rf")],layout,prior)
        repeat=records["repeat"]
        model["restart_observation"]=_measurement(repeat,observe_block(repeat["folder"]),bg,dict(layout,**prior),model["half_path_correction_m"])
        model["frozen_id"]=fingerprint({k:v for k,v in model.items() if k!="frozen_id"})
        store.write(target/"block-fit-frozen.json",model)
    elif key=="checkR":
        model=check_block_ranges(store.read(target/"block-fit-frozen.json"),store.read(target/"block-background.json"),
                                 [records[k] for k in ("checkL","checkR")],layout)
        store.write(target/"block-receiver.json",model)
    state["layout_hash"]=store.digest(layout)
    store.write(store.evidence_dir(layout),state)
    return True


def live_view(layout,folder,session_calibration_dir):
    """Display a real, unregistered range strip while both maps stay unknown."""
    try:
        o=observe_block(folder)
    except (OSError,KeyError,ValueError):
        return None
    profiles=Path(session_calibration_dir)
    bg=store.read(profiles/"block-background.json",{})
    model=store.read(profiles/"block-receiver.json",{})
    compatible=bool(bg and bg.get("layout_hash")==store.digest(layout) and bg.get("instrument_key")==o["instrument_key"])
    if compatible and model and model.get("background_id")!=fingerprint(bg):
        model={}
    result=apply_block(bg if compatible else None,o,model if compatible else None)
    peak_matches=None
    refs_meta=bg.get("empty_peak_views",[]) if compatible else []
    if not refs_meta:
        # A parked comparison may have its own same-setting control records,
        # without a calibrated floor or thresholds for that receiver span.
        protocol=store.read(Path(folder).parent/"protocol.json",{})
        for names in protocol.get("reference_folders",{}).values():
            records=[store.read(Path(name)/"block-observation.json",{}) for name in names]
            if len(records)>=2 and all(r.get("instrument_key")==o["instrument_key"] and
                    r.get("range_m")==o["range_m"] and all(r.get("valid_rx",[True,True])) for r in records):
                refs_meta=records
                break
    if len(refs_meta)>=2:
        from .novel_peaks import analyze
        from .residual_peaks import describe
        refs=np.asarray([r["power"] for r in refs_meta])
        reference=bg if compatible else dict(instrument_key=o["instrument_key"],floor=np.maximum(refs.mean(axis=0),1e-25))
        peak_matches=analyze(o,reference,refs_meta)
        peak_matches["reference_count"]=len(refs_meta)
        target=np.asarray(o["power"])
        signed=np.full_like(target,np.nan)
        for ch,row in enumerate(peak_matches["channels"]):
            if row["valid"]:
                signed[ch],extra=describe(o["range_m"],target[ch],refs[:,ch],o["window_resolution_m"])
                row["peaks"].extend(extra)
        result["residual_power_v2"]=signed
        if not compatible:
            result["excess_db"]=np.where(np.asarray(result["valid_rx"])[:,None],db(target/reference["floor"]),np.nan)
    from .range_limit import OPERATING_RANGE_M, contains, displayed_comparison
    qualified=result.get("calibrated_rx",[False,False])
    offsets=[float(v) if ok else 0. for v,ok in zip(result.get("half_path_correction_m") or [0.,0.],qualified)]
    peak_matches=displayed_comparison(peak_matches,offsets)
    candidates=[[],[]] if peak_matches is None else [
        [p for p in ch["peaks"] if p["no_empty_peak_one_cell"]] for ch in peak_matches["channels"]]
    # Independently calibrated receiver axes can have different offsets.
    # Resample all raw and derived display power on one metric axis only after
    # all full-spectrum peak and empty-control comparisons are complete.
    axis=result["range_m"]
    view=axis[contains(axis)]
    if axis[-1]>OPERATING_RANGE_M and view[-1]<OPERATING_RANGE_M:
        view=np.append(view,OPERATING_RANGE_M)
    for key in ("raw_range_power","threshold","range_floor","range_power","corrected_threshold","excess_db","residual_power_v2"):
        if key in result:
            result[key]=np.stack([np.interp(view,axis-off,row,left=np.nan,right=np.nan)
                                  for row,off in zip(result[key],offsets)])
    result["range_m"]=view
    if "calibrated_half_path_m" in result:
        result["calibrated_half_path_m"]=np.tile(view,(2,1))
    condition=("held-out range fit" if result["supported"] else "matched power floor" if compatible else "matched experimental empty records" if peak_matches
               else "uncalibrated cadence / settings" if bg else "no matched power floor")
    x,y=np.arange(-6,6.01,.08),np.arange(-1,OPERATING_RANGE_M+.001,.08)
    unknown=np.full((len(y),len(x)),np.nan)
    bearings=np.arange(-60.,61.)
    return dict(result,x_m=x,y_m=y,bearing_deg=bearings,forward=np.full((len(result["range_m"]),len(bearings)),np.nan),
                power=unknown,latest=unknown.copy(),raw=unknown.copy(),latest_raw=unknown.copy(),
                detected=np.zeros(unknown.shape,bool),ambiguous=np.zeros(unknown.shape,bool),
                coverage=np.zeros_like(unknown),weight=np.zeros_like(unknown),latest_weight=np.zeros_like(unknown),
                range_threshold=result.get("threshold"),threshold=unknown.copy(),latest_threshold=unknown.copy(),age_s=unknown.copy(),
                track=np.empty((0,14)),nominal_resolution_m=o["nominal_resolution_m"],measured_width_m=None,
                window_resolution_m=o["window_resolution_m"],mode=f"Block range · {condition} · no chirp poses",
                block_only=True,operating_range_m=OPERATING_RANGE_M,peak_comparison=peak_matches,novel_range_candidates=candidates,
                board_chirps=o["board_markers"],chirps=0,time_s=0.,pixel_m=.08,pass_id=None,
                calibration_id=model.get("frozen_id") if compatible else None,source=o["source"])


def center_report(layout,background,empty,near,repeat,distance_m):
    """Numerical pilot readout at the operator's approximate centre placement."""
    observations=[observe_block(p) for p in (empty,near,repeat)]
    axis=np.asarray(observations[0]["range_m"])
    i=int(np.argmin(abs(axis-distance_m)))
    region=(axis>=1.5)&(axis<=10)
    reference=np.array(observations[0]["power"])
    rows=[]
    for name,obs in zip(("clear view 1","near centre","near centre after PLL restart"),observations):
        power=np.asarray(obs["power"])
        relative=db(power/reference)
        floor_excess=db(power/np.asarray(background["floor"]))
        rows.append(dict(placement=name,source=obs["source"],board_chirps=obs["board_markers"],associated_chirps=0,
                         plateau_ms=[obs["plateau_start_s"]*1000,obs["plateau_end_s"]*1000],
                         active_rms_v=[r["active_rms_v"] for r in obs["rx"]],
                         at_mark_db_re_1v2=db(power[:,i]).tolist(), change_from_clear1_db=relative[:,i].tolist(),
                         change_from_fitted_floor_db=floor_excess[:,i].tolist(),
                         max_excess_above_floor_db=np.max(floor_excess[:,region],axis=1).tolist()))
    return dict(layout=store.digest(layout),method=observations[0]["method"],
                distance_ft_approx=distance_m/.3048,tape_uncertainty_m=None,range_bin_m=float(axis[i]),
                expected_beat_hz=2*distance_m*observations[0]["settings"]["wave"]["step_hz"]*observations[0]["settings"]["wave"]["step_rate_hz"]/C,
                heldout_exceedances_of_8=background["heldout_exceedances_of_8"],
                frozen_threshold_db=db(background["threshold_ratio"]).tolist(),observations=rows,
                range_qualified=False,bearing_qualified=False,
                interpretation="Broad channel power changes without a qualified reflector peak. No measured per-chirp range, phase, pose, or bearing assignment.")
