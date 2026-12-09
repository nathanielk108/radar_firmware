"""External-triggered Keysight IF acquisition, board telemetry and checked joins.

Each finite train is a new PLL epoch. Only verified, unclipped pairs enter
waveforms.npz. Source records remain on disk even when verification fails.
"""
import csv
from contextlib import ExitStack, closing
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import time
from types import SimpleNamespace

import numpy as np
import pyvisa
import serial
from serial.tools import list_ports

from .board_protocol import Session, forward_delta
from .analog import envelope_candidates, traces, measured_activity, save_signed_trace


def _json(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, allow_nan=False), encoding="utf-8")
    tmp.replace(path)


def _utc():
    return datetime.now(timezone.utc).isoformat()


def _marker_host_bounds(board,timing,marker_us):
    """USB only brackets latency. All geometric joins use MCU time."""
    elapsed=((int(marker_us)-int(board["imu"]["start_us"])) & 0xffffffff)*1e-6
    span=board["scope"]["chirps"]*board["scope"]["interval_us"]*1e-6
    err=.0001*(elapsed+span+.1)+2e-6
    lo=timing["command_host_s"]+elapsed-err
    hi=min(timing["board_complete_host_s"], timing.get("imu_start_host_upper_s",np.inf)+elapsed+err)
    return [lo,hi] if lo<=hi else None


def _cancel(event):
    if event is not None and event.is_set():
        raise InterruptedError("Operator stopped this recording")


def _ports():
    return [p.device for p in list_ports.comports() if (p.vid, p.pid) == (0xCAFE, 0x4000)]


def _one(items, label):
    if len(items) != 1:
        raise OSError(f"Expected one {label}. Found {len(items)}: {items}")
    return items[0]


def _scopes(manager):
    found = []
    for resource in manager.list_resources("USB?*::INSTR"):
        # The Keysight and legacy Agilent USB vendor IDs. Do not address
        # unrelated USB instruments or enumerate network VISA resources.
        if not re.search(r"::(?:0X2A8D|10893|0X0957|2391)::", resource.upper()):
            continue
        with closing(manager.open_resource(resource)) as scope:
            scope.timeout = 1500
            idn = scope.query("*IDN?").strip()
            if len(idn.split(",")) >= 2 and idn.split(",")[1].upper() == "DSOX1202G":
                found.append(dict(resource=resource, idn=idn, options=scope.query("*OPT?").strip()))
    return found


def _open_port():
    return serial.Serial(_one(_ports(), "native CAFE:4000 port"), 115200, timeout=.025, write_timeout=1)


def _power(port):
    port.reset_input_buffer()
    port.write(b"power adc\r")
    deadline = time.perf_counter() + .45
    while time.perf_counter() < deadline:
        line = port.readline().decode("ascii", errors="replace").strip()
        if line.startswith("BQ25883 ADC"):
            result = {"utc": _utc(), "line": line}
            result.update({k: int(v, 0) for k, v in re.findall(r"(\w+)=(-?\d+|0x[0-9A-Fa-f]+)(?=\s|$)", line)})
            return result
    return None


def discover():
    """Idle UI probe. A busy port is reported without resetting an active stream."""
    result = {"board_ports": _ports(), "scopes": [], "power": None, "errors": []}
    try:
        with closing(pyvisa.ResourceManager()) as rm:
            result["scopes"] = _scopes(rm)
    except Exception as error:
        result["errors"].append(str(error))
    if len(result["board_ports"]) == 1:
        try:
            with _open_port() as port:
                result["power"] = _power(port)
        except OSError as error:
            result["errors"].append(str(error))
    return result


def unwrap_markers(rows, expected, start_us):
    if len(rows) != expected:
        raise ValueError(f"Missing or extra MCU marker ({len(rows)} of {expected}); ambiguous train")
    last = int(start_us)
    timeline = []
    for index, (number, raw) in enumerate(rows, 1):
        if int(number) != index or not 0 <= int(raw) < 2**32:
            raise ValueError("MCU marker indices or raw timestamps invalid")
        last += forward_delta(int(raw), last & 0xffffffff, "MCU marker")
        timeline.append(last)
    return np.array(timeline, dtype=np.int64)


