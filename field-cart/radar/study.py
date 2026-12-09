"""Outdoor acceptance notebook. Survey evidence never enters reconstruction."""
from __future__ import annotations

import math
import json
from pathlib import Path
import tkinter as tk
from tkinter import messagebox, simpledialog, ttk

import numpy as np
from . import analysis, store
from .engine import Reconstruction
from .imaging import Background, mark_xyz, mount
from .pose import compare_burst, check_pivot, summarize_comparisons
from .pose_workflow import _Window, FT, feet_value
from .units import length
from .range_limit import OPERATING_RANGE_M, contains


def plan(n_positions, stepped=False):
    n=int(n_positions)
    if not 2<=n<=2000:
        raise ValueError("Enter between 2 and 2,000 distinct measured poses.")
    rows=[]
    def append(key,scene,scene_id,direction,station=1):
        rows.append(dict(study_key=key,pass_id=key,scene=scene,scene_id=scene_id,
                         direction=direction,n_positions=n,stepped=bool(stepped),station=station))
    for i in range(5):
        for turn in ("CW","CCW"):
            append(f"validation-{i+1}-{turn}","validation","outdoor-two",turn)
    for scene in ("A","B","AB"):
        for turn in ("CW","CCW"):
            append(f"angular-{scene}-{turn}",scene,f"outdoor-angular-{scene}",turn)
    for reflector in ("A","B"):
        for station in (1,2):
            for turn in ("CW","CCW"):
                append(f"wall-{reflector}-{station}-{turn}","wall",f"wall-{reflector}",turn,station)
    return rows


def _marks(layout, distances, height_ft):
    h = float(height_ft)*FT
    xyz=[mark_xyz(dict(distance_m=float(d)*FT,bearing_deg=float(layout[s+"_deg"]),height_m=h))
         for d,s in zip(distances,("left","right"))]
    if len(xyz)!=2 or not xyz[0][0]<0<xyz[1][0]:
        raise ValueError("Mark one left and one right target line.")
    return [p.tolist() for p in xyz]


def _parse_distances(entry, n, unit=FT):
    parts = entry.split(",") if "," in entry else entry.split()
    if len(parts)!=n:
        raise ValueError(f"Enter {n} numbers separated by spaces.")
    values = [feet_value(v)*unit for v in parts]
    if not all(math.isfinite(v) for v in values):
        raise ValueError("Enter finite tape measurements.")
    return values


def _predict(layout,cal,marks):
    tx,rx = mount(layout)
    tx=np.asarray(cal.get("tx_m",tx),float)
    rx=np.asarray(cal.get("rx_m",rx),float)
    xyz=np.asarray(marks)
    return .5*(np.linalg.norm(xyz-tx,axis=1)+np.linalg.norm(xyz-rx[0],axis=1))


def freeze_survey(layout, validation_ft, angular_ft, relative_height_ft, control_ft, n, stepped, wall_ft=""):
    relative_height_ft=feet_value(relative_height_ft)
    validation = _marks(layout, _parse_distances(validation_ft,2,1),relative_height_ft)
    angular = _marks(layout, _parse_distances(angular_ft,2,1),relative_height_ft)
    controls = [_parse_distances(row,4) for row in control_ft.split("|") if row.strip()]
    if not controls or any(x1>=x2 or y1>=y2 for x1,x2,y1,y2 in controls):
        raise ValueError("Define at least one nonempty control box in feet. Use xmin xmax ymin ymax.")
    if any(x1<=point[0]<=x2 and y1<=point[1]<=y2 for x1,x2,y1,y2 in controls for point in validation+angular):
        raise ValueError("A surveyed mark overlaps a proposed empty control.")
    cal = store.read(store.profile_dir(layout)/"receiver.json",{})
    fit = np.array(cal.get("fit_xyz_m",[]))
    if len(fit) and min(np.min(np.linalg.norm(fit-t,axis=1)) for t in validation)<max(.025,cal.get("tape_sigma_m",.025)):
        raise ValueError("Use fresh validation marks clear of the six fitting placements.")
    wall = _parse_distances(wall_ft,4) if wall_ft.strip() else None
    if wall and math.hypot(wall[0]-wall[2],wall[1]-wall[3])<.3:
        raise ValueError("Mark two distinct wall endpoints.")
    pred = _predict(layout,cal,angular)
    cell = (cal.get("measured_width_m") or [None])[0]
    return dict(validation_xyz_m=validation, angular_xyz_m=angular, controls_m=controls,
                height_difference_m=float(relative_height_ft)*FT, left_deg=layout["left_deg"],right_deg=layout["right_deg"],
                validation_tape_ft=validation_ft,angular_tape_ft=angular_ft,control_entry_ft=control_ft,
                wall_entry_ft=wall_ft, wall_segment_m=([wall[:2],wall[2:]] if wall else None),
                predicted_primary_half_ranges_m=pred.tolist(),measured_delay_cell_m=cell,
                predicted_within_one_cell=(bool(abs(pred[0]-pred[1])<=cell) if cell and (cal.get("range_valid") or [False])[0] else None),
                calibration_id=cal.get("calibration_id"), n_positions=int(n),stepped=bool(stepped),
                frozen_utc=store.stamp(),layout_hash=store.digest(layout))


