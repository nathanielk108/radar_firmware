"""Record dual IF windows during one uninterrupted firmware IMU/chirp train.

Independent software-triggered scope windows carry host-time brackets and raw
data. They have no numbered chirp or metric pose association.
"""
import time
import threading
from pathlib import Path
import numpy as np

from .capture import CaptureRig, _board_capture, _cancel, _json, _utc, _errors
from .analog import traces, save_signed_trace


class _Stop:
    def __init__(self, external):
        self.external=external
        self.local=threading.Event()

    def is_set(self):
        return self.local.is_set() or self.external is not None and self.external.is_set()


def _scope_window(rig, path, span, stop, *,save_volts=True):
    s=rig.s
    path.mkdir(parents=True)
    m=dict(mode="continuous IF window",scope=rig.identity,scope_settings=dict(rig.actual),
           started_utc=_utc(),accepted=0,associated_poses=0,associated_markers=0,
           status="partial",analog_channels=[],reason="Software-triggered IF window; position unregistered")
    _json(path/"capture.json",m)
    try:
        # Catch a pre-command spontaneous trigger. A subsequent early CH1
        # event still remains unregistered and cannot enter a geometric map.
        lo=time.perf_counter()
        if int(s.query(":TER?")):
            raise ValueError("Unexpected analog trigger before window command")
        s.write(":TRIG:FORC")
        deadline=lo+2
        trigger_seen=False
        hi=None
        while time.perf_counter()<deadline:
            _cancel(stop)
            if not trigger_seen and int(s.query(":TER?")):
                trigger_seen=True
                hi=time.perf_counter()
            if not int(s.query(":OPER:COND?")) & 8:
                break
            time.sleep(.004)
        else:
            raise TimeoutError("Scope window did not stop")
        if not trigger_seen:
            if not int(s.query(":TER?")):
                raise ValueError("No fresh trigger recorded for this window")
            hi=time.perf_counter()
        m.update(triggered=True,trigger_host_bounds_s=[lo,hi],hardware_sample_rate_hz=float(s.query(":ACQ:SRAT?")))
        for ch in (1,2):
            s.write(f":WAV:SOUR CHAN{ch};:WAV:FORM BYTE;:WAV:UNS 1;:WAV:POIN:MODE RAW;:WAV:POIN 500000")
            pre=[float(x) for x in s.query(":WAV:PRE?").split(",")]
            if len(pre)==10 and (pre[4]>1/4e6*(1+1e-8) or (pre[2]-1)*pre[4]<.94*span):
                s.write(":WAV:POIN MAX")
                pre=[float(x) for x in s.query(":WAV:PRE?").split(",")]
            raw=s.query_binary_values(":WAV:DATA?",datatype="B",container=bytes)
            name=f"analog-ch{ch}.bin"
            (path/name).write_bytes(raw)
            m["analog_channels"].append(dict(file=name,preamble=pre))
            _json(path/"capture.json",m)
        _errors(s)
        axis,volts,codes=traces(path,m)
        if save_volts:
            save_signed_trace(path,volts)
            m["signed_voltage_file"]="analog-volts.npy"
        else:
            m["signed_voltage_encoding"]="Raw BYTE samples with each channel's WAV:PRE scaling"
        dt=axis[1]-axis[0]
        m.update(sample_rate_hz=float(1/dt),transferred_sample_rate_hz=float(1/dt),
                 first_sample_s=float(axis[0]),last_sample_s=float(axis[-1]),
                 first_sample_host_bounds_s=[lo+axis[0],hi+axis[0]],last_sample_host_bounds_s=[lo+axis[-1],hi+axis[-1]],
                 clip_or_hole_samples=[int(np.count_nonzero((x<=1)|(x>=255))) for x in codes])
        if dt>1/4e6*(1+1e-8) or axis[-1]-axis[0] < .94*span:
            raise ValueError("Raw window saved, but transferred time grid missed the requested width or 4 MSa/s")
        m.update(status="raw only",raw_saved=True)
        return m
    except BaseException as error:
        m.update(status="partial",reason=str(error) or type(error).__name__)
        raise
    finally:
        m.update(raw_ready_host_s=time.perf_counter(),finished_utc=_utc())
        _json(path/"capture.json",m)


