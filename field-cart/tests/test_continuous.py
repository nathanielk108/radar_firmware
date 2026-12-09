"""A paired fake MCU/scope checks trigger order, durable callbacks and failures."""
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from types import SimpleNamespace

import numpy as np
from radar.continuous import capture_turn


class ClockedScope:
    def __init__(self):
        self.triggered=False
        self.source=1
        self.window=0
    def write(self,cmd):
        if cmd==":TRIG:FORC":
            self.triggered=True
            self.window+=1
        if cmd.startswith(":WAV:SOUR"):
            self.source=1 if "CHAN1" in cmd else 2
    def query(self,cmd):
        if cmd==":TER?":
            flag=self.triggered;self.triggered=False
            return str(int(flag))
        if cmd==":OPER:COND?":return "0"
        if cmd==":SYST:ERR?":return '+0,"No error"'
        if cmd==":ACQ:SRAT?":return "4000000"
        if cmd==":WAV:PRE?":return "0,0,40000,1,0.00000025,-0.002,0,0.01,0,128"
        return "+0"
    def query_binary_values(self,cmd,**kw):
        return bytes([100+self.source+self.window])*40000


class Rig:
    last=None
    def __init__(self,**options):
        self.s=ClockedScope()
        self.identity={"idn":"simulated"}
        self.power={}
        self.actual={}
        self.port=SimpleNamespace(port="COM-SIMULATED",reset_input_buffer=lambda:None)
        self.armed=False
        Rig.last=self
    def reset_input_buffer(self):pass
    def _arm(self,*args): self.armed=True
    def __enter__(self):return self
    def __exit__(self,*args):pass


class ContinuousTests(unittest.TestCase):
    def run_double(self, fail=False):
        callbacks=[]
        release=threading.Event()
        def board(port,path,n,interval,duration,cancel,timing,header):
            self.assertTrue(Rig.last.armed)
            header()
            if not fail:
                self.assertTrue(release.wait(2))
            else:
                time.sleep(.04)
            self.assertFalse(cancel.is_set())
            (path/"session.json").write_text(json.dumps({"status":"complete"}))
            (path/"scope_markers.csv").write_text("index,timestamp_us\n1,1234\n")
        def callback(path,m):
            self.assertTrue((path/"analog-volts.npy").exists())
            self.assertEqual(np.load(path/"analog-volts.npy").shape,(2,40000))
            self.assertTrue(m["triggered"])
            self.assertEqual(m["associated_poses"],0)
            self.assertEqual(m["accepted"],0)
            callbacks.append(path)
            if len(callbacks)>=3:
                release.set()
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"turn"
            with patch("radar.continuous.CaptureRig",Rig),patch("radar.continuous._board_capture",board):
                if fail:
                    with patch("radar.continuous._scope_window",side_effect=OSError("scope unplugged")):
                        r=capture_turn(p,32,1000,on_window=callback)
                else:
                    r=capture_turn(p,32,1000,on_window=callback)
            self.assertEqual(json.loads((p/"session.json").read_text())["status"],"complete")
            self.assertEqual(len(r["windows"]),len(callbacks))
            self.assertEqual(json.loads((p/"capture.json").read_text())["associated_if_chirps"],0)
            return r

    def test_streams_independent_windows_during_one_train(self):
        r=self.run_double()
        self.assertGreaterEqual(len(r["windows"]),3)
        self.assertEqual(r["status"],"complete")
        self.assertIn("previous_gap_host_bounds_s",r["windows"][1])

    def test_scope_disconnect_preserves_digital_train(self):
        r=self.run_double(fail=True)
        self.assertEqual(r["status"],"digital only")
        self.assertIn("unplugged",r["failed_windows"][0]["reason"])