def _independent_positions(folders):
    """Count spatially distinct measured antenna positions or heading changes.

    Exact repeats at a marked stop are one look. Fine bins are numerical
    duplicate suppression, not an accuracy or spatial-resolution claim.
    """
    distinct=[]
    all_tx=[]
    accepted, attempts = 0,0
    anchored=0
    for folder in folders:
        meta=store.read(folder/"capture.json",{})
        accepted+=int(meta.get("accepted",0))
        attempts+=int(meta.get("requested",0))
        record=store.read(folder/"poses.json",{})
        for p in record.get("poses",[]):
            if p.get("valid"):
                anchored+=1
                antennas=np.array([p["tx_m"],*p["rx_m"]])
                all_tx.append(antennas[0])
                # Compare the RF landmarks. Gyro jitter at a parked mark should
                # never fabricate another aperture position. Surveyed steps
                # nearer than this tolerance can still be saved and replayed.
                if not any(np.max(np.linalg.norm(antennas-old,axis=1))<.002 for old in distinct):
                    distinct.append(antennas)
    return dict(distinct_estimated_poses=len(distinct),antenna_motion_tolerance_m=.002,
                tx_bounding_box_m=(np.ptp(all_tx,axis=0).tolist() if all_tx else None),
                anchored_chirps=anchored,accepted_chirps=accepted,
                requested_chirps=attempts,rejected_or_missing=attempts-accepted)


def _raw_delay(directory, mark, layout):
    """Choose the independently posed sample nearest the marked reference pose.

    Accept only a qualified primary channel, a target-local peak in the
    single-reflector capture, and a tightly matched reference position.
    """
    directory=Path(directory)
    cal=store.read(directory/"calibration"/"receiver.json",{})
    if not (cal.get("range_valid") or [False])[0]:
        return {"qualified":False,"reason":"Primary receiver has no held-out range qualification."}
    best=None
    for rec in store.read(directory/"manifest.json")["bursts"]:
        folder=directory/rec["folder"]
        poses=store.read(folder/"poses.json",{}).get("poses",[])
        for i,p in enumerate(poses):
            if not p.get("valid"):
                continue
            distance=float(np.linalg.norm(p["midpoint_m"][:2]))
            angle=abs(float((p["heading_rad"]+math.pi)%(2*math.pi)-math.pi))
            if distance<=.08 and angle<=math.radians(4.) and p.get("position_sigma_m",1)<.1:
                rank=distance+angle
                if best is None or rank<best[0]:
                    best=(rank,folder,i,p)
    if best is None:
        return {"qualified":False,"reason":f"Need a measured chirp at the reference pose within about {length(.08)} and 4°."}
    _,folder,index,p=best
    analyzer,data=store.load_train(folder)
    if index>=len(data["volts"]):
        return {"qualified":False,"reason":"Reference chirp and paired waveform count differ."}
    bg=Background.load(directory/"calibration"/"background.npz",store.digest(layout))
    signal=analyzer.spectrum(data["volts"][index])[0]-bg.component[0]
    axis=analyzer.half_range_m
    xyz=np.array(mark)+[0,0,layout.get("height_m",0.)]
    body_tx,_=mount(layout)
    tx=np.asarray(p["tx_m"])+np.asarray(p["rotation_body_to_field"])@(np.asarray(cal["tx_m"])-body_tx)
    physical_half_path=(np.linalg.norm(tx-xyz)+np.linalg.norm(np.asarray(p["rx_m"])[0]-xyz))/2
    if not (contains(physical_half_path) and contains(np.linalg.norm(xyz-p["midpoint_m"]))):
        return {"qualified":False,"reason":"Surveyed reference mark exceeds the 20 ft working range from this look."}
    offset=cal["path_offset_m"][0]/2
    expected=physical_half_path+offset
    inds=np.where(abs(axis-expected)<analyzer.resolution_m)[0]
    if len(inds)<3:
        return {"qualified":False,"reason":"Reference path outside sampled delay range."}
    k=inds[int(np.argmax(abs(signal[inds])**2))]
    if k in (inds[0],inds[-1]) or abs(signal[k])**2<=bg.threshold[0]*bg.floor[0,k]:
        return {"qualified":False,"reason":"No isolated above-threshold primary peak at the reference mark."}
    if not contains(axis[k]-offset):
        return {"qualified":False,"reason":"Measured primary peak exceeds the 20 ft calibrated working range."}
    return {"qualified":True,"apparent_half_range_m":float(axis[k]),"calibrated_half_range_m":float(axis[k]-offset),
            "operating_range_m":OPERATING_RANGE_M,"pose":p,"burst":folder.name,
            "marker_index":int(data["marker_index"][index]),"score_bins_m":float(axis[1]-axis[0])}


