import math
import unittest
from radar.live_range import experimental_point
from radar.live_range_view import prediction_text
from radar.target_coordinates import frame_coordinates


def received(**changes):
    frame=dict(new_measurement=True,capture_sequence=16,continuity_epoch=1,rx_valid=[True,True],
        primary_profile_id="range",estimate_ft=15.2,bearing_supported=False,
        experimental_bearing_ready=True,experimental_bearing_updated=True,experimental_bearing_source_sequence=16,
        experimental_bearing_profile_id="frozen",experimental_bearing_range_profile_id="range",
        experimental_bearing_range_ft=15.,experimental_bearing_deg=2.2,
        experimental_bearing_centroid_deg=-19.653824,experimental_bearing_centroid_eligible=True,
        experimental_bearing_centroid_endpoint="left",
        experimental_bearing_median_deg=-14.3,experimental_bearing_group_span_deg=[-19.65,-7.5],
        experimental_bearing_in_family=3,experimental_bearing_reason="Four groups disagree")
    return dict(frame,**changes)


class ExperimentalDisplayTests(unittest.TestCase):
    def test_guarded_then_centroid_and_signed_coordinates(self):
        frame=received()
        point=experimental_point(frame)
        self.assertEqual(point["bearing_deg"],2.2)
        self.assertAlmostEqual(point["right_ft"],15*math.sin(math.radians(2.2)))
        frame["experimental_bearing_deg"]=None
        point=experimental_point(frame)
        self.assertEqual(point["status"],"tentative")
        self.assertEqual(point["bearing_deg"],frame["experimental_bearing_centroid_deg"])
        self.assertFalse(frame_coordinates(frame,15.)["bearing_supported"])
        title,detail,context=prediction_text(point)
        self.assertIn("Tentative",title)
        self.assertIn("left",detail)
        self.assertIn("sector edge",detail)
        self.assertIn("14.3° left",context)

    def test_refusal_on_stale_ambiguous_mismatched_or_outside_arc(self):
        for changes in [
            {"target_stale":True},{"duplicate":True},{"rx_valid":[True,False]},
            {"experimental_bearing_ready":False},{"experimental_bearing_source_sequence":15},
            {"experimental_bearing_updated":False},{"experimental_bearing_range_profile_id":"wrong"},
            {"experimental_bearing_range_ft":13.99},{"estimate_ft":16.01},{"estimate_ft":None},
            {"experimental_bearing_deg":None,"experimental_bearing_centroid_eligible":False}]:
            with self.subTest(changes=changes):
                self.assertIsNone(experimental_point(received(**changes)))