def join_markers(rows, tags, expected, interval_us, start_us):
    """Use complete cardinality, index order and accumulated *and* local timing."""
    times = unwrap_markers(rows, expected, start_us)
    tags = np.asarray(tags, dtype=float)
    if len(tags) != expected or expected < 2 or not np.all(np.isfinite(tags)):
        raise ValueError(f"Missing, extra or invalid scope segment ({len(tags)} of {expected}); ambiguous train")
    if np.any(np.diff(tags) <= 0):
        raise ValueError("Scope time tags must increase strictly")
    elapsed = (tags - tags[0]) * 1e6
    delta = times - times[0]
    # Relative clock tolerance is bounded by 100 ppm, with 4 us allowed for
    # DMA timestamping, timer quantization and the scope's tag quantization.
    if np.any(abs(elapsed - delta) > 4 + 1e-4 * delta):
        raise ValueError("Scope time tags disagree with relative MCU marker timing")
    if np.any(abs(np.diff(elapsed) - np.diff(delta)) > 4 + 1e-4 * interval_us):
        raise ValueError("Inter-segment timing mismatch")
    if np.any(abs(np.diff(times) - interval_us) > 4 + 1e-4 * interval_us):
        raise ValueError("MCU marker spacing disagrees with programmed interval")
    return times


def _board_capture(port, path, chirps, interval_us, duration_ms, cancel, timing, on_header=None,
                   *,on_heading=None,heading_calibration=None,heading_motion=None):
    args = SimpleNamespace(output=path, chirps=chirps, interval_us=interval_us, imu_only=duration_ms)
    command = f"imu-usb {duration_ms}" if duration_ms else f"scope-sweep {chirps} {interval_us}"
    timing["command"] = command
    with ExitStack() as stack:
        board = Session(args, stack)
        heading=None
        if on_heading is not None or heading_calibration is not None:
            from .live_heading import HeadingWorker
            heading=HeadingWorker(path,heading_calibration,heading_motion,on_heading)
            stack.callback(heading.close)
        log = stack.enter_context((path/"board-wire.bin").open("xb", buffering=0))
        arrivals = stack.enter_context((path/"usb-chunks.csv").open("x", newline="", encoding="ascii", buffering=1))
        writer = csv.writer(arrivals)
        writer.writerow(["offset", "bytes", "host_perf_s"])
        offset = 0
        offset_upper = float("inf")
        def lines():
            nonlocal offset, offset_upper
            pending = bytearray()
            deadline = time.perf_counter() + 3
            while time.perf_counter() < deadline:
                _cancel(cancel)
                block = port.read(min(port.in_waiting or 1, 8192))
                if not block:
                    continue
                stamp = time.perf_counter()
                writer.writerow([offset,len(block),stamp])
                offset += len(block)
                log.write(block)
                pending.extend(block)
                live_rows=[]
                def flush_rows():
                    if heading is None or not live_rows:
                        return
                    # Feed only rows that Session already validated and wrote.
                    profiles={i:v["profile"] for i,v in board.sensors.items() if "profile" in v}
                    heading.submit(list(live_rows),board.imu["start_us"],profiles,stamp)
                    live_rows.clear()
                while b"\n" in pending:
                    raw, _, pending = pending.partition(b"\n")
                    line = raw.decode("ascii", errors="replace").strip()
                    if line.startswith(("# imu", "# scope_")):
                        deadline = stamp + 3
                    if on_header is not None and line.startswith("# scope_sweep="):
                        on_header()
                    if line.startswith("# imu=") and "start_us" in board.imu:
                        timestamp = int(line[6:].split(",")[2])
                        elapsed = ((timestamp-board.imu["start_us"]) & 0xffffffff) * 1e-6
                        if elapsed < 601:
                            offset_upper = min(offset_upper, stamp - elapsed)
                    if heading and live_rows and not line.startswith("# imu="):
                        flush_rows()
                    yield line
                    if heading and line.startswith("# imu="):
                        live_rows.append(board.last_validated_row)
                flush_rows()
                if len(pending)>4096:
                    raise ValueError("Overlong board USB record")
            raise TimeoutError("Board USB stream timed out")
        board.write_report()
        try:
            _cancel(cancel)
            timing["command_host_s"] = time.perf_counter()
            port.write((command+"\r").encode("ascii"))
            board.consume(lines())
            timing["board_complete_host_s"] = time.perf_counter()
            if np.isfinite(offset_upper):
                timing["imu_start_host_upper_s"] = offset_upper
            if board.report["status"] != "complete":
                raise ValueError("Board closed train with status " + board.report["status"])
        except BaseException as error:
            board.report["reason"] = str(error) or type(error).__name__
            if board.scope or "start_us" in board.imu:
                try:
                    port.write(b"scope-sweep stop\r")
                except OSError:
                    pass
            raise
        finally:
            board.write_report()
    return json.loads((path/"session.json").read_text(encoding="utf-8"))


