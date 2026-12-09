import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
import numpy as np
from radar.capture import _board_capture
from radar.live_heading import HeadingFilter


U32=2**32
ORIGIN=U32-80000
PROFILE={"odr_hz":800,"gyro_udps_per_lsb":10000,"accel_ng_per_lsb":61000}
CFG={"observable_yaw":True,"sensors":{str(i):dict(
     mount=np.eye(3).tolist(),accel_matrix=np.eye(3).tolist(),gyro_bias=[0.,0.,0.],accel_bias=[0.,0.,0.],
     gyro_delay_us=0,accel_delay_us=0,gyro_std=.002,accel_std=.1,firmware_profile=PROFILE)
     for i in (1,2)}}
MOTION={"mode":"heading","heading_deg":-30.,"anchor_confirmed":True,"stop_confirmed":True}


def row(i,n):
    return (i,n,(ORIGIN+n*1250)%U32,0,0,16393,0,0,-1000)


class LiveHeadingTests(unittest.TestCase):
    def test_stream_wrap_native_clock_stale_sensor_and_unobserved_gap(self):
        f=HeadingFilter(CFG,MOTION)
        events=[]
        for n in range(180):
            group=[row(i,n) for i in (1,2) if not (i==2 and 52<n<120)]
            events+=f.ingest(group,ORIGIN,{1:PROFILE,2:PROFILE},float(n))
        self.assertGreater(events[-1]["mcu_tick_us"],U32)
        elapsed=events[-1]["time_since_train_start_s"]
        self.assertAlmostEqual(events[-1]["turn_right_deg"],10*elapsed,places=4)
        self.assertAlmostEqual(events[-1]["field_heading_right_deg"],30+10*elapsed,places=4)
        self.assertTrue(any(any("outside" in m for m in e["flags"]) for e in events))
        self.assertGreater(events[-1]["yaw_sigma_deg"],events[0]["yaw_sigma_deg"])
        self.assertGreater(events[-1]["sequence_gaps"][1],0)
        later=[]
        for n in range(390,480):
            later+=f.ingest([row(1,n),row(2,n)],ORIGIN,{1:PROFILE,2:PROFILE},float(n))
        self.assertFalse(later[-1]["valid"])
        self.assertFalse(later[-1]["field_anchored"])
        self.assertFalse(later[-1]["if_registered"])

    def test_publication_before_end_of_firmware_train(self):
        # The fake wire withholds the remainder until a live heading callback.
        # A callback once the board footer arrives cannot pass this test.
        gate=threading.Event()
        events=[]
        live_header=[]
        def callback(e):
            events.append(e)
            if e.get("valid") and e["time_since_train_start_s"]>.060 and not gate.is_set():
                live_header.append(json.loads((p/"session.json").read_text(encoding="utf-8")))
                gate.set()
        lines=["# scope_sweep=1,chirps=8,interval_us=20000,start_hz=5705000000,step_hz=767708,steps=254,step_rate_hz=800000,marker=last_step_fall,clock=tim5_us",
               f"# imu_usb=1,start_us={ORIGIN},duration_ms=0"]
        for k in (1,2):
            lines.append(f"# imu_profile={k},odr_hz=800,accel_ng_per_lsb=61000,gyro_udps_per_lsb=10000")
        lines.extend("# imu="+",".join(map(str,row(i,n))) for n in range(85) for i in (1,2))
        tail=["# imu="+",".join(map(str,row(i,n))) for n in range(85,160) for i in (1,2)]
        tail.extend(f"# scope_marker={i+1},t_us={(ORIGIN+18000+i*20000)%U32}" for i in range(8))
        tail.extend([f"# imu_stats={i},sent=160,missed=0,overruns=0,errors=0" for i in (1,2)])
        tail.extend([f"# imu_end=complete,end_us={(ORIGIN+200000)%U32}","# scope_status=complete,markers=8"])
        class Port:
            def __init__(self):
                self.buf=("\n".join(lines)+"\n").encode()
                self.tail=("\n".join(tail)+"\n").encode()
                self.received_footer=False
            @property
            def in_waiting(self):
                return min(1024,len(self.buf) or len(self.tail))
            def read(self,size):
                if not self.buf:
                    if not gate.wait(2):
                        raise AssertionError("No valid live yaw before train footer")
                    self.received_footer=True
                    self.buf,self.tail=self.tail,b""
                chunk,self.buf=self.buf[:size],self.buf[size:]
                return chunk
            def write(self,command):
                return len(command)
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)
            port=Port()
            report=_board_capture(port,p,8,20000,None,None,{},
                       on_heading=callback,heading_calibration=CFG,heading_motion=MOTION)
            self.assertEqual(report["status"],"complete")
            self.assertTrue(port.received_footer)
            self.assertEqual(live_header[0]["status"],"incomplete")
            self.assertEqual(live_header[0]["scope"]["step_rate_hz"],800000)
            self.assertEqual(live_header[0]["scope"]["markers_received"],0)
            self.assertEqual(report["imu"]["sensors"]["1"]["rows"],160)
            saved=[json.loads(line) for line in (p/"live-heading.jsonl").read_text(encoding="utf-8").splitlines()]
            self.assertGreaterEqual(len(saved),3)
            self.assertEqual(len(saved),len(events))
            self.assertTrue(all(e["if_registered"] is False for e in saved))
            self.assertLess(events[0]["time_since_train_start_s"],.02)
