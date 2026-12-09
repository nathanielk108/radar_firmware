import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

from radar import engine, store
from radar.analysis import _peaks, angular_checks, compare_passes, score_map
from radar.imaging import Analyzer, Background, FieldMapper, make_background, synthetic_trace
from radar.range_limit import OPERATING_RANGE_M
from radar.sim_imaging import demo_pose, demo_profiles


class ImagingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.a,cls.layout,cls.bg,cls.cal=demo_profiles()
        cls.targets=[(-1.15,3.46,0.,.08),(2.,5.2,0.,.07)]
        cls.marks=[p[:2] for p in cls.targets]

    def mapper(self,**kw):
        return FieldMapper(self.a,self.layout,self.bg,self.cal,**kw)

    def test_waveform_and_signed_range(self):
        a=self.a
        p=demo_pose(0,self.layout)
        v=synthetic_trace(a,p,[self.targets[0]],np.random.default_rng(19))
        z=a.spectrum(v)
        np.testing.assert_allclose(a.spectrum(-v),-z)
        q=np.asarray(self.targets[0][:3])
        pred=(np.linalg.norm(q-p["tx_m"])+np.linalg.norm(q-p["rx_m"][0]))/2
        self.assertLess(abs(a.half_range_m[np.argmax(abs(z[0]))]-pred),.06)
        self.assertAlmostEqual(a.resolution_m,.769,places=2)
        with self.assertRaises(ValueError):
            Analyzer(a.wave,-.000250,a.dt_s,1600)

    def test_fit_and_heldout(self):
        self.assertEqual(self.cal["range_valid"],[True,True])
        self.assertTrue(self.cal["phase_valid"])
        self.assertTrue(self.cal["restart_valid"])
        self.assertEqual(len(self.cal["marks"]),6)
        self.assertEqual(len(self.cal["checks"]),2)
        self.assertGreater(self.cal["plausible_geometries"],1)
        for check in self.cal["checks"]:
            self.assertLess(max(check["half_range_error_m"]),.01)
            self.assertLess(check["phase_error_rad"],check["mirror_phase_error_rad"])
            self.assertTrue(all(r["retention_db"]>=-3 for r in check["observations"]))

    def test_background_round_trip_and_settings_gates(self):
        with tempfile.TemporaryDirectory() as root:
            path=Path(root)/"bg.npz"
            self.bg.save(path)
            copied=Background.load(path,self.bg.fingerprint)
            self.assertEqual(copied.profile_id,self.bg.profile_id)
            np.testing.assert_equal(copied.component,self.bg.component)
            with self.assertRaises(ValueError):
                Background.load(path,"a changed mount")
            with self.assertRaises(ValueError):
                FieldMapper(self.a,dict(self.layout,tx_m=[.1,0.,0.]),copied,self.cal)
            with self.assertRaises(ValueError):
                make_background(self.a,[],self.bg.fingerprint)

    def test_progressive_turn_and_replacement(self):
        f=self.mapper()
        rng=np.random.default_rng(55)
        updates=[]
        for j,angle in enumerate(np.deg2rad(np.linspace(-20,20,64))):
            p=demo_pose(angle,self.layout,radius=.68)
            f.add(synthetic_trace(self.a,p,self.targets,rng),p,"CW",j//8,j*.05)
            if j%8==7:
                updates.append(f.snapshot())
        first,last=updates[0],updates[-1]
        self.assertEqual(len(updates),8)
        self.assertEqual(int(last["coverage"].max()),1)
        self.assertEqual(first["chirps"],8)
        self.assertTrue(np.isfinite(first["forward"]).any())
        self.assertGreater(np.isfinite(last["power"]).sum(),np.isfinite(first["power"]).sum())
        self.assertTrue(np.isnan(last["power"]).any())
        np.testing.assert_allclose(last["latest"],last["power"],equal_nan=True)
        # Weak tone and stronger tone use independent geometry. The survey
        # labels reach the scoring function only after the image is complete.
        score=score_map(last,self.marks)
        for target in score["targets"]:
            self.assertTrue(target["detected"])
            self.assertLess(target["localization_error_m"],.45)
        # Zero measurements in the next pass do not alter the previous image.
        f.add(synthetic_trace(self.a,p,[],rng),dict(p,valid=False),"CCW",9,3.3)
        after=f.snapshot()
        np.testing.assert_allclose(after["power"],last["power"],equal_nan=True)
        self.assertTrue(np.isnan(after["forward"]).all())
        self.assertEqual(after["mode"],"Range only")
        s=dict(last,updates=updates,start_s=0.)
        report=compare_passes([s],self.marks,[(-2.0,-1.6,4.7,5)])
        self.assertIsNone(report["goals_met"])
        self.assertEqual(report["disjoint_eight_pass_groups"],0)
        self.assertEqual(len(report["groups"]),2)
        self.assertTrue(all(t is not None for t in report["per_pass"][0]["first_detection_s"]))
        angular=angular_checks({"AB":[s]},{"AB":[s]},self.marks,[],[3,3.1],1.1)
        self.assertTrue(angular["within_one_cell"])
        self.assertTrue(angular["combined"]["AB"][0]["two_distinct_signed_peaks"])

    def test_stationary_primary_and_unqualified_map(self):
        p=demo_pose(0,self.layout)
        rng=np.random.default_rng(6)
        v=synthetic_trace(self.a,p,self.targets,rng)
        for mapper in (self.mapper(channels=(0,)),FieldMapper(self.a,self.layout)):
            for j in range(12):
                mapper.add(v,p,"fixed","train",j*.02)
            s=mapper.snapshot()
            self.assertTrue(np.isnan(s["power"]).all())
            # A calibrated zero-range bin can fall outside the positive
            # sampled IF branch following the instrument delay correction.
            np.testing.assert_equal(np.isfinite(s["range_power"]),mapper.sampled)
            self.assertEqual(s["mode"],"Range only")

    def test_exact_cutoff_both_paths_and_other_look_coverage(self):
        mapper=self.mapper()
        row,col=86,75
        x,y=mapper.x_m[col],mapper.y_m[row]
        # Choose exact collinear geometry so both receivers and the RX midpoint
        # independently place this pixel at exactly 20 ft.
        center=np.array([x,y-OPERATING_RANGE_M,0.])
        offset=np.asarray(self.cal["tx_m"])-self.layout["tx_m"]
        def look(advance=0.,rx2_back=0.):
            mid=center+[0,advance,0]
            return dict(demo_pose(0,self.layout),midpoint_m=mid,tx_m=mid-offset,
                        rx_m=np.array([mid,mid-[0,rx2_back,0]]))
        rng=np.random.default_rng(28)
        def update(p,stamp):
            target=[(x,y+.4,0,.1)]
            mapper.add(synthetic_trace(self.a,p,target,rng),p,str(stamp),"block",stamp)
            return mapper.snapshot()
        first=update(look(),1)
        self.assertEqual(first["range_m"][-1],OPERATING_RANGE_M)
        self.assertTrue(np.isfinite(first["power"][row,col]))
        self.assertEqual(first["coverage"][row+1,col],0)
        self.assertFalse(np.isfinite(first["raw"][row+1,col]))
        second=update(look(.08,.40),2)
        self.assertEqual(second["coverage"][row,col],1)
        self.assertEqual(second["latest_weight"][row,col],0.)
        self.assertEqual(second["age_s"][row,col],1.)
        closer=update(look(.72),3)
        self.assertTrue(np.isfinite(closer["power"][row+5,col]))
        away=update(look(),4)
        self.assertEqual(away["coverage"][row+5,col],1)
        self.assertEqual(away["age_s"][row+5,col],1.)
        self.assertEqual(away["power"][row+5,col],closer["power"][row+5,col])

    def test_qualified_delay_offsets_and_exact_endpoint(self):
        offset=np.array([.4,-.15])
        mapper=FieldMapper(self.a,self.layout,self.bg,dict(self.cal,path_offset_m=(2*offset).tolist()))
        p=demo_pose(0,self.layout)
        v=synthetic_trace(self.a,p,[(0.,7.,0.,.2)],np.random.default_rng(3),False)
        mapper.add(v,p,"fixture",1,0.)
        snap=mapper.snapshot()
        self.assertEqual(snap["operating_range_m"],20*.3048)
        self.assertTrue(np.all(snap["range_m"]<=OPERATING_RANGE_M))
        signal=self.a.dwell_samples(v)*self.a.window
        n=np.arange(len(self.a.window))
        for ch in (0,1):
            # Independent direct sum at the physical cutoff with the RX's
            # frozen instrument delay. No interpolation from a farther bin.
            cycles=(OPERATING_RANGE_M+offset[ch])*2*self.a.wave.step_hz/299792458.
            amp=2*abs(sum(signal[ch]*np.exp(-2j*np.pi*n*cycles)))/self.a.window.sum()
            self.assertAlmostEqual(snap["raw_range_power"][ch,-1],amp**2,places=13)

    def test_single_rx_aperture_uses_only_locally_supported_looks(self):
        mapper=self.mapper(channels=(0,))
        row,col=86,75
        x,y=mapper.x_m[col],mapper.y_m[row]
        yy=y-np.sqrt(OPERATING_RANGE_M**2-.005**2)
        rng=np.random.default_rng(8)
        for i in range(22):
            p=demo_pose(0.,self.layout,anchor=(x+.008*i,yy))
            mapper.add(synthetic_trace(self.a,p,[(x,y,0.,.12)],rng),p,"pass","train",i*.05)
        snap=mapper.snapshot()
        self.assertEqual(mapper.group["looks"][row,col],1)
        self.assertEqual(snap["coverage"][row,col],0)
        self.assertFalse(np.isfinite(snap["power"][row,col]))
        self.assertEqual(snap["coverage"][row-1,col],1)

    def test_unobserved_neighbors_do_not_form_a_cutoff_peak(self):
        x=np.arange(7)*.1
        power=np.tile(np.arange(7,dtype=float),(7,1))
        power[:,5:]=np.nan
        snap=dict(x_m=x,y_m=x,latest=power,threshold=np.ones_like(power))
        self.assertFalse(_peaks(snap,power,snap["threshold"]))
        power[3,3]=12.
        result=score_map(snap,[(.49,.3)])
        self.assertEqual(result["peak_count"],1)
        self.assertFalse(result["targets"][0]["detected"])

    def test_legacy_replay_faults_obey_new_range_without_rewriting_source(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(store,"ROOT",Path(tmp)):
            path=engine.fixture()
            manifest=store.read(path/"manifest.json")
            self.assertEqual(manifest.pop("operating_range_m"),20*.3048)
            store.write(path/"manifest.json",manifest)
            before=(path/"manifest.json").read_bytes()
            raw=path/manifest["bursts"][0]["folder"]/"segments"/"001-ch1.bin"
            raw_before=raw.read_bytes()
            snap,events=engine.replay(path,faults={1:"marker",3:"segment",4:"imu",5:"disconnect"})
            self.assertEqual(snap["chirps"],32)
            self.assertEqual(sum(e["status"]=="rejected" for e in events),4)
            self.assertEqual(snap["range_m"][-1],20*.3048)
            xx,yy=np.meshgrid(snap["x_m"],snap["y_m"])
            reachable=np.zeros(xx.shape,bool)
            for pose in snap["track"]:
                reachable |= (xx-pose[1])**2+(yy-pose[2])**2+pose[3]**2<=OPERATING_RANGE_M**2
            self.assertFalse(snap["coverage"][~reachable].any())
            self.assertFalse(np.isfinite(snap["power"][~reachable]).any())
            self.assertEqual((path/"manifest.json").read_bytes(),before)
            self.assertEqual(raw.read_bytes(),raw_before)


if __name__=="__main__":
    unittest.main()
