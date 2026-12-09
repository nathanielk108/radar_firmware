"""Five individually surveyed single-reflector placements for bearing calibration."""
import hashlib
import math
import os
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
import queue
import threading
import tkinter as tk
from tkinter import filedialog, ttk
from uuid import uuid4

from . import store
from .live_range import LiveRange
from .parked_range import load_profile
from .pose_workflow import feet_value


MARKS=(("center",15,0),("left",14,-5),("right",14,5),("check-left",15,-3),("check-right",15,3))
STAGES=tuple((name, math.degrees(math.atan2(right, forward))) for name,forward,right in MARKS)


def suggested_mark(stage):
    _,forward,right=MARKS[stage]
    return f"{forward} ft",f"{right} ft"


def survey(stage,forward,right,angle=""):
    f,x=feet_value(forward),feet_value(right)
    distance=math.hypot(x,f)
    if not all(math.isfinite(v) for v in (x,f,distance)) or f<=0 or not 0<distance<=20:
        raise ValueError("Enter finite forward and signed right tape readings within 20 ft.")
    tape_deg=math.degrees(math.atan2(x,f))
    measured=float(angle) if str(angle).strip() else tape_deg
    if not math.isfinite(measured) or abs(measured-tape_deg)>3.:
        raise ValueError("The angle and tape coordinates differ by more than 3°. Check the marked line.")
    target=STAGES[stage][1]
    if stage==0:
        if x!=0:
            raise ValueError("Place the center reflector on the cart centerline.")
    else:
        if target*tape_deg<=0:
            raise ValueError("Use the indicated side. Left offsets are negative.")
    return dict(forward_ft=f,right_ft=x,survey_range_ft=distance,angle_deg=tape_deg,
                measured_angle_deg=measured,tape_angle_deg=tape_deg,
                independent_angle_deg=measured if str(angle).strip() else None,
                angle_source="atan2(right, forward)")


def _root(layout):
    return store.profile_dir(layout)/"bearing-work"


