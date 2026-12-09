"""Parked dual-receiver acquisition and the operator's reusable empty references."""
from pathlib import Path
import hashlib
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk
import numpy as np

from . import store
from .parked_capture import collect
from .units import length
from .imaging import C
from .target_coordinates import from_polar,coordinate_text,angle_text


def open_parked(app):
    win=tk.Toplevel(app.root)
    win.title("Parked wall check")
    box=ttk.Frame(win,padding=16);box.pack(fill="both",expand=True)
    profile=store.profile_dir(app.layout)/"parked-range.json"
    text=("Park the cart and keep both 10× probes in place. For a placement check, center the reflector at "
          "antenna height with its broad face toward the cart. Four recordings per waveform take about 15 seconds.")
    ttk.Label(box,text=text,wraplength=490).pack(anchor="w",pady=(0,10))
    ttk.Label(box,text="Saved parked profile available" if profile.exists() else "A parked reference profile is needed for distance estimates.").pack(anchor="w")
    def record(empty=False):
        if app.busy:return
        if not empty and not profile.is_file():
            messagebox.showinfo("Parked reference","Use the empty and survey controls to prepare a parked profile.",parent=win)
            return
        if empty and not messagebox.askokcancel("Record empty","Remove the reflector and support, keep the cart parked and leave the scene clear.",parent=win):return
        win.destroy()
        app.run("Recording parked scene",lambda:acquire(app,"empty" if empty else "target"))
    ttk.Button(box,text="Measure parked scene",style="Accent.TButton",command=lambda:record()).pack(fill="x",pady=8)
    controls=ttk.LabelFrame(box,text="Reference and survey",padding=10);controls.pack(fill="x")
    ttk.Label(controls,text="For a new layout, record the empty scene twice, then record two face-on targets at different measured distances. A compatible saved profile can be reused.",wraplength=460).pack(anchor="w")
    def survey():
        if app.busy:return
        d=simpledialog.askfloat("Survey mark","Tape distance from receiver midpoint, in feet",minvalue=.1,maxvalue=20,parent=win)
        if d is None:return
        win.destroy();app.run("Recording surveyed scene",lambda:acquire(app,"survey",d))
    ttk.Button(controls,text="Record empty scene",command=lambda:record(True)).pack(fill="x",pady=(6,2))
    ttk.Button(controls,text="Record survey mark",command=survey).pack(fill="x",pady=2)
    def fit():
        if app.busy:return
        prompts=["First empty session","Independent empty session","First surveyed target","Second surveyed target"]
        picks=[]
        for title in prompts:
            choice=filedialog.askdirectory(parent=win,title=title,initialdir=store.layout_dir(app.layout))
            if not choice:return
            p=Path(choice)
            if p in picks:
                messagebox.showerror("Survey selection","Choose a different recording for each step.",parent=win);return
            picks.append(p)
        if profile.exists() and not messagebox.askokcancel("Replace parked profile","Use these recordings to replace the active parked calibration? Previous session snapshots keep their original profile.",parent=win):return
        win.destroy()
        def fit_worker():
            from . import parked_range
            for p in picks:
                if store.read(p/"manifest.json")["layout_hash"]!=store.digest(app.layout):
                    raise ValueError("Each recording must match the active layout.")
            if any(store.read(p/"manifest.json")["settings"].get("survey_distance_m") is None for p in picks[2:]):
                raise ValueError("Both surveyed recordings need a tape distance.")
            archive=profile.parent/"parked-profiles"/store.stamp()
            fitted=parked_range.build_profile(archive,picks[0],picks[1],{"first":picks[2],"second":picks[3]})
            store.write(profile,fitted)
            app.messages.put(("log","Saved parked wall profile. Check a fresh tape mark to measure independent error."))
        app.run("Fitting parked profile",fit_worker)
    ttk.Button(controls,text="Fit saved recordings",command=fit).pack(fill="x",pady=2)


