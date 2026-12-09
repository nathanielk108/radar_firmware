"""Local Windows operator console. All acquisition runs outside the Tk thread."""
from __future__ import annotations

import csv
import json
import math
import os
from pathlib import Path
import queue
import shutil
import sys
import threading
import time
import traceback
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk

import numpy as np
from PIL import ImageTk

from radar import VERSION, store, engine
from radar.display import render, NAVY, WHITE, MUTED, TEAL
from radar.units import length
from radar.live_view import attach_evidence,heading_presentation,window_spectrum
from radar.live_range_view import LiveRangeView
from radar.range_limit import OPERATING_RANGE_M,contains

FT=.3048
APP=Path(getattr(sys,"_MEIPASS",Path(__file__).parent))


def feet(value):
    """Accept 10, 10.25, 10' 3", or 10 ft 3 in."""
    s=str(value).strip().lower().replace("feet","ft").replace("inches","in").replace("'","ft").replace('"',"in").replace("−","-")
    if "ft" in s:
        ft,inch=s.split("ft",1)
        sign=-1 if ft.strip().startswith("-") else 1
        return (float(ft)+sign*float(inch.replace("in","").strip() or 0)/12)*FT
    if s.endswith("in"): return float(s[:-2])*FT/12
    return float(s)*FT


def form(root,title,fields,description=""):
    win=tk.Toplevel(root);win.title(title);win.transient(root);win.resizable(False,False)
    box=ttk.Frame(win,padding=18);box.pack(fill="both",expand=True)
    if description: ttk.Label(box,text=description,wraplength=520).grid(row=0,columnspan=2,sticky="w",pady=(0,12))
    vars={}
    for i,(name,value) in enumerate(fields,1):
        ttk.Label(box,text=name).grid(row=i,column=0,sticky="w",padx=(0,12),pady=3)
        v=tk.StringVar(value=str(value));vars[name]=v
        choices=next((opts for prefix,opts in (
            ("Profile (",("floor blocks","continuous IMU","poses")),
            ("Motion (",("fixed","rolling","stepped","heading")),
            ("CH1 side",("right","left")),
            ("Geometry measurements verified",("yes","no"))) if name.startswith(prefix)),None)
        widget=ttk.Combobox(box,textvariable=v,values=choices,state="readonly",width=30) if choices else ttk.Entry(box,textvariable=v,width=32)
        widget.grid(row=i,column=1,sticky="ew")
    result=[]
    def commit():
        result.append({k:v.get().strip() for k,v in vars.items()});win.destroy()
    row=len(fields)+1
    ttk.Button(box,text="Cancel",command=win.destroy).grid(row=row,column=0,sticky="w",pady=(12,0))
    ttk.Button(box,text="Continue",style="Accent.TButton",command=commit).grid(row=row,column=1,sticky="e",pady=(12,0))
    win.bind("<Return>",lambda _:commit());win.bind("<Escape>",lambda _:win.destroy())
    win.grab_set();root.wait_window(win)
    return result[0] if result else None


