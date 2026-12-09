import csv
import math
from pathlib import Path
import tempfile
import unittest

from radar import imu_monitor, pose, store
from test_pose import fixture, MOTION


class ImuMonitorTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)
        self.rows,self.s,self.c=fixture()
        origin=self.s["imu"]["start_us"]
        store.write(self.path/"session.json",self.s)
        with (self.path/"imu.csv").open("w",newline="") as f:
            w=csv.writer(f);w.writerow(pose.FIELDS);w.writerows(self.rows)
        with (self.path/"scope_markers.csv").open("w",newline="") as f:
            w=csv.writer(f);w.writerow(["index","timestamp_us"])
            for i in range(1,8):w.writerow([i,(origin+i*100000)%pose.U32])
        hdr=[f"# imu_usb=1,start_us={origin},duration_ms=0"]
        for sid in (1,2):
            p=self.s["imu"]["sensors"][str(sid)]["profile"]
            hdr.append(f"# imu_profile={sid},odr_hz={p['odr_hz']},accel_ng_per_lsb={p['accel_ng_per_lsb']},gyro_udps_per_lsb={p['gyro_udps_per_lsb']}")
        (self.path/"board-wire.bin").write_bytes(("\r\n".join(hdr)+"\r\n").encode())

    def test_field_heading_with_separate_board_marker_geometry(self):
        r=imu_monitor.digital_motion(self.path,self.c,MOTION,save=True)
        self.assertTrue(r["field_anchored"])
        check=imu_monitor.check_finish(r,7,heading_right_deg=-math.degrees(.21),midpoint_m=[-math.sin(.21),math.cos(.21)])
        self.assertLess(abs(check["estimators"]["fused"]["heading_error_deg"]),.01)
        self.assertLess(check["estimators"]["fused"]["position_error_m"],.001)
        self.assertFalse((self.path/"waveforms.npz").exists())

    def test_local_frame_does_not_report_field_position(self):
        r=imu_monitor.digital_motion(self.path,self.c,dict(MOTION,anchor_confirmed=False))
        self.assertEqual(r["status"],"within-train heading change")
        e=r["markers"][-1]["estimators"]["fused"]
        self.assertNotIn("field_heading_deg",e)
        self.assertNotIn("midpoint_m",e)
        self.assertAlmostEqual(e["turn_from_train_start_deg"],-math.degrees(.21),places=2)

    def test_live_incomplete_row_and_calibration_gating(self):
        with (self.path/"imu.csv").open("ab") as out:out.write(b"1,423")
        r=imu_monitor.preview_state(self.path,self.c,dict(MOTION,anchor_confirmed=False))
        self.assertTrue(r["valid"],r)
        self.assertLess(r["turn_right_deg"],-13.)
        self.assertNotIn("field_heading_right_deg",r)
        self.assertFalse(imu_monitor.preview_state(self.path,{},MOTION)["valid"])
