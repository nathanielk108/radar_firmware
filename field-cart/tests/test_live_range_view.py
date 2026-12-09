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