def capture_imu(directory, duration_ms, cancel=None):
    if not 1 <= duration_ms <= 600000:
        raise ValueError("IMU duration must be 1 through 600000 ms")
    path = Path(directory)
    path.mkdir(parents=True)
    timing = {"started_utc":_utc(), "mode":"IMU only, RF idle"}
    try:
        with _open_port() as port:
            port.reset_input_buffer()
            return _board_capture(port, path, None, None, duration_ms, cancel, timing)
    finally:
        _json(path/"transport.json", timing)


def _errors(scope):
    errors = []
    for _ in range(32):
        line = scope.query(":SYST:ERR?").strip()
        if int(line.partition(",")[0]) == 0:
            break
        errors.append(line)
    if errors:
        raise RuntimeError("Scope SCPI errors: " + " | ".join(errors))


def _channels(scope, configure):
    for ch in (1,2):
        scope.write(";".join(f":CHAN{ch}:{item}" for item in configure))


class CaptureRig:
    """Own both USB handles for successive verified bursts, then restore scope setup."""
    def __init__(self, probe_ratio=10., span_v=8., offset_v=1.65, ext_probe_ratio=1., mode="analog",
                 ch2_span_v=None, ch2_offset_v=None):
        if mode not in ("analog","external"):
            raise ValueError("Choose analog or external timing")
        self.mode = mode
        self.settings = dict(probe_ratio=float(probe_ratio), span_v=float(span_v),
                             offset_v=float(offset_v), ext_probe_ratio=float(ext_probe_ratio))
        self.settings.update(ch2_span_v=float(span_v if ch2_span_v is None else ch2_span_v),
                             ch2_offset_v=float(offset_v if ch2_offset_v is None else ch2_offset_v))
        if (not all(np.isfinite(v) for v in self.settings.values()) or min(probe_ratio, span_v, self.settings["ch2_span_v"], ext_probe_ratio)<=0):
            raise ValueError("Invalid scope settings")
        self.last_count = None

    def __enter__(self):
        self.stack = ExitStack()
        try:
            self.port = self.stack.enter_context(_open_port())
            self.power = _power(self.port)
            self.rm = self.stack.enter_context(closing(pyvisa.ResourceManager()))
            self.identity = _one(_scopes(self.rm), "DSOX1202G")
            self.s = self.stack.enter_context(closing(self.rm.open_resource(self.identity["resource"])))
            self.s.timeout = 2500
            self.s.chunk_size = 256*1024
            self.saved = self.s.query_binary_values(":SYST:SET?", datatype="B",container=bytes)
            self.was_running = bool(int(self.s.query(":OPER:COND?")) & 8)
            self.stack.callback(self._restore)
            self.configure()
            return self
        except BaseException:
            self.stack.close()
            raise

    def _restore(self):
        self.s.write(":STOP")
        self.s.write_binary_values(":SYST:SET ", self.saved, datatype="B")
        self.s.query("*OPC?")
        if self.was_running:
            self.s.write(":RUN")
        _errors(self.s)

    def __exit__(self, *exc):
        self.stack.close()

    def idle_power(self):
        """Caller owns this rig and may sample telemetry only between trains."""
        self.power = _power(self.port)
        return self.power

    def configure(self):
        s = self.s
        options = self.settings
        s.write(":STOP")
        _errors(s)
        _channels(s, ["DISP ON",f"PROB {options['probe_ratio']}","COUP DC","INV OFF","BWL OFF",
                      f"RANG {options['span_v']}",f"OFFS {options['offset_v']}"])
        s.write(f":CHAN2:RANG {options['ch2_span_v']};:CHAN2:OFFS {options['ch2_offset_v']}")
        external = self.mode == "external"
        acq,source = ("SEGM","EXT") if external else ("RTIM","CHAN1")
        s.write(f":ACQ:TYPE NORM;:ACQ:MODE {acq};:TIM:MODE MAIN;:TIM:REF CENT")
        if external:
            s.write(":TIM:RANG 400E-6;:TIM:POS -140E-6")
            s.write(f":EXT:PROB {options['ext_probe_ratio']};:EXT:RANG {8*options['ext_probe_ratio']};:EXT:UNIT VOLT")
        s.write(f":TRIG:MODE EDGE;:TRIG:EDGE:SOUR {source};:TRIG:EDGE:SLOP POS;:TRIG:EDGE:COUP DC;:TRIG:SWE NORM;:TRIG:HOLD 60E-9")
        if external:
            s.write(":EXT:LEV 1.5")
        else:
            s.write(f":TRIG:EDGE:LEV {options['offset_v']+options['span_v']*.46}")
        _errors(s)
        keys = ["ACQ:MODE","ACQ:TYPE","TIM:MODE","TIM:REF","TIM:RANG","TIM:POS",
                "TRIG:SWE","TRIG:MODE","TRIG:EDGE:SOUR","TRIG:EDGE:SLOP","TRIG:EDGE:COUP","TRIG:HOLD","EXT:LEV","EXT:PROB","EXT:RANG"]
        keys += [f"CHAN{ch}:{k}" for ch in (1,2) for k in ("DISP","COUP","PROB","RANG","OFFS","INV","BWL")]
        self.actual = {key:s.query(":"+key+"?").strip() for key in keys}
        _errors(s)
        for key, expected in {"ACQ:MODE":acq,"ACQ:TYPE":"NORM","TIM:MODE":"MAIN","TIM:REF":"CENT",
                              "TRIG:SWE":"NORM","TRIG:MODE":"EDGE","TRIG:EDGE:SOUR":source,
                              "TRIG:EDGE:SLOP":"POS","TRIG:EDGE:COUP":"DC"}.items():
            if self.actual[key] != expected:
                raise ValueError(f"Scope readback {key}={self.actual[key]}, expected {expected}")
        for key, target in {"TIM:RANG":.0004,"TIM:POS":-.00014,"EXT:LEV":1.5,"EXT:PROB":options["ext_probe_ratio"]}.items():
            if external and not np.isclose(float(self.actual[key]),target,rtol=.015,atol=1e-9):
                raise ValueError(f"Scope readback {key}={self.actual[key]}, expected {target}")
        for ch in (1,2):
            for key, target in (("DISP","1"),("COUP","DC"),("INV","0"),("BWL","0")):
                if self.actual[f"CHAN{ch}:{key}"] != target:
                    raise ValueError(f"CH{ch} {key} readback mismatch")
            prefix = "ch2_" if ch==2 else ""
            for key, target in (("PROB",options["probe_ratio"]),("RANG",options[prefix+"span_v"]),("OFFS",options[prefix+"offset_v"])):
                if not np.isclose(float(self.actual[f"CHAN{ch}:{key}"]),target,rtol=.02,atol=.015):
                    raise ValueError(f"CH{ch} {key} readback mismatch")

    def _arm(self, n, cancel):
        s = self.s
        if self.mode == "external" and self.last_count != n:
            s.write(f":ACQ:SEGM:COUN {n}")
            if int(s.query(":ACQ:SEGM:COUN?")) != n:
                raise RuntimeError(f"Scope did not accept {n} segments")
            self.last_count = n
        s.query(":AER?")
        s.query(":TER?")
        s.write(":SING")
        deadline = time.perf_counter() + 3
        while time.perf_counter() < deadline:
            _cancel(cancel)
            if int(s.query(":AER?")):
                break
            time.sleep(.005)
        else:
            raise TimeoutError("Scope did not arm")
        if int(s.query(":TER?")):
            raise ValueError("Scope triggered before the board command; check the selected trigger source and level")

    def capture(self, directory, chirps, interval_us, cancel=None,*,on_heading=None,heading_calibration=None,heading_motion=None):
        if not 2 <= chirps <= 64 or not 500 <= interval_us <= 1000000:
            raise ValueError("Timing-verified trains require 2–64 chirps and 500–1000000 µs intervals")
        path = Path(directory)
        path.mkdir(parents=True)
        meta = {"schema":1, "started_utc":_utc(), "status":"partial", "requested":chirps, "accepted":0,"mode":self.mode,
                "interval_us":interval_us, "scope":self.identity, "scope_settings":self.actual,
                "power_before_scan":self.power, "board_port":self.port.port,"timing":{}}
        _json(path/"capture.json",meta)
        s = self.s
        try:
            self.port.reset_input_buffer()
            if self.mode == "analog":
                # Capture pre-roll, the complete train and a quiet tail. About
                # 2 Mpts are shared on this instrument. A long turn uses short
                # independently validated bursts to maintain the sample rate.
                span = max(.08,chirps*interval_us*1e-6+.088)
                if span>.48:
                    raise ValueError("This two-wire train exceeds deep memory at 4 MSa/s; use fewer chirps per burst or a shorter stationary interval")
                s.write(f":TIM:RANG {span};:TIM:POS {span/2-.018}")
                for k in ("TIM:RANG","TIM:POS","TRIG:EDGE:LEV"):
                    self.actual[k] = s.query(":"+k+"?").strip()
                _errors(s)
            self._arm(chirps, cancel)
            meta["timing"]["armed_host_s"] = time.perf_counter()
            def force():
                if int(s.query(":TER?")):
                    raise ValueError("Scope triggered before firmware header; check CH1 range/level")
                meta["timing"]["force_host_before_s"] = time.perf_counter()
                s.write(":TRIG:FORC")
                meta["timing"]["force_host_after_s"] = time.perf_counter()
            board = _board_capture(self.port, path, chirps, interval_us, None, cancel, meta["timing"],
                                   force if self.mode=="analog" else None,
                                   on_heading=on_heading,heading_calibration=heading_calibration,heading_motion=heading_motion)
            marker_rows=_load_rows(path/"scope_markers.csv")
            if marker_rows:
                meta["newest_board_marker_host_bounds_s"] = _marker_host_bounds(board,meta["timing"],marker_rows[-1]["timestamp_us"])
            deadline = time.perf_counter()+.55
            while time.perf_counter()<deadline and int(s.query(":OPER:COND?")) & 8:
                _cancel(cancel)
                time.sleep(.01)
            active = bool(int(s.query(":OPER:COND?")) & 8)
            triggered = bool(int(s.query(":TER?")))
            if active:
                s.write(":STOP")
            meta["hardware_sample_rate_hz"]=float(s.query(":ACQ:SRAT?"))
            if self.mode == "external":
                available = int(s.query(":WAV:SEGM:COUN?"))
                meta.update(external_trigger_event=triggered,scope_segments=available)
                if not available:
                    raise ValueError("No external trigger received. Check J1 pin 6 to Ext Trig center, pin 5 ground, and probe attenuation.")
                self._read_segments(path, available, cancel)
                if not triggered or active:
                    raise ValueError(f"Incomplete fresh EXT acquisition ({available}/{chirps} segments); source retained")
            else:
                meta.update(triggered=triggered,phase_supported=False)
                if not triggered or active:
                    raise ValueError("No complete fresh continuous IF record")
                self._read_analog(path,meta)
                meta["timing"]["analog_raw_saved_host_s"]=time.perf_counter()
                axis,volts,raw = traces(path,meta)
                save_signed_trace(path,volts)
                meta["signed_voltage_file"]="analog-volts.npy"
                meta["transferred_sample_rate_hz"]=float(1/(axis[1]-axis[0]))
                meta["clip_or_hole_samples"]=[int(np.count_nonzero((v<=1)|(v>=255))) for v in raw]
                meta["signed_volts_min_max"]=[[float(np.min(v)),float(np.max(v))] for v in volts]
                meta["analog_timing"]=analyze_analog(path, board, meta, (axis,volts,raw))[1]
                if "reason" in meta["analog_timing"]:
                    meta.update(status="raw only",reason=meta["analog_timing"]["reason"])
                    return meta
            _json(path/"capture.json",meta)
            batch = rebuild_waveforms(path)
            meta.update(accepted=int(len(batch["marker_us"])), rejected_indices=batch["rejected_indices"].tolist(),
                        transferred_sample_rate_hz=float(1/(batch["time_s"][1]-batch["time_s"][0])))
            with (path/"waveforms.tmp").open("wb") as f:
                np.savez(f, **batch)
            (path/"waveforms.tmp").replace(path/"waveforms.npz")
            if meta["accepted"]:
                bounds=_marker_host_bounds(board,meta["timing"],batch["marker_us"][-1])
                if bounds:
                    meta["newest_chirp_host_bounds_s"] = bounds
            if not meta["accepted"]:
                raise ValueError("No usable chirps after clipping, time window and IMU coverage checks")
            meta["status"] = "complete" if meta["accepted"] == chirps else "partial"
            return meta
        except BaseException as error:
            meta["reason"] = str(error) or type(error).__name__
            # A CDC failure can leave an independent, completed scope record.
            # Preserve it only after a fresh trigger; it remains unjoined.
            if "command_host_s" in meta["timing"] and not meta.get("analog_channels") and not (path/"segments").exists():
                try:
                    fresh = bool(int(s.query(":TER?")))
                    if fresh:
                        s.write(":STOP")
                        if self.mode=="analog":
                            self._read_analog(path,meta)
                        else:
                            seen=int(s.query(":WAV:SEGM:COUN?"))
                            if seen:
                                self._read_segments(path,seen,None)
                except Exception as recovery_error:
                    meta["scope_recovery_error"] = str(recovery_error)
            raise
        finally:
            meta["timing"]["finished_host_s"] = time.perf_counter()
            meta["finished_utc"] = _utc()
            _json(path/"capture.json",meta)
            s.write(":STOP")

    def _read_segments(self, path, count, cancel):
        s = self.s
        parts = path/"segments"
        parts.mkdir()
        for index in range(1,count+1):
            _cancel(cancel)
            s.write(f":ACQ:SEGM:IND {index}")
            if int(s.query(":ACQ:SEGM:IND?")) != index:
                raise ValueError("Scope segment index readback mismatch")
            item = {"index":index,"tag_s":float(s.query(":WAV:SEGM:TTAG?")), "channels":[]}
            for ch in (1,2):
                s.write(f":WAV:SOUR CHAN{ch};:WAV:FORM BYTE;:WAV:UNS 1;:WAV:POIN:MODE RAW;:WAV:POIN 5000")
                pre = [float(v) for v in s.query(":WAV:PRE?").split(",")]
                raw = s.query_binary_values(":WAV:DATA?",datatype="B",container=bytes)
                name = f"{index:03d}-ch{ch}.bin"
                (parts/name).write_bytes(raw)
                item["channels"].append({"file":name,"preamble":pre})
                _json(parts/f"{index:03d}.json",item)
            _errors(s)

    def _read_analog(self,path,meta):
        meta["analog_channels"]=[]
        for ch in (1,2):
            s=self.s
            s.write(f":WAV:SOUR CHAN{ch};:WAV:FORM BYTE;:WAV:UNS 1;:WAV:POIN:MODE RAW;:WAV:POIN MAX")
            pre=[float(v) for v in s.query(":WAV:PRE?").split(",")]
            (path/f"analog-ch{ch}.bin").write_bytes(s.query_binary_values(":WAV:DATA?",datatype="B",container=bytes))
            meta["analog_channels"].append({"file":f"analog-ch{ch}.bin","preamble":pre})
            _json(path/"capture.json",meta)
        _errors(self.s)