class Console:
    def __init__(self,root):
        self.root=root; root.title("Field Cart  |  Radar mapper");root.geometry("1210x800");root.minsize(900,650)
        self.layout=store.selected_layout()
        self.messages=queue.Queue();self.cancel=threading.Event();self.pause=threading.Event()
        self.busy=False;self.path=None;self.snap=None;self.raw=None;self.camera=None;self.study=None
        self.published=[];self.image=None;self.request=None;self.replay_mode=False
        self.heading=None;self.heading_motion=None;self.heading_folder=None
        self.heading_dirty=False;self.heading_draw_s=0.;self.heading_paints=0
        self.rf_time=None;self.map_time=None;self.rf_kind="";self.rf_clock="";self.last_status_refresh=0.
        self.mapper=None;self.active_key=None;self.devices={};self.last_error=""
        self.active_stream=False
        self.last_render=0;self.status=tk.StringVar(value="Ready");self.device=tk.StringVar(value="Devices unchecked")
        self.info=tk.StringVar(value="No capture open");self.summary=tk.StringVar(value="")
        self.style=self._style()
        head=tk.Frame(root,bg=NAVY,padx=18,pady=12);head.pack(fill="x")
        tk.Label(head,text="Field Cart",font=("Segoe UI Semibold",23),fg=WHITE,bg=NAVY).pack(side="left")
        tk.Label(head,text="Radar",font=("Segoe UI",17),fg=MUTED,bg=NAVY).pack(side="left",padx=(9,0),pady=(5,0))
        tk.Label(head,textvariable=self.status,font=("Segoe UI Semibold",11),bg=NAVY,fg=TEAL).pack(side="right")
        body=ttk.Frame(root,padding=(15,8));body.pack(fill="both",expand=True)
        nav=ttk.Frame(body);nav.pack(fill="x",pady=(0,8))
        self.run_button=ttk.Button(nav,text="▶  Run",style="Run.TButton",command=lambda:self.safe(self.start_live_range))
        self.run_button.pack(side="left",padx=(0,7))
        self.pause_button=ttk.Button(nav,text="Pause",state="disabled",command=self.toggle)
        self.pause_button.pack(side="left",padx=(0,6))
        self.stop_button=ttk.Button(nav,text="Stop",state="disabled",command=self.stop)
        self.stop_button.pack(side="left")
        for caption,cmd in [("Open recording",self.open_recording),("Check devices",self.discover)]:
            ttk.Button(nav,text=caption,command=lambda fn=cmd:self.safe(fn)).pack(side="right",padx=(6,0))
        self.nb=ttk.Notebook(body);self.nb.pack(fill="both",expand=True)
        self.live=ttk.Frame(self.nb,padding=(8,10));self.field=ttk.Frame(self.nb,padding=15);self.logtab=ttk.Frame(self.nb,padding=10)
        self.range_view=LiveRangeView(self.nb)
        for tab,name in [(self.range_view,"  Live radar  "),(self.live,"  Field map  "),(self.field,"  Field setup  "),(self.logtab,"  Session log  ")]:self.nb.add(tab,text=name)
        line=ttk.Frame(self.live);line.pack(fill="x")
        ttk.Button(line,text="Scan field",command=lambda:self.safe(self.start)).pack(side="left",padx=(0,6))
        ttk.Button(line,text="Export map",command=lambda:self.safe(self.export)).pack(side="right",padx=5)
        ttk.Label(line,textvariable=self.info,wraplength=900).pack(side="left",fill="x",expand=True)
        self.variant=tk.StringVar(value="Average")
        switch=ttk.Combobox(line,textvariable=self.variant,values=("Average","Residual","Floor ratio","Raw","Coverage","Age"),width=12,state="readonly")
        switch.pack(side="right");switch.bind("<<ComboboxSelected>>",lambda _:self.draw())
        ttk.Button(line,text="Compare peaks",command=lambda:self.safe(self.peaks)).pack(side="right",padx=5)
        self.canvas=tk.Canvas(self.live,bg=NAVY,highlightthickness=0);self.canvas.pack(fill="both",expand=True,pady=8)
        self.canvas.bind("<Configure>",lambda _:self.draw())
        ttk.Label(self.live,textvariable=self.summary,wraplength=1130).pack(anchor="w")
        self.summary.set("Operating range 0–20 ft  ·  Field origin at the surveyed start  ·  Hatched cells have inadequate coverage.")
        self.details=tk.StringVar(value="")
        ttk.Label(self.live,textvariable=self.details,wraplength=1130).pack(anchor="w")
        self.imu_line=tk.StringVar(value="Dual IMU · waiting for a recorded train")
        ttk.Label(self.live,textvariable=self.imu_line,wraplength=1130).pack(anchor="w")
        self.freshness=tk.StringVar(value="Heading, receiver evidence and field map updates are timestamped independently.")
        ttk.Label(self.live,textvariable=self.freshness,wraplength=1130).pack(anchor="w")
        self.log=tk.Text(self.logtab,height=15,wrap="word",font=("Consolas",10),bg=NAVY,fg=WHITE,padx=12,pady=12)
        self.log.pack(fill="both",expand=True)
        opts=ttk.Frame(self.logtab);opts.pack(fill="x",pady=6)
        ttk.Button(opts,text="Run synthetic turn",command=lambda:self.safe(self.demo)).pack(side="left")
        ttk.Button(opts,text="Replay field checks",command=lambda:self.safe(self.replay_placements)).pack(side="left",padx=5)
        ttk.Button(opts,text="Replay with injected faults",command=lambda:self.safe(lambda:self.open_recording(True))).pack(side="left",padx=5)
        ttk.Button(opts,text="Measured RX report",command=lambda:self.safe(self.measured_report)).pack(side="left",padx=5)
        ttk.Button(opts,text="Open data folder",command=lambda:self.safe(self.open_data)).pack(side="left")
        self._field()
        ttk.Label(body,textvariable=self.device,wraplength=1150).pack(anchor="w",pady=(8,0))
        self.root.after(40,self.poll);self.root.protocol("WM_DELETE_WINDOW",self.close)
        self.root.after(1800,self.idle_battery)
        self.note(f"Field Cart {VERSION} · {self.layout['id']} · {store.ROOT}")

    def _style(self):
        s=ttk.Style();s.theme_use("clam")
        s.configure(".",font=("Segoe UI",10),background="#eef3f2",foreground="#17313b")
        s.configure("TButton",padding=(12,7),background="#f6f9f8",foreground="#193944",borderwidth=1,
                    bordercolor="#b8ccca",lightcolor="#f6f9f8",darkcolor="#f6f9f8",focuscolor="#6a9994")
        s.map("TButton",background=[("active","#e1eeec")],foreground=[("disabled","#748682")])
        s.configure("Accent.TButton",background="#176d69",foreground="white")
        s.configure("Run.TButton",padding=(22,8),font=("Segoe UI Semibold",12),background="#08685f",foreground="#ffffff",
                    bordercolor="#08685f",lightcolor="#08685f",darkcolor="#08685f",focuscolor="#a5dcd3")
        s.map("Run.TButton",background=[("disabled","#d8e3e1"),("active","#09594f")],foreground=[("disabled","#687a78")])
        s.configure("TNotebook",background="#eef3f2",borderwidth=0,tabmargins=(0,0,0,0))
        s.configure("TNotebook.Tab",padding=(13,7),background="#e3ebe9",foreground="#47615e",borderwidth=0)
        s.map("TNotebook.Tab",background=[("selected","#153440"),("active","#d9e6e2")],
              foreground=[("selected","#f2f8f7")])
        return s

    def _field(self):
        self.field.columnconfigure(1,weight=1)
        self.layout_title=tk.StringVar(value=self.layout["id"])
        ttk.Label(self.field,textvariable=self.layout_title,font=("Segoe UI Semibold",17)).grid(row=0,columnspan=2,sticky="w",pady=(0,12))
        commands=[
            ("Layout & channels",self.setup,"Receiver order, measured offsets, cart and horn orientation, probe settings."),
            ("Survey antenna mount",self.survey_mount,"Record the receiver baseline and horn opening on the current rigid mount."),
            ("Hardware background",self.calibrate,"Three parked clear directions, 64 chirps each. Reuse the profile with this mount."),
            ("Parked wall check",self.parked_wall,"Measure a stationary scene on both receivers with the saved empty reference and compare local peaks."),
            ("Calibrate bearing",self.calibrate_bearing,"Use one reflector at surveyed marks to qualify forward distance, side distance and angle."),
            ("Reflector calibration",self.calibrate,"Six fit marks, one restart repeat and two held-out checks. Enter one tape reading per mark."),
            ("Calibrate both IMUs",self.imu,"RF idle. Stationary baseline, gravity orientations and signed turns."),
            ("Outdoor acceptance",self.open_study,"Ten validation passes, then six matched-delay angular checks. Optional exterior-wall study."),
            ("RF-idle drift check",self.drift,"Compare both single-sensor solutions and fusion on the same independently measured motion."),
            ("Camera tracking",self.camera_setup,"Optional fixed camera. Two printed coplanar tags provide field anchors across recorder gaps."),
            ("Operator card",self.card,"Wiring, one-tape ground marks, scan motion, counts and recovery. Printable offline.")]
        for i,(name,cmd,desc) in enumerate(commands,1):
            ttk.Button(self.field,text=name,command=lambda f=cmd:self.safe(f),width=23).grid(row=i,column=0,sticky="ew",padx=(0,14),pady=4)
            ttk.Label(self.field,text=desc,wraplength=730).grid(row=i,column=1,sticky="w")
        self.progress=ttk.Label(self.field,text="",wraplength=1020);self.progress.grid(row=len(commands)+1,columnspan=2,sticky="w",pady=7)
        self.update_field()

    def survey_mount(self):
        self.idle()
        from radar.survey_form import open_survey
        open_survey(self,form,feet)

    def parked_wall(self):
        self.idle()
        from radar.parked_form import open_parked
        open_parked(self)

    def calibrate_bearing(self):
        self.idle()
        from radar.bearing_form import open_bearing
        open_bearing(self)

    def start_live_range(self,replay_path=None):
        from radar.live_range_workflow import run_stream
        self.idle()
        self.nb.select(self.range_view)
        self.range_view.reset()
        self.range_view.set_status("Replaying" if replay_path else "Acquiring","Waiting for the first receiver window")
        self.active_stream=True
        self.replay_mode=replay_path is not None
        def record():
            self.path=run_stream(self.layout,self.pause,self.cancel,
                lambda frame:self.messages.put(("live_range_frame",frame)),
                lambda msg:self.messages.put(("log",msg)),replay_path=replay_path)
        self.run("Replaying live radar" if replay_path else "Connecting to radar",record)

    def replay_placements(self):
        from radar.live_range_workflow import replay_placements
        self.idle();self.nb.select(self.range_view);self.range_view.reset()
        self.replay_mode=True;self.active_stream=True
        self.range_view.set_status("Replaying","Separate recorded placements")
        self.run("Replay",lambda:replay_placements(self.layout,self.pause,self.cancel,
             lambda f:self.messages.put(("live_range_frame",f)),lambda s:self.messages.put(("log",s))))

    def update_field(self):
        rec=store.read(store.evidence_dir(self.layout),{"records":{}})["records"]
        self.layout_title.set(self.layout["id"])
        bg=sum(k.startswith("bg") for k in rec)
        waiting=[s for s in store.stages(self.layout) if s["key"] not in rec]
        step=("Next: "+waiting[0]["label"]) if waiting else "Stationary program recorded"
        profile=store.profile_dir(self.layout)
        checked=store.read(profile/"receiver.json",{}) or store.read(profile/"block-receiver.json",{})
        qualification=""
        if checked:
            result=checked.get("range_valid",[False,False])
            qualification="\nHeld-out range check   "+"   ·   ".join(f"CH{i+1} {'qualified' if ok else 'unresolved'}" for i,ok in enumerate(result))
            qualification+=f"   ·   Relative phase {'qualified' if checked.get('phase_valid') else 'unresolved'}"
        self.progress.configure(text=f"{step}   ·   {bg}/3 clear views   ·   {len(rec)-bg}/9 reflector trains   ·   {len(waiting)} stationary recordings remaining{qualification}\n{profile}")

    def safe(self,fn):
        try: return fn()
        except Exception as e:
            self.note(str(e));messagebox.showerror("Field Cart",str(e),parent=self.root)

    def idle(self):
        if self.busy: raise ValueError("Finish or stop the active operation first.")

    def note(self,msg):
        self.log.insert("end",time.strftime("%H:%M:%S")+"  "+str(msg)+"\n");self.log.see("end")

    def run(self,title,fn):
        self.idle();self.busy=True;self.last_error="";self.cancel.clear();self.pause.clear();self.status.set(title)
        self.run_button.configure(state="disabled")
        self.pause_button.configure(state="normal",text="Pause")
        self.stop_button.configure(state="normal")
        def work():
            try: fn()
            except Exception as e:
                self.messages.put(("error",str(e),traceback.format_exc()))
            finally: self.messages.put(("done",))
        threading.Thread(target=work,daemon=True).start()

    def poll(self):
        try:
            while True:
                item=self.messages.get_nowait();kind=item[0]
                if kind=="log": self.note(item[1]);self.info.set(item[1])
                elif kind=="imu":
                    self.imu_line.set(item[1])
                elif kind=="heading":
                    _,state,motion,folder=item
                    self.heading=state;self.heading_motion=motion;self.heading_folder=folder;self.heading_dirty=True
                    self.imu_line.set(state.get("display","Native IMU heading unavailable"))
                elif kind=="reset_live":
                    _,self.snap=item
                    self.heading=None;self.heading_motion=None;self.heading_folder=None;self.raw=None
                    self.rf_time=self.map_time=None;self.heading_dirty=False;self.heading_paints=0
                    self.imu_line.set("Dual IMU · waiting for this train's native samples")
                    self.draw()
                elif kind=="devices":
                    self.devices=item[1];power=self.devices.get("power") or {}
                    self.device.set(f"Board {', '.join(self.devices.get('board_ports',[])) or 'unavailable'}   ·   "+
                        " / ".join(v["idn"] for v in self.devices.get("scopes",[]))+
                        (f"   ·   Battery {power['vbat_mv']/1000:.3f} V   ·   Charge {power.get('ichg_ma','?')} mA   ·   Fault {power.get('fault','?')}" if "vbat_mv" in power else "")+
                        f"   ·   {shutil.disk_usage(store.ROOT.parent).free/2**30:.1f} GiB free")
                    self.note(self.device.get()+"  "+" ".join(self.devices.get("errors",[])))
                elif kind=="parked_result":
                    from radar.parked_form import show_result
                    show_result(self,item[1],item[2])
                elif kind=="live_range_frame":
                    self.range_view.push(item[1])
                    if self.active_stream and not self.pause.is_set() and not self.cancel.is_set():
                        self.status.set("Replay" if self.replay_mode else "Running")
                    elif self.pause.is_set():self.range_view.set_status("Paused")
                elif kind=="frame":
                    self.snap,self.raw,info,meta=item[1:]
                    if meta:
                        self.rf_kind=meta["kind"];clock=meta.get("bounds")
                        self.rf_time=float(clock[0]) if clock else time.perf_counter()
                        self.rf_clock=meta.get("age_source","Scope sample" if self.rf_kind=="raw IF" else "Newest joined chirp" if self.rf_kind=="radar" else "Board marker") if clock else "Receipt"
                        if meta.get("new_field_map"):
                            self.map_time=self.rf_time
                    self.info.set(info);self.draw()
                    if meta: self.record_display(meta)
                elif kind=="ask":
                    _,title,fields,desc,slot,event=item
                    slot.append(form(self.root,title,fields,desc));event.set()
                elif kind=="finish":
                    if self.study:
                        self.study["on_finished"](item[1],item[2]);self.study=None
                elif kind=="error":
                    self.last_error=item[1];self.note(item[2]);self.info.set(item[1])
                    if self.active_stream:self.range_view.set_status("Acquisition stopped",item[1])
                elif kind=="done":
                    self.busy=False;self.status.set("Stopped" if self.cancel.is_set() else "Ready")
                    if self.active_stream and not self.last_error:self.range_view.set_status("Replay finished" if self.replay_mode else "Stopped")
                    self.active_stream=False
                    self.run_button.configure(state="normal");self.pause_button.configure(state="disabled",text="Pause");self.stop_button.configure(state="disabled")
                    self.safe(self.update_field)
        except queue.Empty: pass
        except Exception as e: self.note(traceback.format_exc());self.info.set(str(e))
        now=time.perf_counter()
        if self.heading_dirty and now-self.heading_draw_s>=.10:
            self.draw()
        if now-self.last_status_refresh>.20:
            self.last_status_refresh=now
            if self.replay_mode:
                self.freshness.set("Replay · recorded heading and IF observations · ages derive from recorded clocks")
            else:
                receipt=(self.heading or {}).get("received_host_s")
                hdr=f"IMU receipt {max(0.,now-receipt):.2f} s ago" if receipt is not None else "Heading awaiting input"
                rf=(f"{self.rf_kind} · {self.rf_clock} age {'≤ ' if self.rf_clock!='Receipt' else ''}{max(0.,now-self.rf_time):.2f} s" if self.rf_time is not None else "IF awaiting input")
                field=(f"last registered radar {max(0.,now-self.map_time):.2f} s ago" if self.map_time is not None else "No new registered field return")
                self.freshness.set("   ·   ".join((hdr,rf,field)))
        self.root.after(40,self.poll)

    def record_display(self,meta):
        self.canvas.update_idletasks()
        now=time.perf_counter()
        event=dict(display_host_s=now,burst=meta["folder"],kind=meta["kind"],first_to_display_s=now-meta["start"],
                   new_field_map=bool(meta.get("new_field_map")),heading_paints=self.heading_paints)
        if meta.get("bounds"):
            lo,hi=meta["bounds"];event.update(age_lower_s=max(0,now-hi),age_upper_s=max(0,now-lo),
                age_source=meta.get("age_source","Joined chirp" if meta["kind"]=="radar" else "Board marker"))
        self.published.append(event)
        path=Path(meta["session"])
        with (path/"display.jsonl").open("a",encoding="utf8") as f: f.write(json.dumps(event)+"\n")
        updates=[e for e in self.published if e["kind"]==meta["kind"]]
        ages=[e["age_upper_s"] for e in updates if "age_upper_s" in e]
        nmap=sum(e["new_field_map"] for e in self.published)
        msg=f"{len(updates)} {meta['kind']} updates   ·   {nmap} field-map updates   ·   First {updates[0]['first_to_display_s']:.2f} s"
        if len(updates)>1:
            dt=now-updates[0]["display_host_s"];msg+=f"   ·   {(len(updates)-1)/max(.001,dt):.2f} Hz"
        if ages: msg+=f"   ·   {event.get('age_source','Data')} age ≤ {ages[-1]:.2f} s   ·   p95 ≤ {np.percentile(ages,95):.2f} s"
        self.summary.set(msg)

    def map_presentation(self):
        result=heading_presentation(self.snap,self.heading,self.heading_motion)
        if result is not None and self.heading and self.busy and not self.replay_mode:
            received=self.heading.get("received_host_s")
            if received is None or time.perf_counter()-received>1.:
                result=dict(result,pose_stale=True)
        return result

    def draw(self):
        w,h=self.canvas.winfo_width(),self.canvas.winfo_height()
        if w<100 or h<100:return
        presentation=self.map_presentation()
        pic=render(presentation,(w,h),self.variant.get(),self.raw,self.info.get(),heading=self.heading)
        self.image=ImageTk.PhotoImage(pic);self.canvas.delete("all");self.canvas.create_image(0,0,image=self.image,anchor="nw")
        if self.snap is not None and hasattr(self,"details"):
            s=self.snap;measured=s.get("measured_width_m")
            values=[] if measured is None else [float(x) for x in np.atleast_1d(measured).ravel() if isinstance(x,(float,int,np.number)) and np.isfinite(x)]
            mw=" / ".join(length(v) for v in values) if values else "unmeasured"
            nominal=length(s["nominal_resolution_m"]) if s.get("nominal_resolution_m") else "unavailable on this window"
            self.details.set(f"0–20 ft per look   ·   Nominal resolution {nominal}   ·   Measured peak width {mw}   ·   Grid spacing {length(s['pixel_m'])}   ·   {s['mode']}")
        elif hasattr(self,"details"):self.details.set("")
        if self.heading_dirty:
            self.heading_dirty=False;self.heading_paints+=1;self.heading_draw_s=time.perf_counter()
            # One paint event records one independently displayed heading. The
            # radar update counter changes only on newly acquired IF.
            if not self.replay_mode and self.heading_folder and self.heading:
                p=Path(self.heading_folder)
                if p.is_dir():
                    with (p/"heading-display.jsonl").open("a",encoding="utf8") as f:
                        f.write(json.dumps(dict(mcu_tick_us=self.heading.get("mcu_tick_us"),
                            heading_paint_host_s=self.heading_draw_s,valid=self.heading.get("valid",False),
                            received_host_s=self.heading.get("received_host_s"),if_registered=False))+"\n")

    def open_data(self):
        store.ROOT.mkdir(parents=True,exist_ok=True);os.startfile(store.ROOT)

    def discover(self):
        from radar.capture import discover
        self.run("Checking devices",lambda:self.messages.put(("devices",discover())))

    def idle_battery(self):
        # Synchronous short CDC transaction on the Tk thread. A Start click
        # cannot open a train halfway through this idle-only telemetry read.
        try:
            if not self.busy and self.root.grab_current() is None:
                from radar.capture import _open_port,_power,_ports
                ports=_ports()
                self.devices["board_ports"]=ports
                if len(ports)!=1:return
                with _open_port() as port:
                    reading=_power(port)
                if reading:
                    self.devices["power"]=reading
                    self.device.set(f"{self.devices['board_ports'][0]}   ·   Battery {reading['vbat_mv']/1000:.3f} V   ·   Battery charge {reading['ichg_ma']} mA   ·   USB input {reading.get('ibus_ma','?')} mA   ·   Fault {reading['fault']}   ·   Updated {time.strftime('%H:%M:%S')}")
        except (OSError,RuntimeError,ValueError,KeyError) as e:
            self.device.set(f"Idle battery reading unavailable · {e}")
        finally:
            self.root.after(15000,self.idle_battery)

    def setup(self):
        self.idle();l=self.layout
        def vec(v):return ", ".join(length(x) for x in v)
        fields=[("Layout ID",l["id"]),("CH1 side (right / left)","right" if l["rx_m"][0][0]>0 else "left"),
            ("RX center spacing (in)",round(np.linalg.norm(np.subtract(*l["rx_m"]))/0.0254,3)),
            ("Baseline angle from cart right (deg)",l["baseline_deg"]),
            ("RX midpoint height (ft)",length(l["height_m"])),("Horn landmark x,y,z offsets (ft)",vec(l["tx_m"])),
            ("Horn pointing right (degrees)",l["horn_deg"]),("Beam half-angle (degrees)",l["half_beam_deg"]),
            ("Left / right ray (degrees)",f"{l['left_deg']}, {l['right_deg']}"),
            ("Probe factor, span V, offset V",f"{l['probe_ratio']}, {l['span_v']}, {l['offset_v']}"),
            ("Mount / gain / cables / horn model",l["mount"]),
            ("CH2 voltage span, offset (V)",f"{l.get('ch2_span_v',l['span_v'])}, {l.get('ch2_offset_v',l['offset_v'])}"),
            ("Geometry measurements verified (yes/no)","yes" if l.get("geometry_measured") else "no")]
        r=form(self.root,"Cart layout",fields,"Measure from the physical RX midpoint. x is cart right, y forward and z up. Enter approximate horn mount offsets. Saving changed hardware creates a new layout revision.")
        if not r:return
        vals=list(r.values());name,side=vals[:2]
        if side.lower() not in ("left","right"): raise ValueError("CH1 side must be left or right.")
        sep=float(vals[2])*.0254;angle=math.radians(float(vals[3]));side_sign=1 if side.lower()=="right" else -1
        right=side_sign*sep*.5*np.array([math.cos(angle),math.sin(angle),0])
        tx=[feet(v) for v in vals[5].split(",")];L,R=map(float,vals[8].split(","))
        ratio,span,off=map(float,vals[9].split(","))
        if len(tx)!=3 or sep<=0 or not (-89<L<0<R<89) or span<=0 or ratio<=0:raise ValueError("Check the layout dimensions and ray angles.")
        new=dict(l,id=name,rx_m=[right.tolist(),(-right).tolist()],tx_m=tx,height_m=feet(vals[4]),plane_z_m=feet(vals[4]),
                 horn_deg=float(vals[6]),half_beam_deg=float(vals[7]),baseline_deg=float(vals[3]),left_deg=L,right_deg=R,
                 probe_ratio=ratio,span_v=span,offset_v=off,mount=vals[10],geometry_measured=vals[12].lower()=="yes",
                 channel_map=["CH1 J14B "+side,"CH2 J14A "+("left" if side=="right" else "right")])
        ch2span,ch2off=map(float,vals[11].split(","))
        if ch2span<=0:raise ValueError("CH2 voltage span must be positive.")
        for k,val,shared in (("ch2_span_v",ch2span,span),("ch2_offset_v",ch2off,off)):
            if val!=shared:new[k]=val
            else:new.pop(k,None)
        self.layout=store.save_layout(new);self.mapper=None;self.update_field()

    def scope_args(self):
        return dict(mode="analog",**{k:self.layout[k] for k in ("probe_ratio","span_v","offset_v","ch2_span_v","ch2_offset_v") if k in self.layout})

    def imu(self):
        self.idle()
        from radar.pose_workflow import open_wizard
        open_wizard(self.root,self.layout)

    def drift(self):
        self.idle()
        from radar.pose_workflow import open_drift
        open_drift(self.root,self.layout)

    def open_study(self):
        self.idle()
        from radar.study import open_study
        open_study(self.root,self.layout,self.start)

    def card(self):
        p=APP/"Outdoor operator card.html";os.startfile(p)

    def measured_report(self):
        p=store.profile_dir(self.layout)/"Centre reflector measurements.html"
        if not p.exists():raise ValueError("This layout has no measured center-reflector report yet.")
        os.startfile(p)

    def peaks(self):
        from radar.target_coordinates import registered_targets,coordinate_text
        displayed=self.map_presentation()
        targets=registered_targets(displayed) if displayed else []
        if targets:
            win=tk.Toplevel(self.root);win.title("Registered targets at measured cart pose")
            box=ttk.Frame(win,padding=14);box.pack(fill="both",expand=True)
            for index,target in enumerate(targets,1):
                ttk.Label(box,text=f"P{index}     "+coordinate_text(target)).pack(anchor="w",pady=2)
            return
        cmp=(self.snap or {}).get("peak_comparison")
        context="Original calibration"
        if not cmp and self.path and not self.busy:
            from radar.block_range import live_view
            p=Path((self.snap or {}).get("source",self.path))
            if not (p/"capture.json").exists():
                bursts=sorted(p.glob("burst-*"))
                p=bursts[-1] if bursts else p
            if (p/"capture.json").exists() and (p.parent/"layout.json").exists():
                layout=store.read(p.parent/"layout.json")
                reference=store.profile_dir(layout)
                comparison=live_view(layout,p,reference)
                cmp=(comparison or {}).get("peak_comparison")
                context="Current compatible three-view background"
        if not cmp:raise ValueError("No matched empty records are available for this block and these instrument settings.")
        win=tk.Toplevel(self.root);win.title("Peak comparison with empty records");win.geometry("1030x480")
        box=ttk.Frame(win,padding=12);box.pack(fill="both",expand=True)
        ttk.Label(box,text=f"{cmp.get('reference_count',3)} matched empties · 0–20 ft · full-spectrum peaks · signed residuals in V² · matching radius {length(cmp['cell_m'])}").pack(anchor="w")
        cols=("rx","spectrum","range","level","prom","empty","gap","compare")
        table=ttk.Treeview(box,columns=cols,show="headings")
        for k,h,w in zip(cols,("RX","Spectrum","Range","Height","Prominence","Control match","Nearest control","vs. reference"),(55,92,95,125,120,90,115,145)):
            table.heading(k,text=h);table.column(k,width=w,anchor="center")
        scrollbar=ttk.Scrollbar(box,command=table.yview);table.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right",fill="y");table.pack(fill="both",expand=True,pady=8)
        for ch,row in enumerate(cmp["channels"],1):
            if not row["valid"]:
                table.insert("","end",values=(f"CH{ch}","Clipped","—","—","—","—","—","—"));continue
            for pk in row["peaks"]:
                distance=pk.get("display_range_m",pk["apparent_m"])
                if not contains(distance):continue
                neighbors=[v for v in pk["nearest_empty_peaks"] if v]
                near=min(neighbors,key=lambda r:abs(r["offset_m"])) if neighbors else None
                near_distance=near["apparent_m"]-row.get("calibration_offset_m",0.) if near else None
                near_text="—" if near_distance is None else length(near_distance) if contains(near_distance) else "Outside view"
                residual=pk["kind"]=="residual"
                level=f"{pk['residual_v2']:+.3g} V²" if residual else f"{pk['level_db']:+.2f} dB"
                prom=f"{pk['prominence_v2']:.3g} V²" if residual else f"{pk['prominence_db']:.2f} dB"
                compare=f"{pk['above_floor_db']:+.2f} dB vs mean" if residual else f"{pk['vs_strongest_empty_within_cell_db']:+.2f} dB vs max"
                kind="Floor ratio" if pk["kind"]=="excess" else pk["kind"].capitalize()
                table.insert("","end",values=(f"CH{ch}",kind,length(distance),level,prom,
                     "Absent" if pk["no_empty_peak_one_cell"] else "Present",near_text,compare))

    def camera_setup(self):
        self.idle()
        if self.camera:
            self.camera.stop.set();self.camera=None;self.note("Camera stopped");return
        r=form(self.root,"Printed marker tracking",[("Camera device",0),("Printed black square side (in)",5)],
               "Print both tags from the operator card. Keep the camera fixed. Align tag 0 with field forward and tag 1 directly above the receiver midpoint with its top edge forward. Both tags must be horizontal at the same height. Verify against a second tape mark.")
        if r:
            from radar.optical import OpticalTrack
            self.camera=OpticalTrack(float(list(r.values())[1])*.0254,int(list(r.values())[0]))
            self.root.after(1800,lambda:self.note(self.camera.status if self.camera else "Camera off"))

    def calibrate(self):
        self.idle();records=store.read(store.evidence_dir(self.layout),{"records":{}})["records"]
        all_stages=store.stages(self.layout);pending=[s for s in all_stages if s["key"] not in records]
        if not pending:
            if not messagebox.askyesno("Recalibrate","Archive the current profile and start an operator-requested recalibration?",parent=self.root):return
            base=store.profile_dir(self.layout);target=base.parent/("calibration-archive-"+store.stamp())
            target.mkdir()
            for p in base.iterdir():
                if p.is_file() and not p.name.startswith("imu") and p.name!="mount-survey.json":shutil.move(str(p),str(target/p.name))
            pending=all_stages
        stage=pending[0];k=stage["key"]
        userft={"cn":10,"cf":20,"ln":10,"lf":20,"rn":10,"rf":20,"checkL":13,"checkR":"16 ft 6 in"}
        if stage["kind"]=="background":
            text=f"{stage['label']}. Remove reflectors. Point the entire cart in a different clear direction, then park. Keep both IF probes and all cables fixed. Capture 64 chirps."
            if not messagebox.askokcancel("Hardware background",text,parent=self.root):return
            distance=height=0.
        elif k=="repeat":
            if not messagebox.askokcancel("Restart repeat","Leave the reflector on the center near mark. Park at the original heading for a second 64-chirp train.",parent=self.root):return
            distance=records["cn"]["distance_m"];height=records["cn"]["height_m"]
        else:
            start_r=feet(userft[k]);theta=math.radians(stage["bearing_deg"])
            offsets=f"{length(start_r*math.cos(theta))} ahead and {length(abs(start_r*math.sin(theta)))} {'left' if theta<0 else 'right'}"
            r=form(self.root,stage["label"],[("Actual tape reading (ft or ft/in)",userft[k]),("Reflector height above RX (ft)",0)],
                f"Park at the marked start pose. From the RX midpoint go {offsets}. The marked ray is {stage['bearing_deg']:+g}°. Enter your actual slant reading, then retract the tape. Capture 64 chirps.")
            if not r:return
            distance,height=map(feet,r.values())
            if distance<=abs(height):raise ValueError("Tape reading must exceed the height difference.")
        def work():
            from radar.capture import capture_burst
            path=store.new_session(self.layout,"cal-"+k,dict(stage=stage,tape_distance_m=distance,height_difference_m=height))
            self.path=path;p=path/"burst-0001"
            try:
                m=capture_burst(p,64,1000,self.cancel,**self.scope_args())
                store.add_burst(path,p,pass_id=k,time_s=0,accepted=m["accepted"],independent_anchor=True)
                if m["accepted"]==64 and not any(v.get("block_only") for v in records.values()):
                    store.finish_stage(self.layout,stage,p,distance,height)
                else:
                    from radar.block_range import process_stage
                    process_stage(self.layout,stage,p,distance,height)
                store.change_manifest(path,state="complete")
                self.messages.put(("log",f"{stage['label']} saved · {m['accepted']}/64 chirp joins · {path.name}"))
            except Exception:
                store.change_manifest(path,state="partial");raise
        self.run(stage["label"],work)

    def toggle(self):
        if not self.busy:return
        if self.pause.is_set():self.pause.clear();self.status.set("Acquiring");self.pause_button.configure(text="Pause")
        else:self.pause.set();self.status.set("Pausing after this window");self.pause_button.configure(text="Resume")
        if self.active_stream:self.range_view.set_status("Paused" if self.pause.is_set() else "Acquiring")

    def stop(self):
        if self.busy:
            self.cancel.set();self.pause.clear();self.status.set("Finishing recording")
            if self.active_stream:self.range_view.set_status("Stopping")

    def ask_worker(self,title,fields,desc):
        slot=[];done=threading.Event();self.messages.put(("ask",title,fields,desc,slot,done))
        while not done.wait(.1):
            if self.cancel.is_set():return None
        return slot[0]

    def start(self,spec=None):
        self.idle();spec=spec or {}
        fields=[("Scene / field frame ID",spec.get("scene_id","field-1")),
            ("Motion (fixed / rolling / stepped / heading)","stepped" if spec.get("stepped") else "fixed" if spec else "heading"),
                ("RX midpoint x,y at first mark (ft)","0, 0"),("First heading, positive right (deg)",(-20 if spec.get("direction")=="CW" else 20) if spec else 0),
                ("Pivot field x,y (ft, fixed / stepped)",""),("Sweep angle (deg)",40),
                ("Reference positions",spec.get("n_positions",64)),("Chirps per moving burst (2–7)",4),
                ("Profile (poses / floor blocks / continuous IMU)","poses" if spec else "continuous IMU"),
                ("64-chirp floor blocks per turn",8)]
        r=form(self.root,"Start a field pass",fields,
            "Park facing the marked start direction. Continue confirms the entered heading (0° for straight ahead). Heading-only records the turn without assuming a position. For fixed or stepped mode, enter your measured no-slip pivot in field coordinates. For rolling mode start from rest. A recorder gap requires a fresh reference.")
        if not r:return False
        sc,mode,origin,head,pivot,sweep,n,batch,profile,blocks=r.values()
        if mode not in ("fixed","rolling","stepped","heading"):raise ValueError("Choose fixed, rolling, stepped or heading.")
        start_xy=[feet(x) for x in origin.split(",")]
        if len(start_xy)!=2:raise ValueError("Enter the start x,y coordinates in feet.")
        pivot_xy=None
        if mode in ("fixed","stepped"):
            parts=pivot.split(",")
            if len(parts)!=2 or not all(p.strip() for p in parts):raise ValueError("Enter the two measured pivot coordinates for fixed or stepped motion.")
            pivot_xy=[feet(x) for x in parts]
            if not np.isfinite(pivot_xy).all():raise ValueError("Enter finite measured pivot coordinates.")
        n=int(n);batch=int(batch)
        if not 2<=n<=2048 or not 2<=batch<=7:raise ValueError("Use 2–2048 positions and 2–7 chirps per moving burst.")
        if profile not in ("poses","floor blocks","continuous IMU") or not 1<=int(blocks)<=128:raise ValueError("Choose poses, floor blocks or continuous IMU and 1–128 blocks.")
        if profile=="floor blocks" and (spec or mode=="stepped"):
            raise ValueError("Use the poses profile for a stepped or acceptance pass.")
        if profile=="continuous IMU" and (mode=="stepped" or n>64):
            raise ValueError("A continuous IMU reference uses one moving train of 2–64 markers.")
        recommended=store.planned_positions(self.layout,float(sweep),np.asarray(pivot_xy)-start_xy,mode,n) if pivot_xy is not None else n
        if not spec and recommended!=n and messagebox.askyesno("Aperture spacing",f"The measured radius gives {recommended} positions for the planned aperture sampling. Use that count?",parent=self.root):n=recommended
        settings=dict(scene_id=sc,mode=mode,start_xy_m=start_xy,heading_deg=-float(head),pivot_xy_m=pivot_xy,
            sweep_deg=abs(float(sweep))*(1 if spec.get("direction","CW")=="CW" else -1),
            positions=n,burst=batch,interval_us=50000,counts=store.counts(n,mode=="stepped"),
            channel_mapping=self.layout["channel_map"],profile=profile,blocks=int(blocks))
        if spec:settings["study"]={k:v for k,v in spec.items() if k!="on_finished"};self.study=spec
        self.nb.select(self.live);self.replay_mode=False;self.published=[]
        self.run("Acquiring",lambda:self._acquire(settings))
        return True

    def continuous_pass(self,path,s,previous=None):
        from radar.continuous import capture_turn
        from radar.imu_monitor import digital_motion
        from radar.mount_survey import bundle,profile_geometry,motion_geometry
        p=path/"burst-0001"
        motion=dict(mode=s["mode"],start_xy_m=s["start_xy_m"],height_m=self.layout["height_m"],
                    heading_deg=s["heading_deg"],pivot_xy_m=s["pivot_xy_m"],rx_body_m=self.layout["rx_m"],
                    tx_body_m=self.layout["tx_m"],anchor_confirmed=s.get("anchor_confirmed",True),stop_confirmed=True)
        survey,layout,rf=bundle(path)
        cal=profile_geometry(store.read(path/"calibration"/"imu.json",{}),survey)
        motion=motion_geometry(motion,layout,survey,rf)
        start=time.perf_counter();began=time.time();done=False;seen=[]
        def heading(state):
            self.messages.put(("heading",state,motion,str(p)))
        def window(w,meta):
            w=Path(w);seen.append(w.name)
            try:
                evidence=window_spectrum(w,meta)
                snap=attach_evidence(previous,evidence);raw=None;kind="IF spectrum"
                src=f"Window {len(seen)} · new paired IF spectra · {evidence['if_sample_rate_hz']/1e6:g} MSa/s · individual chirps unregistered"
            except (ValueError,OSError,KeyError) as exc:
                snap=previous;raw=engine.raw_preview(w);kind="raw IF"
                src=f"Window {len(seen)} · signed IF saved · spectral display unavailable · {exc}"
            self.messages.put(("frame",snap,raw,src,dict(folder=w.name,kind=kind,session=str(path),start=start,
                               bounds=meta.get("last_sample_host_bounds_s"),age_source="Scope sample",new_field_map=False)))
        def armed():
            import winsound
            self.messages.put(("log","Start the turn · both IMUs recording throughout the train"))
            threading.Thread(target=lambda:winsound.Beep(1000,160),daemon=True).start()
        try:
            capture_turn(p,s["positions"],s.get("interval_us",50000),self.cancel,window,on_armed=armed,
                         on_heading=heading,heading_calibration=cal,heading_motion=motion,**self.scope_args())
            done=not self.cancel.is_set() and store.read(p/"session.json").get("status")=="complete"
            import winsound
            threading.Thread(target=lambda:winsound.Beep(520,250),daemon=True).start()
        finally:
            if p.exists():
                store.write(p/"motion.json",motion)
                row=dict(pass_id=path.name,time_s=began,requested=s["positions"],accepted=0,
                         independent_anchor=motion["anchor_confirmed"],continuous_windows=seen)
                store.add_burst(path,p,**row)
                if (p/"scope_markers.csv").exists() and (p/"session.json").exists():
                    try:
                        monitor=digital_motion(p,cal,motion,save=True);self.messages.put(("imu",str(monitor["display"])))
                    except (OSError,ValueError,KeyError,IndexError) as exc:
                        self.messages.put(("imu",f"Partial dual-IMU record saved · {exc}"))
            store.change_manifest(path,state="complete" if done else "partial",finished_utc=store.stamp())
            self.messages.put(("finish",path,done))
            self.messages.put(("log",f"Saved continuous dual-IMU train and {len(seen)} paired IF windows · {path.name}"))

    def _acquire(self,s):
        from radar.capture import CaptureRig
        from radar.mount_survey import bundle,profile_geometry,motion_geometry
        path=store.new_session(self.layout,"map",s);self.path=path
        identity=(self.layout["id"],s["scene_id"],store.digest(store.read(path/"manifest.json")["calibration_files"]))
        if self.active_key!=identity:self.mapper=None
        self.active_key=identity
        prior=self.mapper.snapshot() if self.mapper and self.mapper.n else None
        self.messages.put(("reset_live",prior))
        if s.get("profile")=="continuous IMU":
            self.continuous_pass(path,s,prior)
            return
        rec=engine.Reconstruction(path,self.mapper,save_poses=True)
        if rec.mapper is None:self.messages.put(("frame",None,None,"Waiting for new IF measurements",None))
        n=s["positions"];mode=s["mode"];blocks=s.get("profile")=="floor blocks"
        total=64*s["blocks"] if blocks else n*(2 if mode=="stepped" else 1)
        previous=rec.mapper.snapshot() if rec.mapper and rec.mapper.n else None
        survey,layout,rf=bundle(path)
        cal=profile_geometry(store.read(path/"calibration"/"imu.json",{}),survey)
        start=time.perf_counter();cnt=0;num=0;complete=False;last_marker=None
        try:
            with CaptureRig(**self.scope_args()) as rig:
                self.messages.put(("devices",dict(board_ports=[rig.port.port],scopes=[rig.identity],power=rig.power,errors=[])))
                while cnt<total and not self.cancel.is_set():
                    while self.pause.is_set() and not self.cancel.wait(.1):pass
                    if self.cancel.is_set():break
                    num+=1;p=path/f"burst-{num:04d}"
                    m=dict(mode=mode,start_xy_m=s["start_xy_m"],height_m=self.layout["height_m"],
                        heading_deg=s["heading_deg"],pivot_xy_m=s["pivot_xy_m"],rx_body_m=self.layout["rx_m"],
                        tx_body_m=self.layout["tx_m"],anchor_confirmed=(num==1),stop_confirmed=(num==1))
                    if mode=="stepped":
                        expected=-s["heading_deg"]+s["sweep_deg"]*(num-1)/(n-1)
                        r=self.ask_worker(f"Stop {num} of {n}",[("Measured heading, right positive (degrees)",round(expected,3))],
                            "Move to the measured angular mark, park and check the fixed pivot for slip. Continue once still.")
                        if r is None:break
                        heading=float(next(iter(r.values())));delta=math.radians(heading+s["heading_deg"])
                        rot=np.array([[math.cos(delta),math.sin(delta)],[-math.sin(delta),math.cos(delta)]])
                        pivot=np.asarray(s["pivot_xy_m"]);off=np.asarray(s["start_xy_m"])-pivot
                        m.update(start_xy_m=(pivot+rot@off).tolist(),heading_deg=-heading,anchor_confirmed=True,stop_confirmed=True)
                    k=min(total-cnt,64 if blocks else 2 if mode=="stepped" else s["burst"])
                    m=motion_geometry(m,layout,survey,rf)
                    before=time.perf_counter();record_time=time.time()
                    self.messages.put(("log",f"Acquiring burst {num}   ·   {cnt}/{total} commanded   ·   {mode}"))
                    try:
                        if num>1:
                            self.messages.put(("heading",{"valid":False,"display":"Recorder gap · waiting for a fresh heading reference"},m,str(p)))
                        meta=rig.capture(p,k,1000 if blocks or mode=="stepped" else s["interval_us"],self.cancel,
                            on_heading=lambda state,pose=m,folder=str(p):self.messages.put(("heading",state,pose,folder)),
                            heading_calibration=cal,heading_motion=m)
                    except Exception:
                        if p.exists():
                            store.write(p/"motion.json",m);store.add_burst(path,p,pass_id=path.name,time_s=record_time,accepted=0,independent_anchor=False)
                        raise
                    if self.camera and mode!="stepped" and num>1 and meta["accepted"]:
                        self.camera_anchor(p,rec,m,before)
                    store.write(p/"motion.json",m)
                    from radar.imu_monitor import digital_motion
                    try:
                        motion_report=digital_motion(p,store.read(path/"calibration"/"imu.json",{}),m,save=True)
                        self.messages.put(("imu",str(motion_report["display"])))
                    except (ValueError,KeyError,OSError) as ex:
                        self.messages.put(("imu",f"Dual IMU · raw data saved · {ex}"))
                    with (p/"scope_markers.csv").open(encoding="ascii",newline="") as stream:
                        ticks=[int(v["timestamp_us"]) for v in csv.DictReader(stream)]
                    gap=None if not ticks or last_marker is None else ((ticks[0]-last_marker)%2**32)*1e-6
                    if ticks:last_marker=ticks[-1]
                    row=dict(pass_id=path.name,time_s=record_time,accepted=meta["accepted"],requested=k,
                             board_markers=len(ticks),previous_last_to_first_marker_s=gap,
                             independent_anchor=m["anchor_confirmed"])
                    store.add_burst(path,p,**row);cnt+=k
                    info=f"Burst {num}   ·   {meta['accepted']}/{k} paired chirps"
                    try:
                        snap=rec.process(p,row);self.mapper=rec.mapper;raw=None;kind="radar"
                        info+=f"   ·   {snap['mode']}   ·   Nominal delay resolution {length(snap['nominal_resolution_m'])}"
                    except ValueError as exc:
                        raw=engine.raw_preview(p);snap=None;kind="raw IF";info+=f"   ·   {exc}"
                        from radar.block_range import live_view
                        fallback=live_view(self.layout,p,path/"calibration")
                        if fallback is not None:
                            snap=engine.overlay_block(previous,fallback);kind="range";raw=None
                            info=f"Burst {num}   ·   {meta['accepted']}/{k} chirp joins   ·   {snap['mode']}"
                    if snap is not None:previous=snap
                    if gap is not None:info+=f"   ·   Gap {gap:.2f} s"
                    if meta.get("transferred_sample_rate_hz"):info+=f"   ·   {meta['transferred_sample_rate_hz']/1e6:g} MSa/s"
                    power=meta.get("power_before_scan") or {}
                    if power and num==1:self.messages.put(("log",f"Battery {power.get('vbat_mv',0)/1000:.3f} V · charge {power.get('ichg_ma','?')} mA · fault {power.get('fault','?')}"))
                    self.messages.put(("frame",snap,raw,info,dict(folder=p.name,kind=kind,start=start,
                        new_field_map=bool(kind=="radar" and rec.summary and rec.summary[-1]["anchored"] and np.isfinite(snap["latest"]).any()
                                           and snap.get("mode") not in ("Range only","Awaiting IF")),
                        session=str(path),bounds=meta.get("newest_chirp_host_bounds_s") or meta.get("newest_board_marker_host_bounds_s"))))
            complete=cnt==total and not self.cancel.is_set()
        finally:
            store.change_manifest(path,state="complete" if complete else "partial",commanded=cnt,
                                  finished_utc=store.stamp(),planned=total)
            self.messages.put(("finish",path,complete))
            self.messages.put(("log",f"{'Completed' if complete else 'Partial'} acquisition · {cnt}/{total} chirps commanded · {path}"))

    def camera_anchor(self,p,rec,m,before):
        from radar.optical import match_anchor
        from radar.pose import estimate_burst
        data=store.load_train(p)[1];board=store.read(p/"session.json")
        origin=board["imu"]["start_us"]
        ticks=data["marker_us"]
        try:
            temporary=dict(m,anchor_confirmed=True,start_xy_m=[0,0],heading_deg=0,start_velocity_mps=[0,0,0])
            poses=estimate_burst(p,ticks,store.read(rec.cal_dir/"imu.json",{}),temporary)
            if not all(p["valid"] for p in poses):return
            video=self.camera.window(before-.6,time.perf_counter())
            store.write(p/"camera.json",video)
            rel=np.array([((int(t)-origin)%2**32)*1e-6 for t in ticks])
            anchor=match_anchor(video,np.r_[0.,rel],np.r_[0.,[v["heading_rad"] for v in poses]])
            m.update(anchor)
        except (ValueError,IndexError) as ex:self.messages.put(("log",str(ex)))

    def demo(self):
        self.idle();self.nb.select(self.live)
        def run():
            path=engine.fixture();self._replay(path,{})
        self.run("Synthetic turn",run)

    def open_recording(self,fault=False):
        self.idle()
        folder=filedialog.askdirectory(parent=self.root,initialdir=store.ROOT if store.ROOT.exists() else store.ROOT.parent,title="Choose a recorded session or raw burst")
        if not folder:return
        self.nb.select(self.live)
        p=Path(folder);m=p/"manifest.json"
        if store.read(m,{}).get("purpose")=="live-wall-range":
            self.start_live_range(replay_path=p);return
        if (p/"slope-windows").is_dir():
            from radar.parked_form import replay
            self.run("Replaying parked wall check",lambda:replay(self,p))
            return
        if not m.exists():
            bursts=[p] if (p/"capture.json").exists() else sorted(p.glob("burst-*"))
            if not bursts:raise ValueError("This directory has no session or raw bursts.")
            self.path=p;self.raw=engine.raw_preview(bursts[0]);self.snap=None
            self.info.set(f"Raw hardware recording · {p.name}");self.draw();return
        self.run("Replaying",lambda:self._replay(p,{1:"marker",3:"segment",4:"imu",5:"disconnect"} if fault else {}))

    def _replay(self,p,faults):
        self.path=p;self.replay_mode=True
        self.messages.put(("reset_live",None))
        manifest=store.read(p/"manifest.json")
        heading_rows=[];heading_index=0;active_burst=None;motion={};prior_tick=None
        def emit_headings(stop_at=float("inf")):
            nonlocal heading_index,prior_tick
            while heading_index<len(heading_rows) and not self.cancel.is_set():
                state=heading_rows[heading_index];clock=float(state["generated_host_s"])
                if clock>stop_at:break
                while self.pause.is_set() and not self.cancel.wait(.05):pass
                if prior_tick is not None:self.cancel.wait(min(.1,max(0.,clock-prior_tick)))
                self.messages.put(("heading",state,motion,str(active_burst)))
                prior_tick=clock;heading_index+=1
        def on(s,e,raw):
            nonlocal active_burst,motion,heading_rows,heading_index,prior_tick
            while self.pause.is_set() and not self.cancel.wait(.1):pass
            burst_name=manifest["bursts"][e["burst"]-1]["folder"]
            burst=p/burst_name
            if active_burst!=burst:
                emit_headings()
                active_burst=burst;motion=store.read(burst/"motion.json",{})
                self.messages.put(("heading",{"valid":False,"display":"Replay · waiting for this train’s IMU observations"},motion,str(burst)))
                heading_rows=[];heading_index=0;prior_tick=None
                if (burst/"live-heading.jsonl").exists():
                    for line in (burst/"live-heading.jsonl").read_text(encoding="utf8").splitlines():
                        try: state=json.loads(line)
                        except ValueError:continue
                        if "generated_host_s" in state:heading_rows.append(state)
            monitor=store.read(burst/"digital-motion.json",{})
            if "window_folder" in e:
                w=burst/e["window_folder"];meta=store.read(w/"capture.json",{})
                emit_headings(meta.get("raw_ready_host_s",float("inf")))
                monitor=store.read(w/"display-motion.json",{})
                if not heading_rows and monitor:
                    self.messages.put(("heading",monitor,motion,str(burst)))
                try:s=attach_evidence(s,window_spectrum(w,meta));raw=None
                except (ValueError,OSError,KeyError):pass
            else:emit_headings()
            if not heading_rows and monitor.get("display"):self.messages.put(("imu",str(monitor["display"])))
            self.messages.put(("frame",s,raw,f"Replay · burst {e['burst']} · {e['status']} · {e.get('reason','')}",None))
            self.cancel.wait(.09)
        s,events=engine.replay(p,on,faults,self.cancel)
        emit_headings()
        self.messages.put(("log",f"Replay · {sum(e['status']=='accepted' for e in events)} chirp-joined bursts · {sum(e['status']=='range block' for e in events)} range blocks · {p.name}"))

    def export(self):
        if self.snap is None and not self.raw:raise ValueError("Open a recording or acquire radar data first.")
        name=filedialog.asksaveasfilename(parent=self.root,defaultextension=".png",filetypes=[("Map PNG","*.png")],initialfile="field-map.png")
        if not name:return
        p=Path(name)
        displayed=self.map_presentation()
        pic=render(displayed,(1600,830),self.variant.get(),self.raw,self.info.get(),heading=self.heading)
        from PIL import Image,ImageDraw
        out=Image.new("RGB",(1600,875),NAVY);out.paste(pic);d=ImageDraw.Draw(out)
        d.text((18,840),f"{self.path.name if self.path else ''}  |  {self.snap.get('mode','Raw IF') if self.snap else 'Raw IF'}  |  {store.stamp()}  |  {self.variant.get()}",fill=WHITE)
        out.save(p)
        if self.snap is not None:
            arrays={k:v for k,v in displayed.items() if isinstance(v,np.ndarray)}
            np.savez_compressed(p.with_suffix(".npz"),**arrays,x_ft=arrays["x_m"]/FT,y_ft=arrays["y_m"]/FT,range_ft=arrays["range_m"]/FT)
        from radar.target_coordinates import registered_targets
        store.write(p.with_suffix(".json"),dict(source=str(self.path),view=self.variant.get(),exported_utc=store.stamp(),display_units="feet",
              target_coordinates=registered_targets(displayed) if displayed else [],
              operating_range_m=OPERATING_RANGE_M,operating_range_ft=20,if_registered=False if self.snap and self.snap.get("window_only") else None,
              if_beat_equivalent_cutoff_khz=self.snap.get("if_cutoff_khz") if self.snap else None,
              calibration_id=self.snap.get("calibration_id") if self.snap else None,
              display_heading=self.heading,heading_used_for_receiver_timing=False,
              latest_if_source=self.snap.get("if_source") if self.snap else None))
        self.note(f"Exported {p}")

    def close(self):
        if self.busy:
            self.stop();self.root.after(300,self.close);return
        if self.camera:self.camera.stop.set()
        self.root.destroy()


