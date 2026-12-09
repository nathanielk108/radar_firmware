from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
from radar import mount_survey as mounts, store, pose


class SurveyTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        override=patch.object(store,"ROOT",Path(tmp.name));override.start();self.addCleanup(override.stop)
        self.layout=store.save_layout(store.defaults())
        self.cal=store.profile_dir(self.layout)
        self.orig={"sensors":{"1":{"lever_m":[0,0,0],"lever_sigma_m":.3},
                              "2":{"lever_m":[0,0,0],"lever_sigma_m":.3}}}
        store.write(self.cal/"imu.json",self.orig)

    def test_archive_snapshot_and_frozen_fit(self):
        model={"tx_m":[.05,0.,.04],"rx_m":self.layout["rx_m"],"phase_valid":False}
        store.write(self.cal/"receiver.json",model)
        before=store.new_session(self.layout,"before",{})
        s1=mounts.save_survey(self.layout,imu_board_center_m=[.03,-.22,.04],
             rx_spacing_m=.037,horn_opening_m=[0.,.20,.09],uncertainty_m={"rx_spacing_m":.002},
             notes="Unchanged rig. Tape at the horn mouth.")
        after=store.new_session(self.layout,"after",{})
        s2=mounts.save_survey(self.layout,rx_spacing_m=.039,source="Repeat on same tape",
                             uncertainty_m={"rx_spacing_m":.001})
        self.assertEqual(s2["previous_revision"],s1["revision"])
        s,layout,frozen=mounts.bundle(after/"burst-0001")
        self.assertEqual(s["revision"],s1["revision"])
        self.assertFalse(mounts.bundle(before/"burst-0001")[0])
        self.assertEqual(store.read(self.cal/"imu.json"),self.orig)
        self.assertEqual(store.read(after/"calibration"/"receiver.json"),model)
        self.assertEqual(store.read(after/"layout.json"),self.layout)
        self.assertEqual(len(list((self.cal/"mount-surveys").glob("*.json"))),2)
        self.assertIn("mount-survey.json",store.read(after/"manifest.json")["calibration_files"])
        applied=mounts.profile_geometry(self.orig,s)
        self.assertEqual(applied["sensors"]["1"]["lever_m"],[.03,-.22,.04])
        self.assertFalse(applied["sensors"]["1"]["lever_uncertainty_measured"])
        motion=dict(mode="stationary",anchor_confirmed=True,stop_confirmed=True,start_xy_m=[0,0],height_m=1)
        m=mounts.motion_geometry(motion,layout,s,frozen)
        self.assertEqual(m["rx_body_m"],model["rx_m"])
        rawpose=pose.estimate_train([], [10], {}, None, m)[0]
        point=mounts.add_landmarks([rawpose],layout,s,frozen)[0]
        np.testing.assert_allclose(point["surveyed_rx_centres_field_m"][0],[.0185,0,1.])
        np.testing.assert_allclose(point["horn_opening_field_m"],[0.,.2,1.09])
        np.testing.assert_allclose(point["fitted_effective_tx_field_m"],[.05,0,1.04])
        np.testing.assert_allclose(point["rx_m"][0],[.0127,0,1.])

    def test_partial_geometry_and_missing_uncertainty(self):
        s=mounts.save_survey(self.layout,imu_board_center_m=[None,-.2,None],horn_opening_m=[None,None,.12])
        p=mounts.profile_geometry(self.orig,s)
        self.assertEqual(p["sensors"]["1"]["lever_m"],[0.,-.2,0.])
        self.assertEqual(p["sensors"]["1"]["lever_sigma_m"],.3)
        self.assertEqual(mounts.fit_mount(self.layout,s)["tx_m"],[0.,0.,.12])
        self.assertFalse(mounts.fit_mount(self.layout,s)["electrical_offset_uncertainty_measured"])
        m=dict(mode="stationary",anchor_confirmed=True,stop_confirmed=True)
        p=mounts.add_landmarks(pose.estimate_train([],[1],{},None,m),self.layout,s)[0]
        self.assertEqual(p["imu_board_center_field_m"],[None,-.2,None])
        with self.assertRaises(ValueError):mounts.save_survey(self.layout,rx_spacing_m=-.1)
        with self.assertRaises(ValueError):mounts.save_survey(self.layout,rx_spacing_m=.03,hardware_unchanged=False)
        with self.assertRaises(ValueError):mounts.save_survey(self.layout,uncertainty_m={"imu_board_center_m":-.01})

    def test_new_rf_fit_retains_acquisition_identity_and_fitted_prior(self):
        from radar import imaging,sim_imaging
        layout=sim_imaging.demo_layout()
        original=store.digest(layout)
        survey=mounts.save_survey(layout,horn_opening_m=[0.,.161,.02],rx_spacing_m=.0254,
                                  uncertainty_m={"tx_phase_from_opening_m":.002})
        prior=mounts.fit_mount(layout,survey)
        def fit(*args):
            return imaging.fit_calibration(*args,geometry_prior=prior)
        with patch.object(sim_imaging,"fit_calibration",side_effect=fit):
            _,_,_,cal=sim_imaging.demo_profiles(layout)
        self.assertEqual(cal["mechanical_prior"]["survey_revision"],survey["revision"])
        self.assertEqual(cal["range_valid"],[True,True])
        self.assertEqual(store.digest(layout),original)
