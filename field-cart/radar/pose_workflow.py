"""Outdoor, RF-idle IMU calibration and independent endpoint comparison."""
from pathlib import Path
import math
import queue
import re
import threading
import time
import tkinter as tk
from tkinter import ttk, messagebox

from . import store
from .capture import capture_imu
from .pose import AXES, _read, _sensor_rows, calibrate_directories, check_pivot, compare_burst
from .units import length
from .mount_survey import current_survey,profile_geometry

FT = .3048


def feet_value(text):
    raw=str(text).strip().lower().replace("′","'").replace("″",'"').replace("−","-")
    match=re.fullmatch(r"([+-]?(?:\d+(?:\.\d*)?|\.\d+))\s*(?:ft|feet|')\s*(?:(\d+(?:\.\d*)?|\.\d+)\s*(?:in|inches|\")?)?",raw)
    if match:
        feet,inches=match.groups()
        sign=-1 if feet.startswith("-") else 1
        return float(feet) + sign*float(inches or 0)/12.
    inch=re.fullmatch(r"([+-]?(?:\d+(?:\.\d*)?|\.\d+))\s*(?:in|inches|\")",raw)
    if inch:
        return float(inch.group(1))/12.
    return float(raw)


STAGES = [
    ("idle", "Level and stopped", 60, "Park level at the marked heading. Keep both IMUs rigid and still for 60 seconds."),
    *[(f"face_{axis}",f"Gravity  {axis}",3,
       f"Tip the assembly so the cart's {axis} axis points straight UP. Hold it still throughout the capture.")
      for axis in AXES],
    *[(f"turn_{axis}",f"Rotate  {axis}",7,
       f"Begin at rest. At the high tone, turn at least 12° (about 20–40°) around the cart's {axis} axis using the right-hand rule. Hold at the marked finish. Return only after recording.")
      for axis in AXES]
]


def _feet_vector(text, size):
    numbers = [feet_value(v) for v in text.split(",")]
    if len(numbers)!=size or any(not math.isfinite(v) for v in numbers):
        raise ValueError(f"Enter {size} finite numbers separated by commas")
    return [v * FT for v in numbers]


def _entry(parent,row,label,initial):
    ttk.Label(parent,text=label).grid(row=row,column=0,sticky="w",padx=(0,12),pady=2)
    value = tk.StringVar(value=initial)
    ttk.Entry(parent,textvariable=value,width=34).grid(row=row,column=1,sticky="w",pady=2)
    return value


class _Window:
    def __init__(self,parent,layout,title):
        self.parent = parent
        self.layout = dict(layout)
        self.win = tk.Toplevel(parent)
        self.win.title(title)
        self.win.transient(parent)
        self.win.grab_set()
        self.win.protocol("WM_DELETE_WINDOW",self.close)
        self.frame = ttk.Frame(self.win,padding=15)
        self.frame.pack(fill="both",expand=True)
        self.status = tk.StringVar(value="Ready")
        self.buttons = []
        self.cancel = threading.Event()
        self.busy = False
        self.closing = False
        self.session = None
        self.messages = queue.Queue()

    def button(self,frame,label,callback):
        b = ttk.Button(frame,text=label,command=callback)
        b.pack(side="left",padx=(0,7))
        self.buttons.append(b)

    def run(self,task,done,message):
        if self.busy:
            return
        self.busy = True
        self.cancel.clear()
        for b in self.buttons:
            b.configure(state="disabled")
        self.status.set(message)
        def work():
            try:
                result = task()
                self.messages.put((True,result))
            except Exception as exc:
                self.messages.put((False,str(exc)))
        threading.Thread(target=work,daemon=True).start()
        def poll():
            try:
                ok,data = self.messages.get_nowait()
            except queue.Empty:
                self.win.after(100,poll)
                return
            self.busy = False
            for b in self.buttons:
                b.configure(state="normal")
            if self.closing:
                self.close()
            elif not ok:
                self.status.set(f"Attempt stopped. {data}")
            else:
                try:
                    done(data)
                except Exception as exc:
                    self.status.set(f"Recording saved. {exc}")
        self.win.after(100,poll)

    def close(self):
        if self.busy:
            self.closing = True
            self.cancel.set()
            self.status.set("Stopping capture and saving the partial recording…")
            return
        self.win.destroy()


