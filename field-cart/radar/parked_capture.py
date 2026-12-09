"""Parked J14 IF slope controls; no probes, external trigger or firmware changes."""

from contextlib import closing, contextmanager
import json
import math
from pathlib import Path
import re

import threading
import time

from . import store
from .capture import CaptureRig, _errors, _one, _open_port, _scopes
from .continuous import _scope_window
import pyvisa

PROGRAMS={
    "cw":"pll cw 5800000000",
    "saw318":"pll saw 5705000000 195000000 254 318 delay 682",
    "saw636":"pll saw 5705000000 195000000 254 636 delay 364",
    "triangle318":"pll triangle 5705000000 195000000 254 318",
}
# Williams balanced Latin square. Each condition occurs once at every
# within-block time slot and follows every other condition once within blocks.
ORDER=(("cw","saw318","triangle318","saw636"),
       ("saw318","saw636","cw","triangle318"),
       ("saw636","triangle318","saw318","cw"),
       ("triangle318","cw","saw636","saw318"))
SPAN=.040
SETTLE=.050
RF_BUDGET=.45
PLAN=[dict(window=f"window-{4*r+i+1:04d}",condition=cond,repeat=r+1,command=PROGRAMS[cond])
      for r,block in enumerate(ORDER) for i,cond in enumerate(block)]


class Board:
    def __init__(self,port,log):
        self.port=port
        self.log=log

    def event(self,kind,value):
        self.log.write(json.dumps(dict(host_s=time.perf_counter(),kind=kind,text=value))+"\n")
        self.log.flush()

    def send(self,text):
        self.event("command",text)
        self.port.write((text+"\r").encode("ascii"))

    def read(self,pattern,deadline):
        while time.perf_counter()<deadline:
            line=self.port.readline().decode("ascii",errors="replace").strip()
            if not line:
                continue
            self.event("reply",line)
            if re.search(pattern,line):
                return line
            if (line.startswith(("PLL waveform:","RADAR busy","RF unavailable","PLL saw timer","Configure while stopped",
                                 "Too many pll arguments","Unknown command","IMU_BEGIN","SCOPE_BEGIN","IMU,"))
                or "timer DMA error" in line):
                raise RuntimeError(line)
        raise TimeoutError(f"No board reply matching {pattern}")

    def query(self,cmd,pattern,deadline=None):
        self.send(cmd)
        return self.read(pattern,deadline if deadline is not None else time.perf_counter()+1.)

    def pll(self,cmd="pll status",deadline=None):
        end=deadline if deadline is not None else time.perf_counter()+1.
        line=self.query(cmd,r"^PLL (?:waveform unconfigured|[\w-]+ state=)",end)
        if "unconfigured" in line:
            return dict(state="unconfigured",line=line)
        match=re.fullmatch(r"PLL ([\w-]+) state=(active|stopped) min_mhz=([\d.]+) max_mhz=([\d.]+)",line)
        if not match:
            raise ValueError(f"Unrecognized PLL state: {line}")
        mode,state,lo,hi=match.groups()
        report=dict(mode=mode,state=state,min_hz=round(float(lo)*1e6),max_hz=round(float(hi)*1e6),line=line,
                    span_hz=0,duration_us=None,delay_us=None,steps=None,slope_hz_s=0.,cycle_us=None)
        if mode=="cw":
            return report
        if mode in ("fsk","psk"):
            report["timing_line"]=self.read(r"^bits=",end)
            return report
        line=self.read(r"^steps=",end)
        values=dict(v.split("=",1) for v in line.split())
        report.update(timing_line=line,steps=int(values["steps"]),span_hz=int(values["span_hz"]),
                      duration_us=float(values["duration_us"]),delay_us=float(values["delay_us"]))
        report["slope_hz_s"]=report["span_hz"]/(report["duration_us"]*1.e-6)
        step_us=report["duration_us"]/report["steps"]
        # board_timer_saw_start counts 254 rising steps plus a reset step,
        # then extends that base-frequency step by the programmed dwell.
        report["cycle_us"]=(2*report["duration_us"] if mode=="triangle" else report["duration_us"]+step_us+report["delay_us"])
        report["step_us"]=step_us
        return report


def validate_program(name,program,state):
    mode="triangle" if name.startswith("triangle") else "cw" if name=="cw" else "saw"
    if program.get("mode")!=mode or program["state"]!=state:
        raise ValueError(f"Expected {mode} {state}: {program}")
    if mode=="cw":
        if program["min_hz"]!=5800000000 or program["max_hz"]!=5800000000:
            raise ValueError("Unexpected CW carrier readback")
        return
    duration=636 if name=="saw636" else 318
    if (program["steps"]!=254 or abs(program["min_hz"]-5705000000)>2e4 or
        abs(program["max_hz"]-5900000000)>2e5 or abs(program["span_hz"]-195000000)>2e5 or
        abs(program["duration_us"]-duration)>16 or
        (mode=="saw" and abs(program["cycle_us"]-1000)>6) or
        (mode=="triangle" and program["delay_us"]!=0)):
        raise ValueError(f"Actual ramp differs from requested condition: {program}")


