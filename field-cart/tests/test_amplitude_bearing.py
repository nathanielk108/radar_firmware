import unittest

from radar.amplitude_bearing import RANGE_PROFILE_ID, amplitude_estimate, load_profile


class AmplitudeTests(unittest.TestCase):
    def test_six_untouched_visit_medians(self):
        # Four disjoint, dual-receiver groups at each independently selected paired peak.
        cases = [
            (13.665764477, [24.964426830,24.289099642,24.578594894,24.624147256], 13.226918952),
            (14.555254826, [18.785979704,17.449407996,17.928344858,15.886028462], None),
            (13.792834527, [27.292997065,27.699735041,26.988112108,27.960936627], None),
            (13.348089352, [23.019911301,24.229621186,23.688772341,23.847476538], 6.234636279),
            (14.237579701, [30.647903827,29.384717290,28.240662579,26.883478875], None),
            (13.475159402, [21.442757618,20.277094331,20.697175504,20.912681915], -18.595431539),
        ]
        for radius, gains, expected in cases:
            groups=[dict(range_ft=radius,feature=[g,0.],min_power_over_empty_db=[8,9]) for g in gains]
            result=amplitude_estimate(groups,radius,RANGE_PROFILE_ID)
            self.assertEqual(result['strong_groups'],4)
            self.assertIsNone(result['side_supported'])
            if expected is None:
                self.assertIsNone(result['bearing_deg'])
                self.assertIsNone(result['right_ft'])
            else:
                self.assertAlmostEqual(result['bearing_deg'],expected,places=6)
                self.assertLess(result['interval_deg'][0],0)
                self.assertGreater(result['interval_deg'][1],0)
                self.assertAlmostEqual(result['forward_ft']**2+result['right_ft']**2,radius**2)

    def test_unsupported_inputs_and_one_weak_group(self):
        group=dict(range_ft=14.,feature=[24.,1.],min_power_over_empty_db=[8.,10.])
        weak=dict(group,min_power_over_empty_db=[4.,10.])
        def estimate(groups,radius=14.,profile_id=RANGE_PROFILE_ID):
            return amplitude_estimate(groups,radius,profile_id)
        for groups,radius,key in (([group]*3,14.,RANGE_PROFILE_ID),([group]*4,None,RANGE_PROFILE_ID),
                                 ([group]*4,14.,'other'),([group,group,weak,None],14.,RANGE_PROFILE_ID),
                                 ([group]*3+[dict(group,range_ft=17.1)],14.,RANGE_PROFILE_ID),
                                 ([dict(group,range_ft=7.)]*4,7.,RANGE_PROFILE_ID)):
            self.assertIsNone(estimate(groups,radius,key)['bearing_deg'])
        self.assertIsNotNone(estimate([group]*3+[weak])['bearing_deg'])
        self.assertIsNone(estimate([dict(group,feature=[float('nan')])]*4)['bearing_deg'])
        with self.assertRaises(ValueError):
            load_profile(dict(load_profile(),range_cell_ft=99))