def capture_turn(directory,chirps,interval_us,cancel=None,on_window=None,*,on_armed=None,window_span_s=None,
                 on_heading=None,heading_calibration=None,heading_motion=None,**scope_options):
    """Record one finite MCU sweep; publish newly saved dual-channel raw windows.

    on_window(path, meta) runs on the scope worker's calling thread and should
    enqueue an update promptly. Firmware session.json, imu.csv and marker CSV
    live at directory; self-contained raw windows live under windows/.
    """
    if not 2<=chirps<=64 or not 500<=interval_us<=1000000:
        raise ValueError("Use 2–64 chirps at a 500–1000000 µs repetition interval")
    if scope_options.pop("mode","analog")!="analog":
        raise ValueError("Continuous dual IF windows use the two-wire analog mode")
    # The 80 ms cap was measured on the connected scope at the 100 ms cart
    # cadence. A longer optional window trades readout time for time coverage.
    span=min(.080,max(.010,interval_us*1e-6+.008)) if window_span_s is None else float(window_span_s)
    if not np.isfinite(span) or not .010<=span<=.150:
        raise ValueError("Choose a scope-window duration from 10 through 150 ms")
    path=Path(directory)
    path.mkdir(parents=True)
    stop=_Stop(cancel)
    header,done=threading.Event(),threading.Event()
    board_error=[]
    timing={}
    result=dict(mode="continuous two-wire IF",schema=1,started_utc=_utc(),status="partial",
                accepted=0,requested=int(chirps),interval_us=int(interval_us),window_requested_s=span,
                windows=[],failed_windows=[],timing={},associated_if_chirps=0)
    _json(path/"capture.json",result)
    try:
        with CaptureRig(mode="analog",**scope_options) as rig:
            s=rig.s
            result.update(scope=rig.identity,power_before_scan=rig.power,board_port=rig.port.port)
            s.write(f":TIM:RANG {span};:TIM:POS {span/2-.002}")
            for k in ("TIM:RANG","TIM:POS","TRIG:EDGE:LEV"):
                rig.actual[k]=s.query(":"+k+"?").strip()
            _errors(s)
            result["scope_settings"]=dict(rig.actual)
            rig.port.reset_input_buffer()
            rig._arm(chirps,stop)
            result["armed_before_board_host_s"]=time.perf_counter()
            if on_armed is not None:
                on_armed()
            def board_reader():
                try:
                    opts={} if on_heading is None and heading_calibration is None else dict(
                        on_heading=on_heading,heading_calibration=heading_calibration,heading_motion=heading_motion)
                    _board_capture(rig.port,path,chirps,interval_us,None,stop,timing,header.set,**opts)
                except BaseException as error:
                    board_error.append(error)
                finally:
                    done.set()
            thread=threading.Thread(target=board_reader,name="finite cart IMU train",daemon=False)
            thread.start()
            try:
                while not header.wait(.01):
                    _cancel(stop)
                    if done.is_set():
                        raise board_error[0] if board_error else ValueError("Firmware ended before its header")
                previous=None
                while not done.is_set():
                    _cancel(stop)
                    folder=path/"windows"/f"window-{len(result['windows'])+1:04d}"
                    try:
                        if previous:
                            rig._arm(chirps,stop)
                            if done.is_set():
                                break
                        record=_scope_window(rig,folder,span,stop)
                    except InterruptedError:
                        raise
                    except Exception as error:
                        result["failed_windows"].append(dict(folder=folder.relative_to(path).as_posix(),
                                                             reason=str(error),host_s=time.perf_counter()))
                        _json(path/"capture.json",result)
                        # A VISA error must not terminate the independent
                        # finite board recorder. Preserve its full IMU path.
                        while not done.wait(.02):
                            _cancel(stop)
                        break
                    entry=dict(folder=folder.relative_to(path).as_posix(),status=record["status"],
                               sample_rate_hz=record["sample_rate_hz"],raw_ready_host_s=record["raw_ready_host_s"],
                               first_sample_host_bounds_s=record["first_sample_host_bounds_s"],
                               last_sample_host_bounds_s=record["last_sample_host_bounds_s"],
                               clip_or_hole_samples=record["clip_or_hole_samples"])
                    if previous:
                        left=previous["last_sample_host_bounds_s"]
                        right=entry["first_sample_host_bounds_s"]
                        entry["previous_gap_host_bounds_s"]=[max(0.,right[0]-left[1]),max(0.,right[1]-left[0])]
                    result["windows"].append(entry)
                    previous=entry
                    _json(path/"capture.json",result)
                    if on_window is not None:
                        on_window(folder,record)
                if board_error:
                    raise board_error[0]
                result["status"]=("digital only" if not result["windows"] else
                                  "partial scope" if result["failed_windows"] else "complete")
            finally:
                stop.local.set()
                thread.join()
        return result
    except BaseException as error:
        result["reason"]=str(error) or type(error).__name__
        raise
    finally:
        result.update(timing=timing,finished_utc=_utc())
        _json(path/"capture.json",result)
