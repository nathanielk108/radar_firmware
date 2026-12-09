import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from radar import store, study
from radar.pose_workflow import _feet_vector


class StudyTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=patch.object(store,"ROOT",Path(self.tmp.name))
        self.root.start()
        self.addCleanup(self.root.stop)
        self.layout=store.defaults()

    def test_plan_and_private_survey(self):
        rows=study.plan(64)
        self.assertEqual(len(rows),24)
        self.assertEqual([r["scene"] for r in rows].count("validation"),10)
        for r in rows:
            self.assertNotIn("survey",r)
            self.assertNotIn("targets",r)
        s=study.freeze_survey(self.layout,"11.5,21.3","16 16",0,"-2 2 10 14",64,False)
        self.assertEqual(s["predicted_within_one_cell"],None)
        self.assertAlmostEqual(s["predicted_primary_half_ranges_m"][0],16*.3048,delta=.01)
        self.assertAlmostEqual(_feet_vector("2,3",2)[1],.9144)
        self.assertAlmostEqual(_feet_vector("−3 in, 9 ft 5 in",2)[0],-.0762)
        self.assertAlmostEqual(study._parse_distances("9 ft 5 in, 10 ft 3 in",2)[1],10.25*.3048)
        report=study.score_study(self.layout,dict(survey=s,attempts=[]))
        self.assertIsNone(report["validation"]["goals_met"])
        self.assertIsNone(report["angular"]["within_one_cell"])
        self.assertEqual(report["drift"]["summary"]["common_valid_checkpoints"],0)

    def test_predeclared_controls_and_delay_cell(self):
        store.write(store.profile_dir(self.layout)/"receiver.json",
                    dict(range_valid=[True,False],measured_width_m=[.75,.8]))
        s=study.freeze_survey(self.layout,"11.5 21.3","16 16",0,"-1 1 10 14",64,True)
        self.assertTrue(s["predicted_within_one_cell"])
        with self.assertRaisesRegex(ValueError,"overlaps"):
            study.freeze_survey(self.layout,"11.5 21.3","16 16",0,"-40 40 0 40",64,False)
        with self.assertRaisesRegex(ValueError,"nonempty"):
            study.freeze_survey(self.layout,"11.5 21.3","16 16",0,"",64,False)

    def test_synthetic_and_partial_capture_excluded(self):
        s=study.freeze_survey(self.layout,"11.5,21.3","16 16",0,"-2 2 10 14",64,False)
        p=store.new_session(self.layout,"synthetic",{},True)
        attempt=dict(key="validation-1-CW",path=str(p),complete=True)
        report=study.score_study(self.layout,dict(survey=s,attempts=[attempt]))
        self.assertFalse(report["validation"]["passes"])
        self.assertIn("physically acquired",report["unscorable"][0]["reason"])

    def test_latency_uses_qualified_new_measurements(self):
        events={
            "b1":dict(kind="raw IF",display_host_s=10.1,first_to_display_s=.1),
            "b2":dict(kind="radar",display_host_s=10.2,first_to_display_s=.2,age_upper_s=.09),
            "b3":dict(kind="radar",display_host_s=10.4,first_to_display_s=.4,age_upper_s=.1),
            "b4":dict(kind="range",display_host_s=10.7,first_to_display_s=.7,age_upper_s=.1)}
        v=study._live_summary(events,["b2","b3"])
        self.assertEqual(v["paired_field_updates"],2)
        self.assertEqual(v["field_updates_before_last_chirp_lower_bound"],2)
        self.assertAlmostEqual(v["field_update_hz"],5)
