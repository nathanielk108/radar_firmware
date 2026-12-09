import csv
import json
from pathlib import Path
import tempfile
import unittest

import numpy as np

from radar.block_range import apply_block,fit_block_background,live_view,observe_block
from radar.novel_peaks import analyze,local_peaks
from radar.range_limit import OPERATING_RANGE_M
from radar.residual_peaks import describe


def simulated_block(path,seed,target=None,rf_on=True):
    rng=np.random.default_rng(seed)
    path.mkdir()
    fs=4e6
    dt=1/fs
    seconds=np.arange(480000)*dt
    plateau=(seconds>=.012)&(seconds<.096)
    active=(seconds>=.032)&(seconds<.096)&(np.mod(seconds-.032,.001)<.0003175)
    info=dict(triggered=True,scope={"idn":"SIMULATED","resource":"SIMULATED"},analog_channels=[])
    for ch in range(2):
        v=rng.normal(0,.012,len(seconds))
        if rf_on:
            v+=plateau*rng.normal(0,.08,len(seconds))
            if target is not None:
                beat=2*target*767708*800000/299792458
                v+=.12*active*np.cos(2*np.pi*np.mod(seconds-.032,.001)*beat+.25*ch)
        raw=np.clip(np.rint(v/.008+128),2,254).astype("uint8")
        name=f"analog-ch{ch+1}.bin"
        raw.tofile(path/name)
        info["analog_channels"].append(dict(file=name,preamble=[0,0,len(raw),1,dt,-.018,0,.008,0,128]))
    (path/"capture.json").write_text(json.dumps(info))
    session=dict(status="complete",imu=dict(start_us=10,end_us=84010),scope=dict(
        status="complete",marker="last_step_fall",start_hz=5705000000,step_hz=767708,steps=254,step_rate_hz=800000,
        interval_us=1000,chirps=64))
    (path/"session.json").write_text(json.dumps(session))
    with (path/"scope_markers.csv").open("w",newline="") as f:
        w=csv.writer(f)
        w.writerow(["index","timestamp_us"])
        w.writerows((i+1,20000+1000*i) for i in range(64))


class BlockRangeTests(unittest.TestCase):
    def test_subtraction_exposes_negative_peak_without_raw_maximum(self):
        axis=np.arange(7,dtype=float)
        floor=10.+3*axis
        target=floor+np.array([-2.,-2.,-.5,-2.,-2.,-1.5,-1.])
        empties=np.stack([floor+.25,floor-.25])
        self.assertEqual(local_peaks(target),[])
        delta,peaks=describe(axis,target,empties,.9)
        np.testing.assert_array_equal(delta,target-floor)
        self.assertTrue((delta<0).all())
        self.assertEqual([p["apparent_m"] for p in peaks],[2.])
        p=peaks[0]
        self.assertAlmostEqual(p["prominence_v2"],1.5)
        self.assertEqual(p["each_empty_peak_match"],[True,True])
        self.assertEqual(p["empty_control_v2"],[.5,-.5])
        self.assertEqual(p["max_control_prominence_v2"],0.)

    def test_phase_independent_records(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            observations=[]
            for i in range(4):
                p=root/str(i)
                simulated_block(p,i,target=3.5 if i==3 else None)
                o=observe_block(p)
                self.assertEqual(o["associated_chirps"],0)
                self.assertEqual(o["associated_poses"],0)
                observations.append(o)
            bg=fit_block_background(observations[:3],{"id":"synthetic"})
            r=apply_block(bg,observations[3])
            axis=r["range_m"]
            use=np.flatnonzero((axis>=1.5)&(axis<10))
            strongest=use[np.argmax(r["excess_db"][0,use])]
            self.assertLess(abs(axis[strongest]-3.5),.55)
            self.assertGreater(r["range_power"][0,strongest],r["threshold"][0,strongest])
            np.testing.assert_allclose(r["range_power"],np.maximum(r["raw_range_power"]-r["range_floor"],0))
            result=analyze(observations[3],bg,bg["empty_peak_views"])
            self.assertTrue(any(p["kind"]=="raw" and abs(p["apparent_m"]-3.5)<.6
                                for p in result["channels"][0]["peaks"]))
            self.assertEqual(local_peaks([0.,1.,1.,0.,2.,0.]),[(1,1.),(4,2.)])
            self.assertFalse(r["supported"])
            snapshot=live_view({"id":"synthetic"},root/"3",root/"absent")
            self.assertTrue(snapshot["block_only"])
            self.assertEqual(snapshot["board_chirps"],64)
            self.assertEqual(snapshot["chirps"],0)
            self.assertTrue(np.isnan(snapshot["power"]).all())
            self.assertTrue(np.isfinite(snapshot["range_power"]).all())
            self.assertEqual(snapshot["range_m"][-1],OPERATING_RANGE_M)
            self.assertLess(snapshot["range_m"].size,len(observations[3]["range_m"]))
            with (root/"3"/"analog-ch1.bin").open("r+b") as f:
                f.seek(round(.050*4e6))
                f.write(bytes([255]))
            damaged=observe_block(root/"3")
            self.assertEqual(damaged["valid_rx"],[False,True])
            view=apply_block(bg,damaged)
            self.assertTrue(np.isnan(view["range_power"][0]).all())
            self.assertTrue(np.isfinite(view["raw_range_power"][0]).all())
            self.assertTrue(np.isfinite(view["range_power"][1]).all())
            simulated_block(root/"off",11,rf_on=False)
            with self.assertRaises(ValueError):
                observe_block(root/"off")
            with self.assertRaises(ValueError):
                apply_block(bg,dict(observations[3],instrument_key="different probes"))


if __name__=="__main__":
    unittest.main()