class CalibrationWindow(_Window):
    def __init__(self,parent,layout):
        super().__init__(parent,layout,"IMU calibration")
        box = self.frame
        ttk.Label(box,text="IMU calibration",font=("Segoe UI",17,"bold")).pack(anchor="w")
        ttk.Label(box,wraplength=675,justify="left",text=(
            "Cart axes are +X right, +Y forward and +Z up. Label the same axes on a removable sensor assembly before lifting it. "
            "Keep both sensors rigidly mounted. If tipping is impractical, record the level stop and both signed Z turns for fixed-pivot motion. "
            "Rolling translation requires all six gravity faces and all six signed turns. RF stays idle."
        )).pack(anchor="w",pady=(4,8))
        settings = ttk.Frame(box)
        settings.pack(anchor="w")
        old=store.read(store.profile_dir(layout)/"imu.json",{"sensors":{str(i):{"lever_m":[0.,0.,0.],"lever_sigma_m":.10} for i in (1,2)}})
        geometry=profile_geometry(old,current_survey(layout))["sensors"]
        def values(sid):return ", ".join(length(v) for v in geometry[sid]["lever_m"])
        self.imu1 = _entry(settings,0,"ISM330IS offset from RX midpoint, X,Y,Z",values("1"))
        self.imu2 = _entry(settings,1,"BMI323 offset from RX midpoint, X,Y,Z",values("2"))
        self.sigma = _entry(settings,2,"Uncertainty of each offset",length(max(p["lever_sigma_m"] for p in geometry.values())))
        self.individual=tk.BooleanVar(value=all(p.get("lever_reference")=="individual sensor" for p in geometry.values()))
        ttk.Checkbutton(settings,text="Offsets identify the individual sensor packages",variable=self.individual).grid(row=3,column=0,columnspan=2,sticky="w")
        if any(p.get("lever_reference")=="board centre proxy" for p in geometry.values()):
            ttk.Label(settings,text="Offsets default to the measured board centre. Individual chip positions remain uncertain.",wraplength=650).grid(row=4,column=0,columnspan=2,sticky="w")
        row = ttk.Frame(box)
        row.pack(fill="x",pady=7)
        self.listbox = tk.Listbox(row,exportselection=False,height=13,width=28)
        self.listbox.pack(side="left")
        self.hint = tk.StringVar()
        ttk.Label(row,textvariable=self.hint,wraplength=335,justify="left").pack(side="left",anchor="n",padx=16,pady=7)
        self.listbox.bind("<<ListboxSelect>>", lambda _:self.step_hint())
        self.records = {}
        self.refresh(0)
        self.state_path = store.profile_dir(layout)/"imu-work.json"
        if self.state_path.exists():
            saved = store.read(self.state_path)
            profile=store.read(store.profile_dir(layout)/"imu.json",{})
            if saved.get("layout_hash")==store.digest(layout) and (not saved.get("complete") or not profile.get("observable_rolling")):
                self.records = {k:v for k,v in saved.get("records",{}).items()
                                if (Path(v)/"session.json").exists()}
                self.session = Path(saved["session"])
                self.refresh(0)
        cmd = ttk.Frame(box)
        cmd.pack(anchor="w",pady=5)
        self.button(cmd,"Record selected stage",self.record)
        self.button(cmd,"Fit and save calibration",self.fit)
        ttk.Button(cmd,text="Close",command=self.close).pack(side="left")
        ttk.Label(box,textvariable=self.status,wraplength=675,justify="left").pack(anchor="w",pady=(4,0))

    def refresh(self,index):
        self.listbox.delete(0,tk.END)
        for key,label,seconds,_ in STAGES:
            self.listbox.insert(tk.END,f"{'✓' if key in self.records else '·'}  {label}   {seconds} s")
        self.listbox.selection_set(index)
        self.step_hint()

    def step_hint(self):
        selection = self.listbox.curselection()
        if selection:
            self.hint.set(STAGES[selection[0]][3])

    def record(self):
        selection = self.listbox.curselection()
        if not selection:
            return
        index = selection[0]
        key,label,seconds,hint = STAGES[index]
        if not messagebox.askokcancel(label,hint,parent=self.win):
            return
        if self.session is None:
            self.session = store.new_session(self.layout,"imu-calibration",{"axes":"right,forward,up","rf":"idle"})
        directory = self.session/f"{key}-{store.stamp()}"
        def done(_):
            report = store.read(directory/"session.json")
            if report["status"]!="complete":
                raise ValueError("Incomplete stage. Select the stage to retry.")
            self.records[key] = str(directory)
            store.write(self.state_path,dict(layout_hash=store.digest(self.layout),session=str(self.session),records=self.records))
            self.refresh(min(index+1,len(STAGES)-1))
            self.status.set(f"Recorded {label}. Raw data saved in {directory.name}.")
        self.run(lambda:capture_imu(directory,seconds*1000,self.cancel),done,f"Recording {label} for {seconds} seconds…")
        if key.startswith("turn_"):
            self.turn_cue(directory,key[5:])

    def turn_cue(self,directory,axis):
        def tones(pitch,count):
            import winsound
            for _ in range(count):
                winsound.Beep(pitch,160)
                time.sleep(.06)
        active=directory/"imu.csv"
        start=None
        phase=0
        def poll():
            nonlocal start,phase
            if not self.busy or self.closing:return
            if start is None:
                if active.exists() and active.stat().st_size>2000:
                    start=time.monotonic()
                self.status.set("Hold still. Waiting for the starting IMU samples.")
            elif phase==0 and time.monotonic()-start>=.65:
                direction={"z+":"left","z-":"right"}.get(axis,f"about {axis}")
                self.status.set(f"Turn {direction} now. Hold at the marked finish.")
                threading.Thread(target=tones,args=(1250,1),daemon=True).start()
                phase=1
            elif phase==1 and time.monotonic()-start>=4.9:
                self.status.set("Stop and hold until the recording is saved.")
                threading.Thread(target=tones,args=(760,2),daemon=True).start()
                phase=2
            if phase<2:self.win.after(80,poll)
        poll()

    def fit(self):
        try:
            if not {"idle","turn_z+","turn_z-"}.issubset(self.records):
                raise ValueError("Record the 60-second stop and both signed Z rotations first.")
            geometry = {"imu_body_m":{"1":_feet_vector(self.imu1.get(),3),"2":_feet_vector(self.imu2.get(),3)},
                        "lever_sigma_m":feet_value(self.sigma.get()) * FT,
                        "lever_reference":"individual sensor" if self.individual.get() else "board centre proxy"}
            if not 0<geometry["lever_sigma_m"]<5.:
                raise ValueError(f"Enter a positive offset uncertainty under {length(5)}.")
        except ValueError as exc:
            self.status.set(str(exc))
            return
        faces = {k[5:]:v for k,v in self.records.items() if k.startswith("face_")}
        turns = {k[5:]:v for k,v in self.records.items() if k.startswith("turn_")}
        def done(profile):
            profile.update(layout_hash=store.digest(self.layout),source_session=str(self.session))
            store.write(self.session/"imu.json",profile)
            store.write(store.profile_dir(self.layout)/"imu.json",profile)
            store.write(self.state_path,dict(layout_hash=store.digest(self.layout),session=str(self.session),
                                             records=self.records,complete=True))
            store.change_manifest(self.session,state="complete")
            self.status.set("Saved. "+("Rolling and fixed-pivot modes calibrated." if profile["observable_rolling"]
                                      else "Signed planar turns calibrated. For rolling motion collect every face and signed turn."))
        self.run(lambda:calibrate_directories(self.records["idle"],faces,turns,geometry),
                 done,"Fitting mounting rotations, separate biases, noise and relative gyro delay…")


