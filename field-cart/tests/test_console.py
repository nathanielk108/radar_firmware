import unittest
import numpy as np

from field_cart import feet
from radar.optical import match_anchor
from radar.units import length


class ConsoleTests(unittest.TestCase):
    def test_whole_inches_and_signed_reentry(self):
        self.assertEqual(length(3.048*np.cos(np.deg2rad(20))),"9 ft 5 in")
        self.assertEqual(length(3.048*np.sin(np.deg2rad(20))),"3 ft 5 in")
        for inches in (-134,-12,-3,0,7,12,125):
            self.assertAlmostEqual(feet(length(inches*.0254)),inches*.0254)

    def test_camera_rejects_steady_rate(self):
        tv=np.arange(0,2,.03)
        rows=np.column_stack([tv,0*tv,0*tv,.5*tv,0*tv+.003])
        t=np.linspace(0,.4,10)
        with self.assertRaisesRegex(ValueError,"unobservable"):
            match_anchor(rows,t,t*.5)

    def test_camera_relocalizes_independent_motion_signature(self):
        tv=np.arange(0,1.5,.01)
        heading=lambda t:.4*np.sin(t*13)+.3*t
        rows=np.column_stack([tv,1+tv,.2*tv,heading(tv),0*tv+.003])
        start=.46;t=np.arange(0,.42,.04)
        a=match_anchor(rows,t,heading(start+t)-heading(start))
        self.assertTrue(a["anchor_confirmed"])
        self.assertAlmostEqual(a["start_xy_m"][0],1+start,places=2)
        self.assertAlmostEqual(-np.deg2rad(a["heading_deg"]),heading(start),places=2)