def readiness(board):
    line=board.query("status",r"^uptime=.*\bradar=[01]\b")
    return dict(line=line,ready=bool(int(re.search(r"\bradar=([01])\b",line)[1])))


def idle_check(board):
    before=board.pll()
    if before["state"]=="active":
        raise RuntimeError("Existing active PLL playback left running.")
    live=board.query("live status",r"^Live (active|idle)\b")
    run=board.query("run status",r"^(?:USB run|Run) \w+")
    if not live.startswith("Live idle") or re.search(r"\brunning\b",run,re.I):
        raise RuntimeError(f"Existing acquisition left running: {live} / {run}")
    return dict(pll=before,live=live,run=run,rf=readiness(board))


@contextmanager
def scope_setup():
    # Own USB instruments separately so the board idle check happens first;
    # CaptureRig.__enter__ would also request an unnecessary charger ADC read.
    rig=CaptureRig(mode="analog",probe_ratio=10.,span_v=16.,offset_v=0.,ch2_span_v=1.,ch2_offset_v=0.)
    with closing(pyvisa.ResourceManager()) as manager:
        rig.identity=_one(_scopes(manager),"DSOX1202G")
        with closing(manager.open_resource(rig.identity["resource"])) as s:
            rig.s=s
            s.timeout=2500
            s.chunk_size=256*1024
            rig.saved=s.query_binary_values(":SYST:SET?",datatype="B",container=bytes)
            rig.was_running=bool(int(s.query(":OPER:COND?"))&8)
            try:
                rig.configure()
                s.write(f":TIM:RANG {SPAN};:TIM:POS {SPAN/2-.004}")
                for key in ("TIM:RANG","TIM:POS","TRIG:EDGE:LEV"):
                    rig.actual[key]=s.query(":"+key+"?").strip()
                _errors(s)
                if not math.isclose(float(rig.actual["TIM:RANG"]),SPAN,rel_tol=.01):
                    raise ValueError("Scope timebase differs from requested 40 ms")
                yield rig
            finally:
                rig._restore()


def acquire(board,rig,root,row,*,save_volts=True,cancel=None,expected_program=None):
    folder=root/row["window"]
    name=row["condition"]
    waveform=dict(row,scene_stationary=row.get("scene_stationary",True),associated_markers=0,associated_imu_samples=0,
                  status="pending",host_rf_budget_s=RF_BUDGET,firmware_settle_s=.020,requested_wait_s=SETTLE)
    cmd=row["command"]
    program=board.pll(cmd)
    if name.startswith("saw") and program.get("mode")=="saw" and program["state"]=="stopped":
        # One recorded request for 318 us rounded to 330.2 us on this board.
        # Use the returned clock divisor rather than confounding slope and PRI.
        dwell=round(1000-program["duration_us"]-program["step_us"])
        if not 0<dwell<1000:
            raise ValueError(f"Cannot match saw repetition with this readback: {program}")
        cmd=cmd.rsplit(" ",1)[0]+" "+str(dwell)
        if cmd!=row["command"]:
            waveform["initial_program"]=program
            program=board.pll(cmd)
    waveform.update(program=program,program_command=cmd)
    validate_program(name,waveform["program"],"stopped")
    if expected_program and any(program.get(k)!=v for k,v in expected_program.items()):
        raise ValueError("Programmed waveform differs from the saved parked calibration.")
    rig._arm(1,cancel)
    if cancel is not None and cancel.is_set():
        raise InterruptedError("Stopped before triangle playback")
    ready,stop=threading.Event(),threading.Event()
    errors=[]
    def playback():
        try:
            t0=time.perf_counter()
            waveform["start_command_host_s"]=t0
            deadline=t0+RF_BUDGET
            board.query("pll start",r"^PLL waveform started$",t0+.18)
            ack=time.perf_counter()
            waveform["start_ack_host_s"]=ack
            if stop.wait(SETTLE):
                return
            active=board.pll(deadline=deadline-.11)
            validate_program(name,active,"active")
            if any(active.get(k)!=v for k,v in program.items() if k not in ("state","line")):
                raise ValueError("Active PLL readback differs from the programmed waveform.")
            waveform.update(active_readback=active,settled_host_s=time.perf_counter())
            ready.set()
            # Serial worker never waits on VISA transfer or filesystem writes.
            stop.wait(max(0.,deadline-time.perf_counter()))
        except BaseException as err:
            errors.append(err)
        finally:
            try:
                waveform["stop_command_host_s"]=time.perf_counter()
                board.query("pll stop",r"^PLL waveform stopped$")
                waveform["stop_ack_host_s"]=time.perf_counter()
                waveform["stopped_readback"]=board.pll()
                validate_program(name,waveform["stopped_readback"],"stopped")
            except BaseException as err:
                errors.append(err)
            ready.set()
    controller=threading.Thread(target=playback,name="bounded PLL playback",daemon=False)
    controller.start()
    try:
        ready.wait()
        if errors:
            raise errors[0]
        if time.perf_counter()>waveform["start_command_host_s"]+RF_BUDGET-.09:
            raise TimeoutError("Active readback too late to contain a complete new IF window")
        record=(_scope_window(rig,folder,SPAN,None) if save_volts else
                _scope_window(rig,folder,SPAN,None,save_volts=False))
    finally:
        stop.set()
        controller.join()
        folder.mkdir(exist_ok=True)
        if errors:
            waveform["errors"]=[str(e) for e in errors]
        store.write(folder/"waveform.json",waveform)
    if errors:
        raise errors[0]
    bounds=[record["first_sample_host_bounds_s"][0],record["last_sample_host_bounds_s"][1]]
    if not waveform["start_ack_host_s"]+.020<=bounds[0]<=bounds[1]<=waveform["stop_command_host_s"]:
        raise ValueError("Scope full-window bounds do not prove post-settle playback coverage")
    waveform.update(status="complete",scope_host_bounds_s=bounds,
                    rf_elapsed_upper_s=waveform["stop_ack_host_s"]-waveform["start_command_host_s"],
                    valid_rx=[n==0 for n in record["clip_or_hole_samples"]],
                    clip_or_hole_samples=record["clip_or_hole_samples"],
                    sample_rate_hz=record["sample_rate_hz"],points_per_rx=int(record["analog_channels"][0]["preamble"][2]))
    store.write(folder/"waveform.json",waveform)
    return waveform