@contextmanager
def _exclusive(layout):
    """Coordinate the standalone CLI with a running Windows calibration dialog."""
    base=_root(layout)
    base.mkdir(parents=True,exist_ok=True)
    with (base/"wizard.lock").open("a+b") as handle:
        if handle.tell()==0:
            handle.write(b"\0")
            handle.flush()
        handle.seek(0)
        try:
            if os.name=="nt":
                import msvcrt
                msvcrt.locking(handle.fileno(),msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(handle,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except OSError as exc:
            raise ValueError("Another placement is being saved. Wait for it to finish.") from exc
        yield


def new_attempt(layout):
    with _exclusive(layout):
        return _new_attempt(layout)


def _new_attempt(layout):
    saved=load_profile(store.profile_dir(layout)/"parked-range.json")
    if saved["settings"]["layout_hash"]!=store.digest(layout):
        raise ValueError("The parked range calibration belongs to another layout.")
    root=_root(layout)
    folder=root/(store.stamp()+"-"+uuid4().hex[:8])
    folder.mkdir(parents=True)
    store.write(folder/"progress.json",dict(version=1,status="training",created_utc=store.stamp(),stages=[],
                layout_hash=store.digest(layout),range_profile_id=saved["id"]))
    store.write(root/"active.json",{"attempt":folder.name})
    return folder


def active_attempt(layout):
    pointer_path=_root(layout)/"active.json"
    pointer=store.read(pointer_path,{})
    if not pointer:
        with _exclusive(layout):
            pointer=store.read(pointer_path,{})
            if not pointer:return _new_attempt(layout)
    name=pointer["attempt"]
    if Path(name).name!=name:raise ValueError("Invalid bearing calibration progress path")
    return _root(layout)/name


def _raw_identity(path):
    digests=[]
    for ch in (1,2):
        with (path/f"analog-ch{ch}.bin").open("rb") as stream:
            digests.append(hashlib.file_digest(stream,"sha256").hexdigest())
    return store.digest(digests)


def extract_groups(session,current_range_id,frozen_utc=None):
    """Replay recorded raw channels. No survey angle or reflector range enters detection."""
    session=Path(session).resolve()
    manifest=store.read(session/"manifest.json")
    if manifest.get("synthetic") or manifest.get("purpose")!="live-wall-range" or manifest.get("state")!="closed":
        raise ValueError("Choose a completed physical Run session from Live Radar.")
    session_id=manifest.get("session")
    if session_id!=session.name or not manifest.get("created_utc"):
        raise ValueError("The recording has no acquisition identity or creation time.")
    created=datetime.strptime(manifest["created_utc"],"%Y%m%dT%H%M%S.%fZ")
    if frozen_utc is not None and created<=datetime.strptime(frozen_utc,"%Y%m%dT%H%M%S.%fZ"):
        raise ValueError("Each held-out recording must start after the three-mark fit is frozen.")
    layout=store.read(session/"layout.json")
    profile=load_profile(session/"calibration"/"parked-range.json")
    if (profile["id"]!=current_range_id or profile["settings"]["layout_hash"]!=store.digest(layout) or
            manifest["layout_hash"]!=store.digest(layout)):
        raise ValueError("The recorded layout or parked range calibration differs from this attempt.")
    processor=LiveRange(profile)
    seen=set()
    all_raw=set()
    groups=[]
    reason="No complete four-window group"
    base=session/"slope-windows"
    for window in sorted(base.glob("window-*")):
        wf=store.read(window/"waveform.json",{})
        if wf.get("status")!="complete" or not wf.get("live_range"):continue
        digest=_raw_identity(window)
        if digest in all_raw:
            raise ValueError("The recording repeats identical physical scope bytes.")
        all_raw.add(digest)
        frame=processor.feed(window)
        if frame.get("windows_used")!=4:continue
        sig=frame.get("bearing_signature") or {}
        files=[Path(p).resolve() for p in frame.get("group_folders",[])]
        if (len(files)!=4 or len(set(files))!=4 or any(p.parent!=base for p in files) or
                not sig.get("valid") or sig.get("range_profile_id")!=current_range_id or
                sig.get("session_id")!=session_id or
                [Path(p).resolve() for p in sig.get("source_windows",[])]!=files):
            reason=sig.get("reason") or frame.get("reason") or "Receiver contrast unavailable"
            continue
        if any(p in seen for p in files):continue
        seen.update(files)
        groups.append(dict(signature=sig,window_folders=[p.name for p in files]))
    if not groups:
        raise ValueError("No usable independent four-window contrast. "+reason)
    return dict(session_id=session_id,folder=str(session),created_utc=manifest["created_utc"],
                window_count=len(all_raw),raw_window_digests=sorted(all_raw),groups=groups)


def _rows(stages):
    return [dict(angle_deg=placement["survey"]["angle_deg"],survey_range_ft=placement["survey"]["survey_range_ft"],
                 placement_id=placement["placement_id"],session_id=placement["session_id"],signature=g["signature"])
            for placement in stages for g in placement["groups"]]


def attach(layout,attempt,session,forward,right,angle=""):
    with _exclusive(layout):
        return _attach(layout,Path(attempt).resolve(),session,forward,right,angle)


def _attach(layout,attempt,session,forward,right,angle):
    from .bearing import freeze_bearing,validate_bearing,save_bearing
    attempt=Path(attempt)
    progress=store.read(attempt/"progress.json")
    if progress["status"] not in ("training","validation"):
        raise ValueError("This attempt is closed. Start a new calibration to collect another set.")
    if active_attempt(layout).resolve()!=attempt:
        raise ValueError("A newer calibration was started. Reopen the active calibration.")
    profile=load_profile(store.profile_dir(layout)/"parked-range.json")
    if profile["id"]!=progress["range_profile_id"] or store.digest(layout)!=progress["layout_hash"]:
        raise ValueError("The active layout or parked range reference changed. Start a new calibration.")
    stages=progress["stages"];index=len(stages)
    key=STAGES[index][0]
    measured=survey(index,forward,right,angle)
    frozen=None
    if index>=3:
        frozen=store.read(attempt/"training-frozen.json")
        if frozen["id"]!=progress["frozen_id"]:
            raise ValueError("Frozen bearing fit changed.")
        neg,pos=stages[1]["survey"]["angle_deg"],stages[2]["survey"]["angle_deg"]
        if not neg<measured["angle_deg"]<pos:
            raise ValueError("Use an interior held-out mark strictly between the two outer training angles.")
    obs=extract_groups(session,profile["id"],progress.get("frozen_utc"))
    for old in stages:
        if old["session_id"]==obs["session_id"] or set(old["raw_window_digests"]).intersection(obs["raw_window_digests"]):
            raise ValueError("This acquisition or its raw scope windows already supplied a placement. Record a fresh Run.")
    record=dict(obs,stage=key,survey=measured,placement_id=f"{attempt.name}/{key}",accepted_utc=store.stamp())
    stages.append(record)
    if len(stages)==3:
        frozen=freeze_bearing(_rows(stages))
        store.write(attempt/"training-frozen.json",frozen)
        if frozen["status"]=="frozen":
            progress.update(status="validation",frozen_utc=store.stamp(),frozen_id=frozen["id"])
        else:
            progress.update(status="unqualified",reason=frozen.get("reason","Receiver contrast fit failed"))
    if len(stages)==5:
        checked=validate_bearing(frozen,_rows(stages[3:]))
        store.write(attempt/"validation.json",checked)
        status=checked["status"]
        if status=="qualified":
            # Save the validated evidence before activating this exact model.
            if checked.get("range_profile_id")!=profile["id"]:
                raise ValueError("Validated bearing fit refers to a different parked profile.")
            save_bearing(store.profile_dir(layout)/"live-bearing.json",checked)
        progress.update(status=status,reason=checked.get("reason"),result_id=checked.get("id"))
    store.write(attempt/"progress.json",progress)
    return progress


class BearingWindow:
    def __init__(self,app):
        self.app=app
        self.layout=dict(app.layout)
        self.attempt=active_attempt(self.layout)
        self.win=tk.Toplevel(app.root)
        self.win.title("Calibrate bearing")
        self.busy=False
        self.q=queue.Queue()
        box=ttk.Frame(self.win,padding=18);box.pack(fill="both",expand=True)
        self.heading=tk.StringVar()
        ttk.Label(box,textvariable=self.heading,font=("Segoe UI Semibold",16)).pack(anchor="w")
        self.instruction=tk.StringVar()
        ttk.Label(box,textvariable=self.instruction,wraplength=560).pack(anchor="w",pady=8)
        grid=ttk.Frame(box);grid.pack(anchor="w")
        self.entries=[tk.StringVar() for _ in range(3)]
        for i,(label,var) in enumerate(zip(("Forward from RX midpoint","Right from RX midpoint (left is negative)",
                                            "Independently measured angle, optional (°)"),self.entries)):
            ttk.Label(grid,text=label).grid(row=i,column=0,sticky="w",pady=3,padx=(0,12))
            ttk.Entry(grid,textvariable=var,width=19).grid(row=i,column=1)
        self.controls=ttk.Frame(box);self.controls.pack(anchor="w",pady=9)
        self.run=ttk.Button(self.controls,text="Start live recording",command=self.start)
        self.run.pack(side="left",padx=(0,6))
        self.use=ttk.Button(self.controls,text="Use a finished recording",command=self.select)
        self.use.pack(side="left",padx=(0,6))
        self.status=tk.StringVar()
        ttk.Label(box,textvariable=self.status,wraplength=560).pack(anchor="w")
        ttk.Button(box,text="Start a new calibration",command=self.restart).pack(anchor="w",pady=(12,0))
        self.render()

    def render(self):
        state=store.read(self.attempt/"progress.json")
        n=len(state["stages"])
        open_stage=state["status"] in ("training","validation")
        self.run.configure(state="normal" if open_stage else "disabled")
        self.use.configure(state="normal" if open_stage else "disabled")
        if not open_stage:
            self.heading.set("Bearing calibration verified" if state["status"]=="qualified" else "Bearing remains unresolved")
            self.instruction.set("The calibrated bearing is available on compatible recordings." if state["status"]=="qualified"
                                 else state.get("reason") or "The receiver evidence did not pass validation.")
            self.status.set(f"{n} surveyed placements saved.")
            return
        _,a=STAGES[n];f,x=suggested_mark(n)
        self.heading.set(f"{n+1} of 5   ·   "+("Center" if not a else ("Interior " if n>=3 else "Outer ")+("left" if a<0 else "right")))
        common=("Keep the cart fixed. Set one reflector at RX height, facing the midpoint. "
                "Measure forward along the centerline and sideways at right angles. Enter the actual tape readings. ")
        note=("The fit is frozen. Reposition the reflector at this unused mark and start a fresh recording. " if n>=3 else "")
        self.instruction.set(common+note+"Aim for at least eight usable windows, then Stop. Return here to select that recording.")
        self.entries[0].set(f);self.entries[1].set(x);self.entries[2].set("")
        self.status.set("Training fit frozen." if n>=3 else "Using the existing parked empty references.")

    def start(self):
        try:
            if self.busy:return
            survey(len(store.read(self.attempt/"progress.json")["stages"]),*(e.get() for e in self.entries))
            self.app.start_live_range()
            self.win.lower(self.app.root)
        except Exception as error:self.status.set(str(error))

    def select(self):
        if self.busy:return
        try:
            self.app.idle()
            entries=tuple(e.get() for e in self.entries)
            survey(len(store.read(self.attempt/"progress.json")["stages"]),*entries)
            folder=filedialog.askdirectory(parent=self.win,title="Choose this placement’s finished live recording",
                                           initialdir=store.layout_dir(self.layout))
            if not folder:return
        except Exception as error:
            self.status.set(str(error));return
        self.busy=True;self.use.configure(state="disabled");self.run.configure(state="disabled")
        self.status.set("Checking raw receiver windows and recording identities…")
        def work():
            try:self.q.put((True,attach(self.layout,self.attempt,folder,*entries)))
            except Exception as exc:self.q.put((False,str(exc)))
        threading.Thread(target=work,daemon=True).start()
        self.win.after(80,self.poll)

    def poll(self):
        try:ok,value=self.q.get_nowait()
        except queue.Empty:
            self.win.after(80,self.poll);return
        self.busy=False
        if ok:
            self.render();self.app.note(f"Bearing calibration · {len(value['stages'])}/5 placements · {value['status']}")
        else:
            self.use.configure(state="normal");self.run.configure(state="normal");self.status.set(value)

    def restart(self):
        if self.busy:return
        try:
            self.app.idle()
            self.attempt=new_attempt(self.layout)
            self.render()
        except Exception as error:self.status.set(str(error))


def open_bearing(app):
    app.idle()
    old=getattr(app,"_bearing_wizard",None)
    if old is not None and old.win.winfo_exists():
        old.win.deiconify();old.win.lift();return old
    app._bearing_wizard=BearingWindow(app)
    return app._bearing_wizard


def main():
    import argparse
    import json
    parser=argparse.ArgumentParser(description="Use the same saved calibration attempt as the Field setup form.")
    cmd=parser.add_subparsers(dest="operation",required=True)
    cmd.add_parser("status")
    cmd.add_parser("new")
    add=cmd.add_parser("attach")
    add.add_argument("stage",choices=[key for key,_,_ in MARKS])
    add.add_argument("session",type=Path)
    add.add_argument("forward_ft",type=float,help="Measured forward distance in feet")
    add.add_argument("right_ft",type=float,help="Measured signed sideways distance in feet, negative left")
    args=parser.parse_args()
    layout=store.selected_layout()
    attempt=new_attempt(layout) if args.operation=="new" else active_attempt(layout)
    data=store.read(attempt/"progress.json")
    if args.operation=="attach":
        n=len(data["stages"])
        if data["status"] not in ("training","validation") or args.stage!=MARKS[n][0]:
            parser.error("Stage differs from the currently pending placement. Check status first.")
        data=attach(layout,attempt,args.session,args.forward_ft,args.right_ft)
    print(json.dumps(dict(attempt=str(attempt),status=data["status"],frozen_id=data.get("frozen_id"),
                     result_id=data.get("result_id"),reason=data.get("reason"),
                     accepted=[dict(stage=s["stage"],session=s["session_id"],groups=len(s["groups"]),
                                    angle_deg=s["survey"]["angle_deg"]) for s in data["stages"]]),
                     indent=2,allow_nan=False))


if __name__=="__main__":
    main()