def _display_events(directory):
    path=Path(directory)/"display.jsonl"
    if not path.exists(): return {}
    result={}
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        try:
            item=json.loads(line)
            if np.isfinite(item["display_host_s"]) and np.isfinite(item["first_to_display_s"]):
                result[item["burst"]]=item
        except (KeyError,ValueError,TypeError):
            continue
    return result


def _live_summary(events, qualified_bursts):
    measured=[e for k,e in events.items() if k in qualified_bursts and e["kind"]=="radar"]
    all_age=[e["age_upper_s"] for e in measured if "age_upper_s" in e]
    duration=(measured[-1]["display_host_s"]-measured[0]["display_host_s"]) if len(measured)>1 else 0.
    latest_bounds=[e["display_host_s"]-e["age_upper_s"] for e in events.values() if "age_upper_s" in e]
    return dict(displays=len(events),paired_field_updates=len(measured),
                raw_if_updates=sum(e["kind"]=="raw IF" for e in events.values()),
                range_updates=sum(e["kind"]=="range" for e in events.values()),
                first_qualified_map_s=measured[0]["first_to_display_s"] if measured else None,
                field_update_hz=(len(measured)-1)/duration if duration>0 else None,
                p95_newest_age_upper_s=float(np.percentile(all_age,95)) if all_age else None,
                field_updates_before_last_chirp_lower_bound=sum(e["display_host_s"]<max(latest_bounds) for e in measured) if latest_bounds else None,
                note="The final chirp precedes the last confirmed stop only when the turn was executed as instructed.")


def _score_one(directory, channels, checkpoints, scoring_marks=None):
    path=Path(directory)
    recon=Reconstruction(path,channels=channels)
    manifest=recon.manifest
    if manifest.get("synthetic"):
        raise ValueError("Outdoor evidence must be physically acquired.")
    snap=None
    first=[None]*len(scoring_marks or [])
    errors=[]
    match=[]
    folders=[]
    display=_display_events(path)
    qualified=[]
    prev_power=None
    prev_weight=None
    for row in manifest["bursts"]:
        folder=path/row["folder"]
        folders.append(folder)
        try:
            snap=recon.process(folder,row)
            event=display.get(row["folder"])
            field=np.isfinite(snap["latest"]).any()
            changed=field and (prev_power is None or not np.array_equal(prev_power,snap["latest"],equal_nan=True)
                              or not np.array_equal(prev_weight,snap["latest_weight"],equal_nan=True))
            if changed: qualified.append(row["folder"])
            prev_power,prev_weight=snap["latest"].copy(),snap["latest_weight"].copy()
            if scoring_marks and event and event["kind"]=="radar" and changed:
                age=event["first_to_display_s"]
                if age>=0:
                    for i,target in enumerate(analysis.score_map(snap,scoring_marks)["targets"]):
                        if first[i] is None and target["detected"]:
                            first[i]=float(age)
            refs=checkpoints.get(row["folder"],[])
            if refs and channels==(0,1):
                poses=store.read(folder/"poses.json")
                motion=store.read(folder/"motion.json")
                cal=store.read(path/"calibration"/"imu.json",{})
                ticks=[p["marker_us"] for p in poses["poses"]]
                with np.load(folder/"waveforms.npz",allow_pickle=False) as wave:
                    numbers={int(v):k for k,v in enumerate(wave["marker_index"])}
                references=[]
                for ref in refs:
                    if int(ref["marker_index"]) not in numbers:
                        continue
                    references.append(dict(marker_us=ticks[numbers[int(ref["marker_index"])]],
                                           x_m=ref["x_m"],y_m=ref["y_m"],yaw_deg=ref["yaw_deg"]))
                if references:
                    cmp=compare_burst(folder,ticks,cal,motion,references)
                    if motion["mode"]=="fixed":
                        cmp["no_slip_checks"]=[check_pivot(motion,[r["x_m"],r["y_m"]],r["yaw_deg"]) for r in references]
                    match.append(cmp)
        except (OSError,RuntimeError,ValueError,IndexError,KeyError) as exc:
            errors.append({"burst":row["folder"],"reason":str(exc)})
    if snap is not None:
        snap["first_detection_s"]=first
    metrics=_independent_positions(folders)
    metrics["live"]=_live_summary(display,qualified)
    return snap,errors,metrics,match


