import math
import unittest
from unittest.mock import Mock, patch
import numpy as np

from radar.target_coordinates import from_polar,from_field_xy,registered_targets,coordinate_text
from radar.live_range_view import LiveRangeView, RangeHistory, normalize


class TargetCoordinateTests(unittest.TestCase):
    def test_fifteen_feet_each_side_and_center(self):
        for angle,side in [(-20,"left"),(20,"right")]:
            p=from_polar(15,angle)
            self.assertAlmostEqual(p["target_forward_ft"],14.0953893)
            self.assertAlmostEqual(abs(p["target_right_ft"]),5.13030215)
            self.assertIn(f"14 ft 1 in forward  ·  5 ft 2 in {side}  ·  20° {side}",coordinate_text(p))
        self.assertIn("Centered  ·  0° straight ahead",coordinate_text(from_polar(15,0)))
        for invalid in [(0,0),(21,0),(15,None),(15,np.nan)]:
            self.assertFalse(from_polar(*invalid)["bearing_supported"])

    def test_rotating_view_of_fixed_target(self):
        midpoint=[2.,-1.]
        target=[2.,-1.+15*.3048]
        for yaw in (0,20,-20):
            rec=from_field_xy(target,midpoint,math.radians(yaw))
            self.assertAlmostEqual(rec["target_bearing_deg"],-yaw)
            self.assertAlmostEqual(rec["target_forward_ft"],15*math.cos(math.radians(yaw)))
        self.assertIn("behind",coordinate_text(from_field_xy((2.,-2.),midpoint,0.)))

    def test_qualified_map_pose_and_above_threshold_peak(self):
        axis=np.arange(-1,4.1,.1);p=np.ones((len(axis),len(axis)));p[30,10]=8.
        t=np.zeros((1,14));t[0,0]=17.;t[0,4]=math.radians(20)
        snap=dict(x_m=axis,y_m=axis,power=p,threshold=np.full_like(p,3.),
                  track=t,time_s=17.,mode="Near-field aperture",age_s=np.zeros_like(p))
        map_row,=registered_targets(snap)
        self.assertAlmostEqual(map_row["target_bearing_deg"],-20.)
        self.assertEqual(registered_targets(dict(snap,time_s=19.)),[])
        self.assertEqual(registered_targets(dict(snap,window_only=True)),[])
        self.assertEqual(registered_targets(dict(snap,pose_stale=True)),[])
        active=dict(valid=True,field_anchored=True,yaw_sigma_deg=1.,field_heading_right_deg=-20.)
        changed=dict(snap,heading_state=active,view_midpoint_m=[0,0])
        row,=registered_targets(changed)
        self.assertAlmostEqual(row["target_bearing_deg"],20.)
        self.assertEqual(registered_targets(dict(changed,heading_state=dict(active,valid=False))),[])
        self.assertEqual(registered_targets(dict(changed,ambiguous=p>3)),[])
        self.assertEqual(registered_targets(dict(changed,age_s=np.full_like(p,181))),[])

    def test_live_frames_do_not_reuse_unsupported_angles(self):
        data=dict(elapsed_s=0.,estimate_ft=15.,range_ft=[0,10,20],rx_valid=[True,True],
                  signed_excess=np.ones((2,3)),empty_power=np.ones((2,3)),
                  bearing_supported=True,target_bearing_deg=-20.,bearing_interval_deg=[-23.,-17.])
        self.assertTrue(normalize(data)["coordinates"]["bearing_supported"])
        for bad in (dict(target_bearing_deg=None),dict(bearing_supported=False),dict(bearing_stale=True),
                    dict(rx_valid=[True,False]),dict(estimate_ft=None)):
            self.assertFalse(normalize(dict(data,**bad))["coordinates"]["bearing_supported"])

    def test_live_pose_expires_and_recorded_pose_keeps_recorded_clock(self):
        # Exercise the widget's scheduling without a Tk window or hardware.
        panel=object.__new__(LiveRangeView)
        panel.history=RangeHistory()
        panel._expiry=None
        panel.after=Mock(return_value="timer")
        panel.after_cancel=Mock()
        panel._schedule=Mock()
        sample=dict(elapsed_s=1.,estimate_ft=15.,range_ft=[0,10,20],rx_valid=[True,True],
                    signed_excess=np.ones((2,3)),empty_power=np.ones((2,3)),
                    bearing_supported=True,target_bearing_deg=20.,window_host_s=50.)
        with patch("radar.live_range_view.time.perf_counter",return_value=54.):
            panel.push(sample)
            self.assertEqual(panel.history.mode,"Awaiting fresh radar")
            panel.push(dict(sample,replay=True))
            self.assertEqual(panel.history.mode,"Running")
            panel.after.assert_not_called()
            panel.push(dict(sample,window_host_s=53.))
            panel.after.assert_called_once_with(2000,panel._expire)
            panel.set_status("Stopped")
            panel.after_cancel.assert_called_once_with("timer")
