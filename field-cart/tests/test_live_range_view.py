import unittest
import numpy as np

from radar.live_range_view import FEET, RangeHistory, heat_colors, normalize, render_history


def frame(t,estimate=9.75,valid=(True,True)):
    axis=np.linspace(-2,24,261)
    floor=np.stack([np.full_like(axis,1e-8),np.full_like(axis,1e-10)])
    excess=floor*(4*np.exp(-((axis-10)/1.5)**2)-.2)
    return dict(range_ft=axis,signed_excess=excess,empty_power=floor,rx_valid=valid,
                elapsed_s=t,estimate_ft=estimate,range_cell_ft=3.,windows_used=4,
                newest_window=8,reason=None)


class RangeViewTests(unittest.TestCase):
    def test_disagreeing_groups_have_a_numerical_readout_and_no_map_point(self):
        f=dict(frame(3.,estimate=12.),new_measurement=True,capture_sequence=16,primary_profile_id='range',
               experimental_bearing_range_profile_id='range',experimental_bearing_ready=True,
               experimental_bearing_updated=True,experimental_bearing_source_sequence=16,
               experimental_bearing_range_ft=12.,experimental_bearing_domain_ft=[6.,20.],
               experimental_bearing_sector_deg=[-18.,18.],experimental_bearing_group_projections=[
                   {'angle':-9.},{'angle':None},{'angle':8.},{'angle':11.}])
        display=normalize(f)
        self.assertIn('Low-confidence',display['predicted'][0])
        self.assertIn('8° right',display['predicted'][1])
        self.assertIsNone(display['prediction_point'])
        self.assertFalse(display['coordinates']['bearing_supported'])
        self.assertIsNone(normalize(dict(f,target_stale=True))['predicted'])
        f['experimental_bearing_group_projections'][2]['angle']=None
        self.assertIsNone(normalize(f)['predicted'])

    def test_measured_bearing_range_for_new_and_older_recordings(self):
        f=frame(12.,estimate=18.)
        point=dict(status="experimental",range_ft=18.,bearing_deg=10.,forward_ft=17.7,
                   right_ft=3.1,group_span_deg=[8.,12.],range_domain_ft=[16.5,20.])
        f["experimental_wall_point"]=point
        self.assertIn("10° right",normalize(f)["predicted"][1])
        self.assertIn("17 ft 8 in forward",normalize(f)["predicted"][1])
        self.assertIsNone(normalize(dict(f,pose_stale=True))["predicted"])
        for bad in ([16.,17.], [None,20.], [0.,21.], []):
            point["range_domain_ft"]=bad
            self.assertIsNone(normalize(f)["predicted"])
        del point["range_domain_ft"]
        self.assertIsNone(normalize(f)["predicted"])

    def test_gate_common_support_and_signed_spectra(self):
        r=normalize(frame(2.))
        self.assertEqual(r["estimate"],9.75)
        self.assertEqual(r["energy"].shape,(2,len(FEET)))
        self.assertLess(r["energy"][1,0],0.)
        x=frame(2.,valid=(True,False))
        self.assertTrue(np.isnan(normalize(x)["common"]).all())
        self.assertIsNone(normalize(x)["estimate"])
        self.assertTrue(np.isfinite(normalize(x)["energy"][0]).all())
        self.assertIsNone(normalize(frame(2.,estimate=20.01))["estimate"])
        self.assertEqual(normalize(frame(2.,estimate=20.))["estimate"],20.)
        x=frame(2.)
        x["signed_excess"][:,115:125]=np.nan
        self.assertIsNone(normalize(x)["estimate"])
        self.assertTrue(np.isnan(normalize(x)["common"][100]))

    def test_history_and_fixed_scale(self):
        h=RangeHistory(seconds=5)
        h.push(frame(0.));scale=list(h.scale)
        h.push(frame(3.))
        later=frame(7.);later["signed_excess"]*=10;h.push(later)
        self.assertEqual([r["time"] for r in h.frames],[3.,7.])
        self.assertEqual(h.scale,scale)
        h.push(frame(3.));self.assertEqual(len(h.frames),2)
        h.push(frame(7.,estimate=None));self.assertEqual(len(h.frames),2)
        np.testing.assert_array_equal(heat_colors([0.]),heat_colors([0.,6.,12.])[:1])
        for size in ((1120,540),(720,515),(680,340),(900,450)):
            self.assertEqual(render_history(h,size).size,size)
        h.reset();self.assertEqual(h.mode,"Ready")
        self.assertEqual(len(h.frames),0)
