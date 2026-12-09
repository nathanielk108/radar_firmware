"""Frozen field replay checks use the original physical files when they are installed."""
from pathlib import Path
import unittest

import numpy as np

from radar.experimental_bearing import ExperimentalBearing, _decimate
from radar._bearing_field_profile import PROFILE
from radar.live_range import LiveRange


class ExperimentalBearingTest(unittest.TestCase):
    def test_filter_symmetry_and_dc_gain(self):
        x=np.ones((2,400000),dtype=np.float32)
        y=_decimate(x,20)
        self.assertEqual(y.shape,(2,20000))
        np.testing.assert_allclose(y[:,12:-12],1.,atol=1e-6)
        pulse=np.zeros((2,4000),dtype=np.float32);pulse[:,2000]=1
        impulse=_decimate(pulse,20)
        self.assertEqual(np.argmax(impulse[0]),100)
        np.testing.assert_allclose(impulse[0,90:101],impulse[0,100:111][::-1],atol=1e-8)

    def test_unknown_profile_returns_no_angles(self):
        engine=ExperimentalBearing({})
        r=engine.feed({'primary_profile_id':'different'})
        self.assertIsNone(r['experimental_bearing_deg'])
        self.assertIsNone(r['experimental_bearing_tentative_deg'])

    def test_gap_clears_preceding_windows_and_stale_estimate(self):
        engine=ExperimentalBearing(dict(id=PROFILE['range_profile_id'],settings=PROFILE['settings']))
        common=dict(primary_profile_id=PROFILE['range_profile_id'],continuity_epoch=1,
                    new_measurement=True,rx_valid=[True,True],windows_used=1)
        for i in (1,2,3):
            engine.feed(dict(common,capture_sequence=i,newest_window=f'capture/slope-windows/window-{i}'))
        self.assertEqual(len(engine.paths),3)
        frame=engine.feed(dict(common,capture_sequence=5,sequence_gap=True,newest_window='capture/slope-windows/window-5'))
        self.assertEqual(len(engine.paths),1)
        self.assertFalse(frame['experimental_bearing_ready'])
        frame=engine.feed(dict(common,capture_sequence=6,newest_window='capture/slope-windows/window-6',rx_valid=[True,False]))
        self.assertFalse(engine.paths)
        self.assertIsNone(frame['experimental_bearing_tentative_deg'])

    def test_real_three_placement_replay(self):
        root=Path.home()/'Documents/radar-field-data/cart-j14-right-left'
        sessions=[('20261209T204926.643378Z-live-wall-range-b91fe',2.2770032213,.6386891338),
                  ('20261209T205219.034012Z-live-wall-range-0d795',None,-19.6538240581),
                  ('20261209T205357.507698Z-live-wall-range-5394a',19.6538240581,19.6538240581)]
        if not all((root/s/'slope-windows/live-capture.json').is_file() for s,_,_ in sessions):
            self.skipTest('These three physical recordings are not installed on this computer')
        for source,expected,centroid in sessions:
            with self.subTest(session=source):
                session=root/source
                engine=LiveRange(session/'calibration/parked-range.json')
                # Replay the archived single-arc estimator on the same measured frames.
                # The live cone has its own calibrated array and phase estimators.
                historical=ExperimentalBearing(engine.profile)
                folders=sorted((session/'slope-windows').glob('window-*'))
                for i,folder in enumerate(folders,1):
                    frame=engine.feed(folder)
                    frame=dict(frame,**historical.feed(frame))
                    if i<16:self.assertIsNone(frame.get('experimental_bearing_deg'))
                self.assertEqual(frame['experimental_bearing_groups'],4)
                if expected is None:
                    self.assertIsNone(frame['experimental_bearing_deg'])
                    self.assertTrue(frame['experimental_bearing_centroid_eligible'])
                    self.assertEqual(frame['experimental_bearing_centroid_endpoint'],'left')
                    self.assertAlmostEqual(frame['experimental_bearing_median_deg'],-14.2987686488,places=4)
                else:self.assertAlmostEqual(frame['experimental_bearing_deg'],expected,places=4)
                self.assertAlmostEqual(frame['experimental_bearing_centroid_deg'],centroid,places=4)
                self.assertFalse(historical.feed(engine.feed(folders[-1]))['experimental_bearing_updated'])


if __name__=='__main__':unittest.main()