def acquire(app,kind,feet=None):
    layout=app.layout
    if layout.get("channel_map")!=["CH1 J14B right","CH2 J14A left"]:
        raise ValueError("This parked program requires CH1 right J14B and CH2 left J14A.")
    p=store.new_session(layout,"parked-wall-"+kind,dict(stationary=True,scene=kind,scope_channels=layout["channel_map"],
        survey_distance_m=None if feet is None else feet*.3048,probe_ratio=10,marker_chirp_joins=False,
        rf_profile="cw and multiple actual ramp slopes",waveform_raw="slope-windows"))
    app.messages.put(("log","Recording parked scene · "+p.name))
    try:
        def progress(row):
            app.messages.put(("log",f"Parked check · {row['window']} of 16 · {row['condition']}"))
        report=collect(p/"slope-windows",kind,progress,app.cancel)
    except BaseException as exc:
        store.change_manifest(p,state="partial",reason=str(exc),finished_utc=store.stamp())
        raise
    store.change_manifest(p,state="closed",finished_utc=store.stamp(),scope_windows=[r["window"] for r in report["windows"]])
    app.messages.put(("log","Saved both receiver channels · "+str(p)))
    if kind=="target":replay(app,p,save_result=True)
    return p


def replay(app,path,save_result=False):
    from . import parked_range
    path=Path(path)
    profile=path/"calibration"/"parked-range.json"
    if not profile.exists():
        profile=store.profile_dir(store.read(path/"layout.json"))/"parked-range.json"
    if not profile.is_file():
        raise ValueError("This layout needs a parked profile for replay. The signed receiver voltages are saved.")
    frozen=parked_range.load_profile(profile)
    result=parked_range.estimate_session(path,frozen)
    result["diagnostic"]=parked_range.diagnostic_readout(result)
    result["experimental"]=parked_range.experimental_readout(result,frozen)
    result["display_profile"]=str(profile)
    result.update(parked_location(path,frozen,result))
    if save_result:
        store.write(path/"parked-estimate.json",{k:v for k,v in result.items() if k!="spectra"})
    app.messages.put(("parked_result",path,result))


def parked_location(session,profile,result):
    """Associate the displayed range with the bearing of the same four triangle windows."""
    from . import bearing,parked_range
    base=Path(session)
    snapshot=base/"calibration"/"live-bearing.json"
    location=dict(from_polar(None,None),bearing_interval_deg=None,bearing_profile_id=None,bearing_signature=None)
    def unresolved(reason):
        return dict(location,bearing_reason=reason)
    if not snapshot.is_file() or not (base/"calibration"/"parked-range.json").is_file():
        return unresolved("Bearing calibration unavailable in this recording")
    ex=result["experimental"]
    radial=ex.get("estimate_ft")
    if radial is None:return unresolved(ex.get("reason") or "Paired range unavailable")
    formal=result["choices"]["amplitude"]
    displayed=formal["in_gate_estimate_ft"]
    if displayed is not None:
        peaks=(formal.get("chosen") or {}).get("rx_ft")
        if (not np.isclose(displayed,radial,rtol=0,atol=1e-7) or not peaks or not ex.get("rx_ft") or
                not np.allclose(peaks,ex["rx_ft"],rtol=0,atol=1e-7)):
            return unresolved("Displayed range and bearing use different receiver peaks or delay corrections")
    try:
        saved=store.read(base/"manifest.json").get("calibration_files",{})
        for name in ("parked-range.json","live-bearing.json"):
            if hashlib.sha256((base/"calibration"/name).read_bytes()).hexdigest()!=saved.get(name):
                return unresolved("Calibration snapshot differs from the acquisition manifest")
        model=bearing.load_bearing(snapshot)
        location["bearing_profile_id"]=model["id"]
        data=parked_range.session_spectra(base,require_all=True)
        if data["source"]!=result["source"] or data["key"]!=profile["settings"]:
            return unresolved("Four-window source differs from the parked range measurement")
        sources=sorted(data["source"]["windows"],key=lambda row:row["repeat"])
        windows=[str((base/"slope-windows"/row["folder"]).resolve()) for row in sources]
        sig=bearing.measure_signature(data["power"],profile,result,window_ids=windows,session_id=data["source"]["session"])
        location["bearing_signature"]=sig
        if not sig["valid"]:return unresolved(sig["reason"])
        measured=bearing.estimate_bearing(sig,model)
        if not measured["valid"]:return unresolved(measured["reason"])
        if not np.isclose(measured["range_ft"],radial,rtol=0,atol=1e-7):
            return unresolved("Bearing belongs to another range")
        coords=from_polar(radial,measured["bearing_deg"])
        if not coords["bearing_supported"]:return unresolved("Target position unavailable")
        location.update(coords)
        return dict(location,bearing_interval_deg=measured["interval_deg"],bearing_reason=measured["reason"])
    except (OSError,ValueError,TypeError,KeyError,IndexError,ArithmeticError) as exc:
        return unresolved(f"Bearing unavailable · {exc}")