def main():
    modes=[flag for flag in ("--predict-recording","--predict-current") if flag in sys.argv]
    if modes:
        if len(modes)!=1 or len(sys.argv)!=4 or sys.argv[1]!=modes[0]:
            raise SystemExit("Choose one prediction mode followed by the session and a new output file")
        from radar.recording_prediction import lock_prediction
        lock_prediction(Path(sys.argv[2]),Path(sys.argv[3]),current=modes[0]=="--predict-current");return
    if "--check-devices" in sys.argv:
        from radar.capture import discover
        store.write(Path(sys.argv[sys.argv.index("--check-devices")+1]),discover());return
    if "--self-test" in sys.argv:
        from radar.verify import run_tests
        dest=Path(sys.argv[sys.argv.index("--self-test")+1]);run_tests(dest);return
    root=tk.Tk();app=Console(root)
    if "--verify-cone-recording" in sys.argv:
        from radar.verify import replay_cone
        i=sys.argv.index("--verify-cone-recording")
        replay_cone(app,Path(sys.argv[i+1]),Path(sys.argv[i+2]))
    if "--verify-recording" in sys.argv:
        from radar.verify import replay_gui
        i=sys.argv.index("--verify-recording")
        replay_gui(app,Path(sys.argv[i+1]),Path(sys.argv[i+2]))
    if "--smoke" in sys.argv:
        p=Path(sys.argv[sys.argv.index("--smoke")+1])
        def smoke():
            home=app.nb.select()==str(app.range_view)
            range_width=app.range_view.winfo_width()
            app.nb.select(app.live);root.update_idletasks();app.draw();map_width=app.canvas.winfo_width()
            app.nb.select(app.range_view)
            store.write(p,dict(title=root.title(),tabs=app.nb.index("end"),map_width=map_width,range_width=range_width,
                     opens_on_live_radar=home,run_button=app.run_button.cget("text"),version=VERSION));root.destroy()
        root.after(400,smoke)
    root.mainloop()


if __name__=="__main__":
    main()
