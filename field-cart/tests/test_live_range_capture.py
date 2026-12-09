"""Exercise the continuous controller with an idle board and scope test double."""
from contextlib import contextmanager
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from radar import live_range_capture as live, store


class LiveRecorderTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.session=Path(self.tmp.name)
        layout=store.defaults()
        store.write(self.session/"layout.json",layout)
        store.write(self.session/"manifest.json",dict(synthetic=False,layout_hash=store.digest(layout)))
        self.cancel=threading.Event()
        self.pause=threading.Event()
        self.state=False
        self.rf_events=[]
        self.windows=[]
        self.profile=dict(id="offline-fixture",settings=dict(program={'mode':'triangle'},
                          vertical={},scope='fake scope',layout_hash=store.digest(layout),sample_rate_hz=1.e7))

    @contextmanager
    def rig(self,log,report,enable_on_open):
        self.assertFalse(enable_on_open)
        try:
            report["rf_ready"]=dict(ready=self.state)
            yield 'fake board',SimpleNamespace(identity={"idn":"fake scope"},actual={})
        finally:
            self.rf_events.append(("restored",False))
            self.state=False

    def set_ready(self,board,enabled):
        self.state=enabled
        self.rf_events.append(("command",enabled))
        return dict(ready=enabled)

    def acquire(self,board,rig,root,row,save_volts,cancel,expected_program):
        self.assertTrue(self.state)
        self.assertFalse(save_volts)
        self.assertIsNone(row["scene_stationary"])
        self.assertEqual(expected_program,self.profile["settings"]["program"])
        self.windows.append(row)
        p=root/row["window"]
        p.mkdir()
        for ch in (1,2):(p/f"analog-ch{ch}.bin").write_bytes(bytes([ch])*100)
        store.write(p/"capture.json",dict(first_sample_host_bounds_s=[3.,3.1],
                    last_sample_host_bounds_s=[3.04,3.14],raw_ready_host_s=3.25))
        return dict(scope_host_bounds_s=[3.,3.14],points_per_rx=100,sample_rate_hz=1.e7,
                    valid_rx=[True,True],clip_or_hole_samples=[0,0])

    def run_controller(self,cb,**opts):
        with patch("radar.parked_range.load_profile",return_value=self.profile), \
             patch.object(live,"bench_rig",self.rig),patch.object(live,"set_rf_ready",self.set_ready), \
             patch.object(live,"acquire",self.acquire):
            return live.collect_windows(self.session,self.cancel,self.pause,cb,interval_s=.025,**opts)

    def test_independent_playbacks_and_processing(self):
        notified=[]
        def slow(path):
            if not notified:
                end=time.monotonic()+2
                while len(self.windows)<4 and time.monotonic()<end:time.sleep(.005)
                self.assertGreaterEqual(len(self.windows),4)
            self.assertTrue((path/"analog-ch2.bin").is_file())
            self.assertFalse((path/"analog-volts.npy").exists())
            notified.append(path)
        r=self.run_controller(slow,max_windows=6)
        self.assertEqual([w["repeat"] for w in self.windows],[1,2,3,4,1,2])
        self.assertEqual([w["capture_sequence"] for w in self.windows],list(range(1,7)))
        self.assertEqual(r["notified_windows"],6)
        self.assertEqual(r["raw_bytes"],1200)
        self.assertFalse(self.state)

    def test_pause_turns_rails_off_and_resume_starts_fresh_epoch(self):
        toggled=[]
        def on_window(path):
            if not toggled:
                toggled.append(True)
                self.pause.set()
                end=time.monotonic()+2
                while self.state and time.monotonic()<end:time.sleep(.005)
                self.assertFalse(self.state)
                self.pause.clear()
        r=self.run_controller(on_window,max_windows=3)
        self.assertEqual(r["pause_count"],1)
        self.assertEqual([w["continuity_epoch"] for w in self.windows],[1,2,2])
        self.assertEqual([w["repeat"] for w in self.windows],[1,1,2])
        self.assertEqual(self.rf_events,[("command",True),("command",False),("command",True),("restored",False)])

    def test_storage_reserve_stops_before_rf_enable(self):
        with patch.object(live.shutil,"disk_usage",return_value=SimpleNamespace(free=1023)):
            r=self.run_controller(None,reserve_bytes=1024)
        self.assertEqual(r["status"],"stopped")
        self.assertIn("Storage reserve",r["stop_reason"])
        self.assertEqual(self.windows,[])
        self.assertEqual(self.rf_events,[("restored",False)])

    def test_callback_failure_releases_board_and_saves_raw(self):
        def fail(path):raise ValueError("Unreadable plot")
        with self.assertRaisesRegex(ValueError,"Unreadable plot"):
            self.run_controller(fail)
        r=store.read(self.session/"slope-windows"/"live-capture.json")
        self.assertEqual(r["completed_windows"],1)
        self.assertEqual(r["status"],"partial")
        self.assertFalse(self.state)
        self.assertTrue((self.session/"slope-windows"/"window-000001"/"analog-ch1.bin").is_file())
