"""Capture, outage and clock-domain regressions. Fixtures never enter field profiles."""
import csv
import json
from pathlib import Path
import tempfile
import unittest

import numpy as np

from radar.analog import envelope_candidates
from radar.capture import join_markers, rebuild_waveforms, _board_capture


class CaptureTests(unittest.TestCase):
    def test_usb_disconnect_preserves_received_bytes_and_complete_imu_rows(self):
        wire=(b"# imu_usb=1,start_us=1000,duration_ms=200\n"
              b"# imu_profile=1,odr_hz=833,accel_ng_per_lsb=61000,gyro_udps_per_lsb=8750\n"
              b"# imu_profile=2,odr_hz=800,accel_ng_per_lsb=61035,gyro_udps_per_lsb=7629\n"
              b"# imu=1,2,1100,0,1,2,3,4,5\n# imu=2,3,11")
        class LostPort:
            def __init__(self):
                self.remaining=wire
                self.commands=[]
            @property
            def in_waiting(self):
                return len(self.remaining)
            def read(self,n):
                if not self.remaining:
                    raise OSError("USB disconnected")
                block,self.remaining=self.remaining[:n],self.remaining[n:]
                return block
            def write(self,cmd):
                self.commands.append(cmd)
        with tempfile.TemporaryDirectory() as d:
            port=LostPort()
            p=Path(d)
            with self.assertRaisesRegex(OSError,"USB disconnected"):
                _board_capture(port,p,None,None,200,None,{})
            self.assertEqual((p/"board-wire.bin").read_bytes(),wire)
            self.assertEqual(len((p/"imu.csv").read_text().splitlines()),2)
            self.assertEqual(json.loads((p/"session.json").read_text())["status"],"incomplete")
            self.assertEqual(port.commands,[b"imu-usb 200\r",b"scope-sweep stop\r"])

    def test_external_count_spacing_and_wrap(self):
        start=2**32-17000
        m=[(i+1,(start+5000+i*10000)%2**32) for i in range(4)]
        t=np.arange(4)*.01
        np.testing.assert_array_equal(join_markers(m,t,4,10000,start),start+5000+np.arange(4)*10000)
        for rows,tags in ((m[1:],t),(m,t[1:]),(m,t+[0,.00025,0,0]),(m,[0,0,.01,.02])):
            with self.assertRaises(ValueError):
                join_markers(rows,tags,4,10000,start)

    def test_broad_rf_on_alone_supplies_no_ramp_identity(self):
        rng=np.random.default_rng(5)
        dt=2e-7
        a=rng.normal(0,.001,(2,500000))
        a[:,100000:400000] *= 50
        edges,info=envelope_candidates(a,dt,6,.01,.0003175,[.01,.01])
        self.assertIsNone(edges)
        self.assertIn("reason",info)

    def test_external_segments_replay_independent_signed_scaling_and_clip(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)
            self.generate_analog(p)
            meta=json.loads((p/"capture.json").read_text())
            del meta["analog_channels"]
            meta.update(mode="external",external_trigger_event=True)
            (p/"capture.json").write_text(json.dumps(meta))
            parts=p/"segments"
            parts.mkdir()
            for i in range(1,9):
                record={"index":i,"tag_s":(i-1)*.005,"channels":[]}
                for ch in (1,2):
                    points=2000
                    codes=np.full(points,120 if ch==1 else 140,dtype=np.uint8)
                    if i==2 and ch==2:
                        codes[500]=255
                    entry={"file":f"{i:03d}-ch{ch}.bin","preamble":[0,0,points,1,2e-7,-.00034,0,.01*ch,0,128]}
                    codes.tofile(parts/entry["file"])
                    record["channels"].append(entry)
                (parts/f"{i:03d}.json").write_text(json.dumps(record))
            result=rebuild_waveforms(p)
            self.assertEqual(list(result["marker_index"]),[1,3,4,5,6,7,8])
            self.assertEqual(list(result["rejected_indices"]),[2])
            np.testing.assert_allclose(result["volts"][0,:,0],[-.08,.24],rtol=1e-6)
            with self.assertRaises(ValueError):
                rebuild_waveforms(p,drop_segment=5)

    def generate_analog(self,p):
        dt=2e-7
        end=.02+np.arange(8)*.005
        axis=np.arange(450000)*dt
        start=2**32-30000
        times=(start+np.rint(end*1e6).astype(int))%2**32
        waveform=np.zeros(len(axis))
        for edge in end:
            gate=(axis>edge-.0003175)&(axis<=edge)
            waveform[gate]=np.sin(2*np.pi*50000*axis[gate])
        meta={"mode":"analog","requested":8,"interval_us":5000,"analog_channels":[],"triggered":True}
        for ch in (1,2):
            name=f"analog-ch{ch}.bin"
            np.round(waveform*60+128).astype(np.uint8).tofile(p/name)
            meta["analog_channels"].append({"file":name,"preamble":[0,0,len(axis),1,dt,-.008,0,.01,0,128]})
        (p/"capture.json").write_text(json.dumps(meta))
        board={"status":"complete","imu":{"start_us":start},"scope":{"steps":254,"step_rate_hz":800000}}
        (p/"session.json").write_text(json.dumps(board))
        with (p/"scope_markers.csv").open("w",newline="") as f:
            out=csv.writer(f)
            out.writerow(["index","timestamp_us"])
            out.writerows(enumerate(times,1))
        with (p/"imu.csv").open("w",newline="") as f:
            out=csv.writer(f)
            out.writerow(["sensor_id","timestamp_us"])
            for t in range(start,start+70000,1000):
                out.writerows([[1,t%2**32],[2,t%2**32]])
        return start

    def test_replay_after_usb_gap_does_not_reindex_an_old_chirp(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)
            start=self.generate_analog(p)
            full=rebuild_waveforms(p)
            self.assertEqual(full["volts"].shape[:2],(8,2))
            self.assertEqual(int(full["marker_us"][-1]), start+55000)
            self.assertLess(max(full["time_s"]),0)
            partial=rebuild_waveforms(p,interrupt_imu=(2,start+27500,start+42000))
            self.assertLess(len(partial["marker_us"]),8)
            for i,number in enumerate(partial["marker_index"]):
                np.testing.assert_array_equal(partial["volts"][i],full["volts"][number-1])
                self.assertEqual(partial["marker_us"][i],full["marker_us"][number-1])
            for fault in ({"drop_marker":2},{"drop_segment":3}):
                with self.assertRaises(ValueError):
                    rebuild_waveforms(p,**fault)
            board=json.loads((p/"session.json").read_text())
            board["status"]="incomplete"
            (p/"session.json").write_text(json.dumps(board))
            with self.assertRaisesRegex(ValueError,"Incomplete board"):
                rebuild_waveforms(p)


if __name__=="__main__":
    unittest.main()
