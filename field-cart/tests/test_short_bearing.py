import unittest

import numpy as np

from radar import short_bearing


class ShortBearingInputTests(unittest.TestCase):
    def observation(self, feature, margin):
        radius = 13.0
        groups = [dict(range_ft=radius, feature=feature, min_power_over_empty_db=margin) for _ in range(4)]
        phase = [dict(end=end, range_ft=radius, paired_strong=True, paired_contrast_db=[24., 20.],
                      aligned=4, if_hz=17700., phase_deg=-28.) for end in (4, 8, 12, 16)]
        profile = short_bearing.bundled_profile()
        return short_bearing.estimate(groups, phase, radius, profile['range_profile_id'], profile=profile)

    def test_live_numpy_pairs_match_serialized_observations(self):
        features = [25.08, 1.18]
        margins = [23., 20.]
        serialized = self.observation(features, margins)
        self.assertEqual(serialized['status'], 'estimate')
        self.assertGreater(serialized['bearing_deg'], 0)
        self.assertEqual(self.observation(np.array(features), np.array(margins)), serialized)

    def test_malformed_live_pairs_cannot_produce_a_learned_angle(self):
        for invalid in (np.array(25.), np.array([[25., 1.18]]), np.array([25., np.nan])):
            with self.subTest(shape=invalid.shape):
                self.assertIsNone(self.observation(invalid, np.array([23., 20.]))['bearing_deg'])
