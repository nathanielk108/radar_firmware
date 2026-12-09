import tempfile
from pathlib import Path
import unittest

import numpy as np

from radar.display import render
from radar.live_view import attach_evidence,field_position,heading_presentation,window_spectrum
from radar.range_limit import OPERATING_RANGE_M, contains, displayed_comparison
from radar.novel_peaks import local_peaks


class LiveDisplayTests(unittest.TestCase):
    def test_native_heading_transforms_only_the_display(self):
        r=np.arange(0,6,.1);b=np.arange(-60,61.)
        x,y=np.arange(-6,6.01,.05),np.arange(-1,6,.05)
        xx,yy=np.meshgrid(x,y)
        fixed=np.exp(-((xx-1.5)**2+(yy-3.)**2)/.05)
        snap=dict(power=fixed,x_m=x,y_m=y,bearing_deg=b,range_m=r,forward=np.full((len(r),len(b)),np.nan),chirps=16)
        motion=dict(mode="fixed",anchor_confirmed=True,pivot_xy_m=[0,0],start_xy_m=[0,0],heading_deg=0)
        event=dict(valid=True,field_anchored=True,field_heading_right_deg=0.,turn_right_deg=0.,yaw_sigma_deg=.5)
        v0=heading_presentation(snap,event,motion)
        v1=heading_presentation(snap,dict(event,field_heading_right_deg=20.),motion)
        a0=np.unravel_index(np.nanargmax(v0["forward"]),v0["forward"].shape)
        a1=np.unravel_index(np.nanargmax(v1["forward"]),v1["forward"].shape)
        self.assertAlmostEqual(b[a0[1]]-b[a1[1]],20.,delta=1.2)
        self.assertIs(v1["power"],snap["power"])
        self.assertEqual(v1["chirps"],16)
        self.assertTrue(np.isnan(snap["forward"]).all())
        for state,model in [(dict(event,field_anchored=False),motion),(event,dict(motion,mode="rolling")),
                            (dict(event,yaw_sigma_deg=10.),motion)]:
            self.assertIsNone(field_position(state,model))
            self.assertFalse(np.isfinite(heading_presentation(snap,state,model)["forward"]).any())

    def test_signed_windows_update_evidence_independent_of_heading(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp);dt=1/4e6;n=40000;time=dt*np.arange(n)
            records=[]
            for rx,frequency in enumerate((18_000,40_000),1):
                name=f"analog-ch{rx}.bin"
                np.rint(128+35*np.sin(2*np.pi*frequency*time)).astype(np.uint8).tofile(p/name)
                records.append(dict(file=name,preamble=[0,0,n,1,dt,-.002,0,.001,0,128]))
            m=dict(triggered=True,status="raw only",analog_channels=records,last_sample_host_bounds_s=[10.1,10.2])
            evidence=window_spectrum(p,m)
            measured=evidence["if_khz"][np.argmax(evidence["if_power"],axis=1)]
            np.testing.assert_allclose(measured,[18.,40.],atol=.65)
            snap=attach_evidence(None,evidence)
            self.assertFalse(np.isfinite(snap["power"]).any())
            self.assertEqual(snap["chirps"],0)
            state=dict(valid=True,field_anchored=False,turn_right_deg=0.,yaw_sigma_deg=.2)
            a=np.asarray(render(snap,heading=state))
            b=np.asarray(render(snap,heading=dict(state,turn_right_deg=30.)))
            self.assertGreater(np.count_nonzero(a!=b),100)
            self.assertFalse(evidence["if_registered"])
            board=dict(start_hz=5705000000,steps=254,step_hz=767708,step_rate_hz=800000,marker="last_step_fall")
            limited=window_spectrum(p,dict(m,waveform=board))
            self.assertAlmostEqual(limited["if_cutoff_khz"],2*OPERATING_RANGE_M*767708*800000/299792458/1000)
            self.assertLessEqual(limited["if_khz"].max(),limited["if_cutoff_khz"])
            self.assertFalse(limited["if_registered"])
            self.assertLess(limited["if_khz"].max(),40.)

    def test_full_spectrum_peaks_before_inclusive_range_limit(self):
        axis=np.array([0.,4.,5.,OPERATING_RANGE_M,6.3,7.,8.])
        self.assertTrue(contains(OPERATING_RANGE_M))
        self.assertFalse(contains(np.nextafter(OPERATING_RANGE_M,np.inf)))
        def compare(level):
            peaks=[dict(apparent_m=axis[i]) for i,_ in local_peaks(level)]
            return dict(channels=[dict(valid=True,peaks=peaks),dict(valid=True,peaks=peaks)])
        shoulder=compare([0.,2.,1.,2.,3.,5.,0.])
        view=displayed_comparison(shoulder)
        self.assertEqual([p["display_range_m"] for p in view["channels"][0]["peaks"]],[4.])
        self.assertEqual(len(shoulder["channels"][0]["peaks"]),2)
        edge=displayed_comparison(compare([0.,0.,1.,3.,2.,0.,0.]),(0.,-.2))
        self.assertEqual(edge["channels"][0]["peaks"][0]["display_range_m"],OPERATING_RANGE_M)
        self.assertEqual(edge["channels"][1]["peaks"],[])


if __name__=="__main__":
    unittest.main()
