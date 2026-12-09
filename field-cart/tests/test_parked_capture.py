"""Offline console/timeout fixtures; never opens an instrument."""
import io
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock,patch
from radar import parked_capture as slope


class Console:
    def __init__(self,active=False):
        self.commands=[]
        self.queue=[]
        self.active=active
        self.mode="cw"
        self.duration=None
        self.dwell=0.

    def status(self):
        state="active" if self.active else "stopped"
        band="min_mhz=5800.000000 max_mhz=5800.000000" if self.mode=="cw" else "min_mhz=5705.000000 max_mhz=5899.997787"
        self.queue.append(f"PLL {self.mode} state={state} {band}")
        if self.mode!="cw":
            self.queue.append(f"steps=254 span_hz=194997787 duration_us={self.duration:.3f} delay_us={self.dwell:.3f} parabolic=0 steps2=0 span2_hz=0 fsk_hz=0")

    def write(self,raw):
        cmd=raw.decode().strip()
        self.commands.append(cmd)
        if cmd=="pll start":
            self.active=True
            self.queue.append("PLL waveform started")
        elif cmd=="pll stop":
            self.active=False
            self.queue.append("PLL waveform stopped")
        elif cmd=="pll status":
            self.status()
        elif cmd.startswith("pll "):
            _,self.mode,*words=cmd.split()
            if self.mode!="cw":
                self.duration=330.2 if words[3]=="318" else 635.
                self.dwell=float(words[5]) if len(words)>4 else 0.
            self.status()

    def readline(self):
        if self.queue:
            return (self.queue.pop(0)+"\r\n").encode()
        time.sleep(.001)
        return b""


class Tests(unittest.TestCase):
    def test_nonidle_untouched(self):
        port=Console(True)
        with self.assertRaisesRegex(RuntimeError,"left running"):
            slope.idle_check(slope.Board(port,io.StringIO()))
        self.assertEqual(port.commands,["pll status"])

    def test_all_modes_and_quantized_fast_saw(self):
        def window(rig,path,span,stop):
            t=time.perf_counter()
            path.mkdir()
            time.sleep(.042)
            return dict(first_sample_host_bounds_s=[t,t+.001],last_sample_host_bounds_s=[t+.039,t+.040],
                        clip_or_hole_samples=[0,0],analog_channels=[dict(preamble=[0,0,160000])],sample_rate_hz=4e6)
        with tempfile.TemporaryDirectory() as tmp,patch.object(slope,"_scope_window",window):
            for row in slope.PLAN[:4]:
                port=Console()
                wf=slope.acquire(slope.Board(port,io.StringIO()),Mock(),Path(tmp),row)
                self.assertEqual(wf["status"],"complete")
                self.assertFalse(port.active)
                if row["condition"]=="saw318":
                    self.assertAlmostEqual(wf["program"]["cycle_us"],1000.,delta=1.)
                    self.assertIn("delay 668",wf["program_command"])
                    self.assertAlmostEqual(wf["program"]["duration_us"],330.2)

    def test_scope_timeout_cannot_hold_playback_open(self):
        port=Console()
        def fail(*args):
            time.sleep(slope.RF_BUDGET+.10)
            self.assertFalse(port.active)
            raise RuntimeError("VISA timeout")
        with tempfile.TemporaryDirectory() as tmp,patch.object(slope,"_scope_window",fail):
            with self.assertRaisesRegex(RuntimeError,"VISA timeout"):
                slope.acquire(slope.Board(port,io.StringIO()),Mock(),Path(tmp),slope.PLAN[0])
            wf=slope.store.read(Path(tmp)/"window-0001"/"waveform.json")
            self.assertLess(wf["stop_command_host_s"]-wf["start_command_host_s"],slope.RF_BUDGET+.05)


if __name__=="__main__":
    unittest.main()