class DriftWindow(_Window):
    def __init__(self,parent,layout):
        super().__init__(parent,layout,"RF-idle drift check")
        box = self.frame
        ttk.Label(box,text="RF-idle drift check",font=("Segoe UI",17,"bold")).pack(anchor="w")
        ttk.Label(box,wraplength=610,justify="left",text=(
            "Place the receive midpoint at a surveyed start. Start from rest. During an 8-second RF-idle recording, "
            "turn through your marked arc, stop at the finish before the last second and hold. Then measure the finish midpoint in field "
            "coordinates and read its marked heading. All three estimators receive identical start conditions. This additional motion check "
            "uses zero radar chirps and can accompany a stepped radar survey."
        )).pack(anchor="w",pady=5)
        options = ttk.Frame(box)
        options.pack(anchor="w")
        self.mode = tk.StringVar(value="fixed")
        ttk.Label(options,text="Motion constraint").grid(row=0,column=0,sticky="w")
        ttk.Combobox(options,textvariable=self.mode,values=("fixed","rolling"),state="readonly",width=20).grid(row=0,column=1)
        self.start = _entry(options,1,"Start midpoint field X,Y",", ".join([length(0)]*2))
        self.heading = _entry(options,2,"Start heading (degrees, left positive)","0")
        self.pivot = _entry(options,3,"Fixed pivot field X,Y (ft, in)","")
        self.end = _entry(options,4,"Surveyed finish midpoint field X,Y (ft, in)","")
        self.end_angle = _entry(options,5,"Surveyed finish heading (degrees, left positive)","")
        cmd = ttk.Frame(box)
        cmd.pack(anchor="w",pady=8)
        self.button(cmd,"Record from marked stop",self.record)
        self.button(cmd,"Compare at marked finish",self.score)
        ttk.Button(cmd,text="Close",command=self.close).pack(side="left")
        ttk.Label(box,textvariable=self.status,wraplength=610,justify="left").pack(anchor="w")
        self.folder = None

    def record(self):
        try:
            path = store.profile_dir(self.layout)/"imu.json"
            if not path.exists():
                raise ValueError("Complete the applicable IMU calibration first.")
            cal = store.read(path)
            mode = self.mode.get()
            if not cal.get("observable_yaw") or (mode=="rolling" and not cal.get("observable_rolling")):
                raise ValueError("The saved calibration does not cover this motion.")
            motion = dict(mode=mode,start_xy_m=_feet_vector(self.start.get(),2),heading_deg=float(self.heading.get()),
                          stop_confirmed=True,anchor_confirmed=True,height_m=self.layout.get("height_m",0.))
            if mode=="fixed":
                motion["pivot_xy_m"] = _feet_vector(self.pivot.get(),2)
        except ValueError as exc:
            self.status.set(str(exc))
            return
        if not messagebox.askokcancel("Start at rest","At the surveyed start, begin the 8-second recording. Finish and hold the marked stop before the last second.",parent=self.win):
            return
        self.session = store.new_session(self.layout,"imu-drift",{"motion":motion,"rf":"idle"})
        self.folder = self.session/"motion"
        store.write(self.session/"motion.json",motion)
        def done(_):
            self.status.set("Enter independently measured finish X,Y and heading. Then compare at the marked finish.")
        self.run(lambda:capture_imu(self.folder,8000,self.cancel),done,"Recording for 8 seconds. Turn, then hold the finish.")

    def score(self):
        try:
            if self.folder is None:
                raise ValueError("Record a fresh pass first.")
            xy = _feet_vector(self.end.get(),2)
            heading = float(self.end_angle.get())
            if not math.isfinite(heading):
                raise ValueError("Enter a finite finish heading")
        except ValueError as exc:
            self.status.set(str(exc))
            return
        def score():
            rows,session = _read(self.folder)
            if session["status"]!="complete":
                raise ValueError("This motion recording is incomplete.")
            end = min(_sensor_rows(rows,session,s)[0][-1] for s in (1,2))
            tick = int(session["imu"]["start_us"]+(end-.10)*1e6)
            motion = store.read(self.session/"motion.json")
            cal = store.read(self.session/"calibration"/"imu.json")
            ref = dict(marker_us=tick,x_m=xy[0],y_m=xy[1],yaw_deg=heading)
            result = compare_burst(self.folder,[tick],cal,motion,[ref])
            if motion["mode"]=="fixed":
                result["pivot_check"] = check_pivot(motion,xy,heading)
            store.write(self.session/"comparison.json",result)
            store.change_manifest(self.session,state="complete")
            return result
        def done(result):
            metric = result["references"][0]
            summary = []
            for name,v in metric["estimates"].items():
                summary.append(f"{name} {length(v['position_error_m'])}" if v["valid"] else f"{name} rejected ({', '.join(v['flags'])})")
            if metric.get("fusion_worse_than_best_single"):
                extra=metric["fusion_minus_better_single_m"]
                summary.append(f"Fusion exceeds the better single by {length(extra)}." if extra>=.0127
                               else "Fusion exceeds the better single by less than one displayed inch.")
            if result.get("pivot_check"):
                summary.append(result["pivot_check"]["finding"])
            self.status.set("Endpoint error  ·  "+"  ·  ".join(summary)+f"\nSaved in {self.session}.")
        self.run(score,done,"Replaying three estimators on the same MCU timeline…")


def open_wizard(parent,layout):
    return CalibrationWindow(parent,layout)


def open_drift(parent,layout):
    return DriftWindow(parent,layout)