def set_rf_ready(board,enabled):
    state="on" if enabled else "off"
    board.query(f"rf {state}",f"^RF {state}$")
    if enabled:
        time.sleep(.55)
    current=readiness(board)
    if current["ready"]!=enabled:
        raise RuntimeError(f"RF {state} readback differs from requested state")
    return current


@contextmanager
def bench_rig(log,report,*,enable_on_open=True):
    """Claim idle instruments and restore the original scope and RF readiness."""
    with _open_port() as port:
        board=Board(port,log)
        report["port"]=port.port
        before=report["initial"]=idle_check(board)
        with scope_setup() as rig:
            report.update(scope=rig.identity,scope_settings=rig.actual,input_impedance="DSOX1202G fixed high-impedance analog inputs")
            try:
                current=before["rf"]
                if enable_on_open and not current["ready"]:
                    current=set_rf_ready(board,True)
                report["rf_ready"]=current
                yield board,rig
            finally:
                try:
                    current=board.pll()
                    if current["state"]=="active":
                        board.query("pll stop",r"^PLL waveform stopped$")
                    report["final_pll"]=board.pll()
                    if report["final_pll"]["state"]=="active":
                        raise RuntimeError("PLL stop could not be verified")
                finally:
                    final=readiness(board)
                    if final["ready"]!=before["rf"]["ready"]:
                        final=set_rf_ready(board,before["rf"]["ready"])
                    report["final_rf"]=final
                    if report["final_rf"]["ready"]!=before["rf"]["ready"]:
                        raise RuntimeError("Original RF readiness not restored")
        report["scope_setup_restored"]=True


def collect(root,scene,progress=None,cancel=None):
    root.mkdir(parents=True,exist_ok=False)
    report=dict(schema=1,scene=scene,started_utc=store.stamp(),status="partial",plan=PLAN,windows=[],
                inputs=["CH1 J14B right","CH2 J14A left"],probe_ratio=10.,trigger="independent software force",
                analysis_range_limit_m=20*.3048,scope_window_s=SPAN,stationary_operator_scene=True,
                marker_association=False,imu_observed=False,rf_lock_or_radiated_slope_measured=False,
                note="PLL timing is firmware programming readback. Saw is timed via MCU TXDATA; triangle uses internal PLL stepping. CW has no range axis.")
    destination=root/"diagnostic.json"
    store.write(destination,report)
    try:
        with (root/"board-dialogue.jsonl").open("x",encoding="utf8") as log,bench_rig(log,report) as (board,rig):
            for row in PLAN:
                if cancel is not None and cancel.is_set():
                    raise InterruptedError('Parked measurement stopped. Completed windows are saved.')
                if progress is not None:
                    progress(row)
                report["windows"].append(acquire(board,rig,root,row))
                store.write(destination,report)
        report["status"]="complete"
    except BaseException as err:
        report["error"]=f"{type(err).__name__}: {err}"
        raise
    finally:
        report["finished_utc"]=store.stamp()
        store.write(destination,report)
    return report