def score_study(layout,study):
    """Read only each pass's frozen calibration and captured data for focusing."""
    survey=study["survey"]
    controls=survey["controls_m"]
    validation=[]; angular={key:[] for key in ("A","B","AB")}
    primary={key:[] for key in angular}
    delays={"A":[],"B":[]}
    wall={}
    comparisons=[]
    report={"layout_hash":store.digest(layout),"survey":survey,"pass_records":[],"attempts":study["attempts"],
            "unscorable":[]}
    for spec in plan(survey["n_positions"],survey["stepped"]):
        key=spec["study_key"]
        accepted=[a for a in study["attempts"] if a["key"]==key and a.get("complete")]
        if not accepted:
            continue
        item=accepted[-1]
        path=Path(item["path"])
        try:
            checkpoints=study.get("checkpoints",{}).get(str(path),{})
            snap,errs,metrics,drift=_score_one(path,(0,1),checkpoints,
                                                    survey["validation_xyz_m"] if spec["scene"]=="validation" else None)
            comparisons+=drift
            slip=any("contradicted" in check["finding"] for cmp in drift for check in cmp.get("no_slip_checks",[]))
            good=(not slip and snap is not None and np.isfinite(snap["latest"]).any() and
                  metrics["distinct_estimated_poses"]>=spec["n_positions"] and metrics["anchored_chirps"]>=
                  spec["n_positions"]*(2 if survey["stepped"] else 1))
            report["pass_records"].append(dict(key=key,path=str(path),metrics=metrics,replay_errors=errs,
                 field_map_scorable=bool(good),live=metrics.pop("live")))
            if not good:
                reason=("Independent survey contradicted the fixed-pivot constraint." if slip else
                        "Insufficient qualified field coverage, distinct poses or accepted chirps.")
                report["unscorable"].append(dict(key=key,reason=reason))
                continue
            snap["pass_id"]=key
            if spec["scene"]=="validation":
                validation.append(snap)
            elif spec["scene"] in angular:
                scene=spec["scene"]
                angular[scene].append(snap)
                single,_,_,_=_score_one(path,(0,),{})
                if single is not None:
                    single["pass_id"]=key
                    primary[scene].append(single)
                if scene!="AB":
                    delays[scene].append(_raw_delay(path,survey["angular_xyz_m"][0 if scene=="A" else 1],layout))
            else:
                wall.setdefault(spec["scene_id"],[]).append((spec,snap))
        except (OSError,ValueError,RuntimeError,IndexError,KeyError) as exc:
            report["unscorable"].append(dict(key=key,reason=str(exc)))
    if validation:
        report["validation"]=analysis.compare_passes(validation,survey["validation_xyz_m"],controls)
    else:
        report["validation"]={"passes":0,"goals_met":None,"reason":"No qualified moving validation passes."}
    report["drift"]={"comparisons":comparisons,"summary":summarize_comparisons(comparisons)}
    cell=survey.get("measured_delay_cell_m")
    proof=None
    mismatch=None
    pset=[(a,b) for a in delays["A"] for b in delays["B"] if a["qualified"] and b["qualified"]]
    if pset:
        def path_delta(pair):
            pa,pb=(r["pose"] for r in pair)
            return float((np.linalg.norm(np.asarray(pa["tx_m"])-pb["tx_m"])+
                          np.linalg.norm(np.asarray(pa["rx_m"][0])-pb["rx_m"][0]))/2)
        a,b=min(pset,key=path_delta)
        mismatch=path_delta((a,b))
        proof=[v["calibrated_half_range_m"] for v in (a,b)]
    if cell:
        report["angular"]=analysis.angular_checks(primary,angular,survey["angular_xyz_m"],controls,
                                proof,cell)
        if proof is not None:
            uncertainty=mismatch+(a["score_bins_m"]+b["score_bins_m"])/2
            report["angular"]["delay_comparison_uncertainty_m"]=float(uncertainty)
            if abs(abs(proof[0]-proof[1])-cell)<uncertainty:
                report["angular"]["within_one_cell"]=None
                report["angular"]["reference_note"]="Reference-pose mismatch and delay-bin width straddle the one-cell boundary."
    else:
        report["angular"]={"within_one_cell":None}
    report["angular"].update(single_reflector_reference=delays,
                              complete_six_passes=all(len(angular[s])==2 for s in angular))
    report["wall"]={}
    for scene,records in wall.items():
        if not survey.get("wall_segment_m"):
            continue
        stations=[(s["track"][0,1:3],s) for _,s in records if len(s["track"])]
        for spec,s in records:
            flags,note=analysis.review_wall(s,survey["wall_segment_m"],stations)
            report["wall"][spec["study_key"]]={"flagged_pixels":int(flags.sum()),"finding":note,
                "ambiguous_xy_m":[[float(s["x_m"][x]),float(s["y_m"][y])] for y,x in zip(*np.nonzero(flags))]}
    return report