def capture_burst(directory, chirps, interval_us, cancel=None, **scope_options):
    with CaptureRig(**scope_options) as rig:
        return rig.capture(directory, chirps, interval_us, cancel)


def _load_rows(path):
    with path.open(encoding="ascii",newline="") as stream:
        return list(csv.DictReader(stream))


def analyze_analog(path, board, meta, arrays=None):
    axis,volts,raw = traces(path,meta) if arrays is None else arrays
    dt = float(axis[1]-axis[0])
    ramp = board["scope"]["steps"]/board["scope"]["step_rate_hz"]
    n = int(meta["requested"])
    edges,info=envelope_candidates(volts,dt,n,meta["interval_us"]*1e-6,ramp,
                                   [c["preamble"][7] for c in meta["analog_channels"]])
    gates=measured_activity(volts,dt,(n-1)*meta["interval_us"]*1e-6)
    info["broad_activity_epochs"]=gates
    if edges is not None and gates:
        if not any(g["start_from_record_s"]<=edges[0]-ramp+g["time_bin_s"] and
                   g["end_from_record_s"]>=edges[-1]-g["time_bin_s"] for g in gates):
            info["reason"]="Candidate ramp sequence lies outside the observed broad RF activity interval"
    if dt>1/4e6*(1+1e-8):
        info["reason"]="Continuous IF transferred below 4 MSa/s"
    return edges,info