def show_result(app,path,result):
    profile=store.read(result["display_profile"])
    slope=profile["settings"]["program"]["slope_hz_s"]
    distance=lambda ft:length(float(ft)*.3048)
    root=tk.Toplevel(app.root);root.title("Parked wall measurement")
    frame=ttk.Frame(root,padding=16);frame.pack(fill="both",expand=True)
    model=result["choices"]["amplitude"]
    estimate=model["in_gate_estimate_ft"]
    experimental=result["experimental"]
    provisional=experimental.get("estimate_ft")
    title=("Parked range candidate  ·  "+distance(estimate) if estimate is not None else
           "Experimental parked range  ·  "+distance(provisional) if provisional is not None else
           "No qualified distance in 0–20 ft")
    ttk.Label(frame,text=title,font=("Segoe UI Semibold",17)).pack(anchor="w")
    if estimate is None and provisional is not None:
        ttk.Label(frame,text="Two-point delay correction · full validation criteria remain open.").pack(anchor="w")
    elif estimate is None:
        reason=("Several peak pairs have similar strength." if model["ambiguous"] else
                "The corrected candidate is outside the working range." if model["diagnostic_offset_corrected_ft"] is not None else
                "The two receivers or the empty-control checks did not support a calibrated peak.")
        ttk.Label(frame,text=reason).pack(anchor="w")
    text="Independent recording" if result["independent_of_training"] else "Reference or fitting recording"
    ttk.Label(frame,text=f"{text} · Range cell about {distance(result['range_cell_ft'])} · Stationary").pack(anchor="w",pady=5)
    if result.get("bearing_supported"):
        ttk.Label(frame,text=coordinate_text(result),font=("Segoe UI Semibold",13)).pack(anchor="w")
        interval=result.get("bearing_interval_deg")
        if interval:
            ttk.Label(frame,text="Bearing interval · "+" to ".join(angle_text(a) for a in interval)).pack(anchor="w")
    else:
        ttk.Label(frame,text="Forward / side / bearing unresolved · "+result.get("bearing_reason","Bearing calibration needed"),
                  wraplength=590).pack(anchor="w")
    diagnostic=result["diagnostic"]
    if diagnostic and diagnostic.get("rx_ft"):
        a,b=diagnostic["rx_ft"]
        ttk.Label(frame,text=f"Repeatable apparent peaks before calibration · right {distance(a)}, left {distance(b)}").pack(anchor="w")
    spec=result["spectra"]
    raw_range=np.asarray(spec["if_hz"])*C/(2*slope)/.3048
    offset=profile["offset_ft"]["amplitude"]
    if offset is None:offset=experimental.get("offset_ft")
    axis=raw_range-(offset or 0)
    keep=(axis>=0)&(axis<=20)
    for ch,side in enumerate(("Right  ·  CH1","Left  ·  CH2")):
        ttk.Label(frame,text=side+"     Target minus empty (teal)     Empty repeat minus empty (gray)").pack(anchor="w")
        canvas=tk.Canvas(frame,width=600,height=106,bg="#102833",highlightthickness=0)
        canvas.pack(fill="x",pady=(2,7))
        target=np.asarray(spec["signed_excess_v2_hz"][ch])[keep]
        blank=np.asarray(spec["blank_excess_v2_hz"][ch])[keep]
        if len(target)<2:continue
        low=min(0.,float(min(target.min(),blank.min())));high=max(0.,float(max(target.max(),blank.max())))
        spread=max(high-low,1e-30)
        y=lambda vals:78.-64.*(vals-low)/spread
        canvas.create_line(32,y(0.),570,y(0.),fill="#8b9ca0",dash=(2,4))
        for ft in (0,5,10,15,20):
            x=32+ft*26.9;canvas.create_text(x,94,text=f"{ft} ft",fill="#e0edec")
        for vals,color in ((blank,"#8d9fa3"),(target,"#5ed6c9")):
            points=np.column_stack((32+axis[keep]*26.9,y(vals))).ravel().tolist()
            canvas.create_line(*points,fill=color,width=2)
        canvas.create_text(35,8,anchor="w",fill="#c2d3d5",text=f"{high:.2g} to {low:.2g} V²/Hz")
    axis_note=("Axis uses the experimental two-mark offset." if offset is not None and profile["offset_ft"]["amplitude"] is None
               else "Axis uses the fitted range offset." if offset is not None else "Axis shows apparent range before delay calibration.")
    ttk.Label(frame,text=axis_note).pack(anchor="w")
    app.note(title+" · "+path.name)
    ttk.Label(frame,text=str(path),wraplength=600).pack(anchor="w",pady=4)