class StudyWindow(_Window):
    def __init__(self,parent,layout,start_pass):
        super().__init__(parent,layout,"Outdoor acceptance")
        self.start_pass=start_pass
        self.root=store.layout_dir(layout)/"outdoor-study"
        self.pointer=self.root/"current.json"
        self.folder=None
        self.study=None
        if self.pointer.exists():
            self.folder=self.root/store.read(self.pointer)["folder"]
            self.study=store.read(self.folder/"study.json")
        self.tabs=ttk.Notebook(self.frame)
        self.tabs.pack(fill="both",expand=True)
        self.survey_tab=ttk.Frame(self.tabs,padding=10)
        self.passes_tab=ttk.Frame(self.tabs,padding=10)
        self.report_tab=ttk.Frame(self.tabs,padding=10)
        for frame,name in ((self.survey_tab,"Tape survey"),(self.passes_tab,"Record passes"),(self.report_tab,"Results")):
            self.tabs.add(frame,text=name)
        self.variables={}
        for row,(name,title,initial) in enumerate((
                ("validation","Validation left and right tape distances",f"{length(3.5)}, {length(18*FT)}"),
                ("angular","Angular check left and right tape distances",", ".join([length(16*FT)]*2)),
                ("height","Both targets’ height above RX midpoint",length(0)),
                ("controls","Empty box, xmin, xmax, ymin, ymax",", ".join(length(v*FT) for v in (-2,2,10,14))),
                ("wall","Optional surveyed wall endpoints, x1, y1, x2, y2",""),
                ("n","Distinct poses per pass","64"))):
            ttk.Label(self.survey_tab,text=title).grid(row=row,column=0,sticky="w",pady=3)
            v=tk.StringVar(value=initial)
            self.variables[name]=v
            ttk.Entry(self.survey_tab,textvariable=v,width=43).grid(row=row,column=1,sticky="ew",padx=8,pady=3)
        self.stepped=tk.BooleanVar(value=False)
        ttk.Checkbutton(self.survey_tab,text="Stepped pivot · two chirps per surveyed stop",variable=self.stepped,
                        command=self.update_count).grid(row=6,column=0,columnspan=2,sticky="w",pady=3)
        self.variables["n"].trace_add("write",lambda *_:self.update_count())
        self.count=tk.StringVar()
        self.update_count()
        ttk.Label(self.survey_tab,textvariable=self.count,wraplength=590).grid(row=7,column=0,columnspan=2,sticky="w",pady=4)
        ttk.Label(self.survey_tab,text=(
            f"Mark {layout['left_deg']:g}° left-line bearing and {layout['right_deg']:g}° right-line bearing at the marked start. "
            "Measure from the physical receive midpoint to each reflector centre using one tape. Use the same height for both targets. "
            "Enter actual tape readings in decimal feet, or separate feet-and-inches readings with commas. Separate multiple empty boxes with |. Set controls before capture. "
            "Freeze the survey to keep scoring coordinates separate from imaging. Optional wall runs use two reflector locations and two laterally separated stations."
        ),wraplength=610,justify="left").grid(row=8,column=0,columnspan=2,sticky="w",pady=8)
        btn=ttk.Frame(self.survey_tab); btn.grid(row=9,column=0,columnspan=2,sticky="w")
        self.button(btn,"Freeze tape survey",self.freeze)
        self.button(btn,"Start new study",self.new)

        self.listbox=tk.Listbox(self.passes_tab,width=43,height=15,exportselection=False)
        scroll=ttk.Scrollbar(self.passes_tab,orient="vertical",command=self.listbox.yview)
        self.listbox.configure(yscrollcommand=scroll.set)
        self.listbox.grid(row=0,column=0,sticky="ns"); scroll.grid(row=0,column=1,sticky="ns")
        self.hint=tk.StringVar()
        ttk.Label(self.passes_tab,textvariable=self.hint,wraplength=268,justify="left").grid(row=0,column=2,sticky="nw",padx=12)
        self.listbox.bind("<<ListboxSelect>>",lambda _:self.step_hint())
        btn=ttk.Frame(self.passes_tab); btn.grid(row=1,column=0,columnspan=3,sticky="w",pady=7)
        self.button(btn,"Start selected pass",self.capture)
        self.button(btn,"Add measured pose checkpoint",self.checkpoint)
        self.results=tk.Text(self.report_tab,width=80,height=18,wrap="word",font=("Segoe UI",9))
        self.results.pack(fill="both",expand=True)
        btn=ttk.Frame(self.report_tab); btn.pack(anchor="w",pady=(6,0))
        self.button(btn,"Replay and score",self.score)
        self.button(btn,"Open study folder",self.open_folder)
        ttk.Label(self.frame,textvariable=self.status,wraplength=650,justify="left").pack(anchor="w",pady=(6,0))
        if self.study:
            s=self.study["survey"]
            def joined(values):
                return ", ".join(length(v) for v in values)
            for k,v in (("validation",joined(np.linalg.norm(s["validation_xyz_m"],axis=1))),
                        ("angular",joined(np.linalg.norm(s["angular_xyz_m"],axis=1))),
                        ("controls"," | ".join(joined(box) for box in s["controls_m"])),("height",length(s["height_difference_m"])),
                        ("wall",joined(np.ravel(s["wall_segment_m"])) if s["wall_segment_m"] else ""),("n",str(s["n_positions"]))):
                self.variables[k].set(v)
            self.stepped.set(s["stepped"])
            self.update_count()
            self.refresh()
            self.tabs.select(self.passes_tab)
            report_path=self.folder/"report.json"
            if report_path.exists():
                self.display_report(store.read(report_path))
        else:
            self.refresh()

    def update_count(self):
        if not hasattr(self,"count"):
            return
        try:
            n=int(self.variables["n"].get())
            if n<2: raise ValueError()
            totals=store.counts(n,self.stepped.get())
            self.count.set(f"Required {totals['total']:,} chirps   ·   {totals['background']} background + {totals['stationary']} stationary + "
                f"{totals['validation']} two-target + {totals['angular']} angular. Optional wall adds {totals['optional_wall']}.")
        except ValueError:
            self.count.set("Enter a whole number of poses.")

    def new(self):
        if self.study and not messagebox.askokcancel("Start a new survey","Keep this study on disk and begin a new tape survey?",parent=self.win):
            return
        self.study=None
        self.folder=None
        self.refresh()
        self.status.set("Enter the new survey measurements, then freeze them.")
        self.tabs.select(self.survey_tab)

    def freeze(self):
        if self.study:
            self.status.set("This survey is frozen. Start a new study to change the marks or controls.")
            return
        try:
            v={k:var.get() for k,var in self.variables.items()}
            plan(v["n"],self.stepped.get())
            s=freeze_survey(self.layout,v["validation"],v["angular"],v["height"],v["controls"],v["n"],self.stepped.get(),v["wall"])
            if s["predicted_within_one_cell"] is False:
                raise ValueError("Adjust one angular-check distance. The calibrated primary paths differ by more than one measured delay cell.")
            self.folder=self.root/store.stamp()
            self.study=dict(schema=1,survey=s,attempts=[],checkpoints={})
            store.write(self.folder/"study.json",self.study)
            store.write(self.pointer,{"folder":self.folder.name})
            self.refresh()
            self.tabs.select(self.passes_tab)
            self.status.set("Survey frozen. "+("Angular delay prediction awaits measured receiver calibration."
                            if s["predicted_within_one_cell"] is None else "Predicted primary paths fit within one measured cell."))
        except (OSError,ValueError,KeyError) as exc:
            self.status.set(str(exc))

    def refresh(self,select=0):
        self.listbox.delete(0,tk.END)
        if not self.study:
            self.specs=[]
            self.hint.set("Freeze the tape survey to prepare the required passes.")
            return
        s=self.study["survey"]
        self.specs=plan(s["n_positions"],s["stepped"])
        for i,spec in enumerate(self.specs):
            attempts=[a for a in self.study["attempts"] if a["key"]==spec["study_key"]]
            status="✓" if any(a["complete"] for a in attempts) else "↻" if attempts else "·"
            self.listbox.insert(tk.END,f"{status}  {i+1:02}   {spec['study_key']}"+("  (optional)" if i>=16 else ""))
        self.listbox.selection_set(select)
        self.listbox.see(select)
        self.step_hint()

    def step_hint(self):
        selection=self.listbox.curselection()
        if not selection or not self.study:
            return
        spec=self.specs[selection[0]]
        s=self.study["survey"]
        val=[length(v) for v in np.linalg.norm(s["validation_xyz_m"],axis=1)]
        angle=[length(v) for v in np.linalg.norm(s["angular_xyz_m"],axis=1)]
        instructions={
            "validation":f"Place both reflectors at the frozen validation marks. Left {val[0]}. Right {val[1]}.",
            "A":f"Place only A at {angle[0]} on the left angular mark. Remove B.",
            "B":f"Place only B at {angle[1]} on the right angular mark. Remove A.",
            "AB":"Place both reflectors on the same angular marks used for the single-reflector runs.",
            "wall":f"Use reflector {spec['scene_id'][-1]} only; mark that location and wheel station {spec['station']}. Leave the other reflector out."}
        self.hint.set(instructions[spec["scene"]]+f"\n\nTurn {spec['direction']} through {spec['n_positions']} distinct poses. "
                      "Hold or pass through the marked reference heading. Keep the antenna assembly and cable routing fixed.")

    def capture(self):
        group=self.listbox.curselection()
        if not self.study or not group:
            self.status.set("Freeze a survey and select a pass.")
            return
        i=group[0]; spec=self.specs[i].copy(); key=spec["study_key"]
        if spec["scene"]=="wall" and not self.study["survey"].get("wall_segment_m"):
            self.status.set("Optional wall scoring requires two surveyed wall endpoints in the tape survey.")
            return
        if not messagebox.askokcancel("Confirm field scene",self.hint.get(),parent=self.win):
            return
        record=self.folder/"study.json"
        def finished(path,complete):
            current=store.read(record)
            if path is not None:
                current["attempts"].append(dict(key=key,path=str(path),complete=bool(complete),time_utc=store.stamp()))
                store.write(record,current)
            if self.win.winfo_exists():
                self.study=current
                self.win.deiconify()
                self.win.grab_set()
                self.refresh(min(i+int(bool(complete)),len(self.specs)-1))
                self.status.set(f"{key} "+("finished. Add independent checkpoints after the turn." if complete else "ended early. Raw attempts are retained."))
        spec["on_finished"]=finished
        self.win.grab_release()
        self.win.withdraw()
        try:
            started=self.start_pass(spec)
            if started is False:
                self.win.deiconify()
                self.win.grab_set()
                self.status.set("Pass canceled before acquisition.")
        except Exception as exc:
            self.win.deiconify(); self.win.grab_set()
            self.status.set(str(exc))

    def checkpoint(self):
        group=self.listbox.curselection()
        if not self.study or not group:
            return
        key=self.specs[group[0]]["study_key"]
        done=[a for a in self.study["attempts"] if a["key"]==key and a["complete"]]
        if not done:
            self.status.set("Complete the selected pass before entering its independent checkpoint.")
            return
        path=Path(done[-1]["path"])
        try:
            entries=store.read(path/"manifest.json")["bursts"]
            if not entries: raise ValueError("Missing captured bursts.")
            n=simpledialog.askinteger("Surveyed pose","Burst number, starting at 1",parent=self.win,
                                      minvalue=1,maxvalue=len(entries),initialvalue=len(entries))
            if n is None: return
            folder=entries[n-1]["folder"]
            info=store.read(path/folder/"capture.json")
            k=simpledialog.askinteger("Surveyed pose","Numbered MCU marker",parent=self.win,
                                      minvalue=1,maxvalue=info["requested"],initialvalue=info["requested"])
            if k is None: return
            line=simpledialog.askstring("Measured midpoint","Enter surveyed X (ft), Y (ft), heading (degrees, left positive) at that chirp.",parent=self.win)
            if line is None: return
            x,y,a=_parse_distances(line,3,1)
            refs=self.study["checkpoints"].setdefault(str(path),{}).setdefault(folder,[])
            refs[:]=[ref for ref in refs if int(ref["marker_index"])!=k]
            refs.append(dict(marker_index=k,x_m=x*FT,y_m=y*FT,yaw_deg=a))
            store.write(self.folder/"study.json",self.study)
            self.status.set("Independent checkpoint saved. Replay and score will compare the three estimators.")
        except (OSError,ValueError,KeyError) as exc:
            self.status.set(str(exc))

    def display_report(self,r):
        summary=r["validation"]
        text=[f"Two-reflector validation    {summary['passes']} of 10 qualified passes",
              f"Acceptance goals    { {None:'insufficient evidence',False:'missed',True:'met'}[summary['goals_met']] }"]
        for name,mark in zip(("Left","Right"),summary.get("targets",[])):
            def err(field):
                v=mark.get(field)
                return "unobserved" if v is None else length(v)
            text.append(f"{name}    {mark['detected_passes']} detections   ·   median |range| {err('median_abs_range_error_m')}   ·   median |lateral| {err('median_abs_lateral_error_m')}")
        if summary.get("passes"):
            text.append(f"Empty-control false peaks on {summary['passes_with_control_peak']} passes. Common cells {summary['common_cells']}. Disjoint eight-pass groups {summary['disjoint_eight_pass_groups']}.")
        angle=r["angular"]
        text+=["",f"Angular checks    {'six passes recorded' if angle.get('complete_six_passes') else 'incomplete'}",
               f"Single-reflector delay check    { {None:'unverified',True:'within one measured cell',False:'exceeds one measured cell'}[angle['within_one_cell']] }"]
        d=r["drift"]["summary"]
        text+=["",f"IMU drift    {d['common_valid_checkpoints']} shared independent checkpoints"]
        for key,v in d["estimators"].items():
            if v["rms_position_error_m"] is not None:
                text.append(f"{key}    RMS endpoint error {length(v['rms_position_error_m'])}")
        if d["fusion_worse_than_best_single"]:
            text.append(f"Fusion exceeded the better single sensor at {len(d['fusion_worse_than_best_single'])} checkpoint(s).")
        if r["unscorable"]:
            text.extend(["","Unavailable measurements"]+[e["key"]+"   "+e["reason"] for e in r["unscorable"]])
        text+=["",f"Full per-pass, averaging, angular and optional wall results are in {self.folder/'report.json'}."]
        self.results.delete("1.0",tk.END)
        self.results.insert("1.0","\n".join(text))

    def score(self):
        if not self.study:
            self.status.set("Freeze the survey first.")
            return
        def done(result):
            store.write(self.folder/"report.json",result)
            self.display_report(result)
            self.status.set("Results saved. Missing coverage and missing passes remain unscored.")
        self.run(lambda:score_study(self.layout,self.study),done,"Replaying captured evidence and comparing qualified passes…")

    def open_folder(self):
        if self.folder:
            import os
            os.startfile(self.folder)


def open_study(parent,layout,start_pass):
    return StudyWindow(parent,layout,start_pass)