def rebuild_waveforms(directory, drop_marker=None, drop_segment=None, interrupt_imu=None):
    """Deterministic verification of source records with optional replay-only faults.

    interrupt_imu=(sensor_id, first_mcu_us, last_mcu_us), inclusive in
    unwrapped train time. Drop arguments are one-based recorded index numbers.
    """
    path = Path(directory)
    meta = json.loads((path/"capture.json").read_text(encoding="utf-8"))
    board = json.loads((path/"session.json").read_text(encoding="utf-8"))
    if board["status"] != "complete":
        raise ValueError("Incomplete board recording")
    analog = bool(meta.get("analog_channels"))
    trigger_field = "triggered" if analog else "external_trigger_event"
    if not meta.get(trigger_field):
        raise ValueError("Missing recorded fresh scope trigger event")
    n = int(meta["requested"])
    start = int(board["imu"]["start_us"])
    rows = [(int(r["index"]),int(r["timestamp_us"])) for r in _load_rows(path/"scope_markers.csv") if int(r["index"])!=drop_marker]
    segments = []
    for info in sorted((path/"segments").glob("*.json")):
        item = json.loads(info.read_text(encoding="utf-8"))
        if item["index"] != drop_segment:
            segments.append(item)
    if analog:
        ends,info = analyze_analog(path,board,meta)
        if ends is None or "reason" in info:
            raise ValueError(info["reason"])
        if drop_segment is not None:
            raise ValueError("Missing independently observed analog ramp; ambiguous train")
        axis_full,volts_full,raw_full=traces(path,meta)
        tags=ends
        times = unwrap_markers(rows,n,start)
        if np.any(abs(np.diff(times)-meta["interval_us"])>4 + meta["interval_us"]*1e-4):
            raise ValueError("Firmware marker spacing disagrees with request")
        residual = (tags-tags[0])-(times-times[0])*1e-6
        if np.any(abs(residual)>3*info["bin_s"]+(times-times[0])*1e-10):
            raise ValueError("Independent IF ramp and MCU timelines disagree")
        dt=axis_full[1]-axis_full[0]
        guard=info["gate_uncertainty_s"]
        ramp=board["scope"]["steps"]/board["scope"]["step_rate_hz"]
        offsets=np.arange(int(np.ceil((-ramp+guard)/dt)),int(np.floor(-guard/dt))+1)
        if len(offsets)<128:
            raise ValueError("No adequately timed interior of the ramp")
        axis=offsets*dt
        segments=[{"index":i+1} for i in range(n)]
    elif [item["index"] for item in segments] != list(range(1,n+1)):
        raise ValueError("Missing or extra numbered scope segments; ambiguous train")
    else:
        tags = [item["tag_s"] for item in segments]
        times = join_markers(rows,tags,n,int(meta["interval_us"]),start)
    imu = {1:[],2:[]}
    for sample in _load_rows(path/"imu.csv"):
        sensor = int(sample["sensor_id"])
        tick = start + ((int(sample["timestamp_us"])-start)&0xffffffff)
        if interrupt_imu and sensor == interrupt_imu[0] and interrupt_imu[1] <= tick <= interrupt_imu[2]:
            continue
        imu[sensor].append(tick)
    imu = {sid:np.sort(arr) for sid,arr in imu.items()}
    ramp = board["scope"]["steps"] / board["scope"]["step_rate_hz"]
    accepts, data, rejects = [], [], []
    if not analog:
        axis = None
    for i,(item,marker) in enumerate(zip(segments,times)):
        pair = []
        good = True
        if analog:
            indices = round(tags[i]/dt)+offsets
            if indices[0]<0 or indices[-1]>=len(axis_full):
                raise ValueError("Analog ramp extends outside recorded memory")
            codes=raw_full[:,indices]
            good=not np.any((codes<=1)|(codes>=255))
            pair=volts_full[:,indices]
        elif len(item["channels"]) != 2:
            raise ValueError("Missing receiver waveform")
        for ch, channel in enumerate(item.get("channels",[]),1):
            expected_name = f"{i+1:03d}-ch{ch}.bin"
            if channel["file"] != expected_name:
                raise ValueError("Segment channel identity mismatch")
            raw = np.frombuffer((path/"segments"/expected_name).read_bytes(), dtype=np.uint8)
            pre = np.asarray(channel["preamble"], dtype=float)
            if len(pre)!=10 or not np.isfinite(pre).all() or pre[0]!=0 or pre[1]!=0 or raw.size!=pre[2] or pre[7]<=0:
                raise ValueError("Invalid BYTE/normal waveform preamble or truncated source")
            dt,x0,xref,dy,y0,yref = pre[4:]
            if not 0<dt<=1/4e6*(1+1e-8):
                raise ValueError(f"Transferred sample interval {dt} s exceeds the 4 MSa/s requirement")
            t = x0 + (np.arange(len(raw))-xref)*dt
            if len(t)<2 or t[0] > -.00034 + 2*dt or t[-1] < .00006 - 2*dt or t[0] > -ramp:
                raise ValueError("Scope trace does not cover 340 µs before and 60 µs after trigger")
            if axis is None:
                axis = t
            elif len(t)!=len(axis) or not np.allclose(t,axis,rtol=0,atol=.25*dt):
                raise ValueError("Receiver or segment time grids differ")
            use = (t >= -ramp) & (t<=0)
            good &= not np.any((raw[use]<=1) | (raw[use]>=255))
            pair.append(((raw.astype(float)-yref)*dy+y0).astype(np.float32))
        for ticks in imu.values():
            # Require nearby data on both sides of the RF ramp. Longer outages
            # cannot be assigned a pose, regardless of USB packet arrival time.
            left = np.searchsorted(ticks, marker-ramp*1e6,"right")-1
            right = np.searchsorted(ticks, marker,"left")
            good &= left>=0 and right<len(ticks) and marker-ticks[max(0,left)]<5000 and ticks[right]-marker<5000
        if good:
            accepts.append(i)
            data.append(pair)
        else:
            rejects.append(i+1)
    take = np.asarray(accepts,dtype=int)
    return dict(volts=np.asarray(data,dtype=np.float32).reshape(-1,2,len(axis)),time_s=axis,marker_us=times[take],
                marker_index=take+1,segment_s=np.array(tags)[take],rejected_indices=np.array(rejects,dtype=int))
