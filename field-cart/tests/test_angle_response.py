from copy import deepcopy
import math
import unittest

from radar import store
from radar.angle_response import corrected_angle, gains_at
from radar.combined_bearing import load_profile, predict_groups


class SignedCalibrationTests(unittest.TestCase):
    def test_center_endpoints_order_and_side(self):
        sector=[-19.,22.]
        values=[corrected_angle(x/10,sector,1.15,4.,2.5) for x in range(-190,221)]
        self.assertEqual(values[0],-19.)
        self.assertEqual(values[-1],22.)
        self.assertTrue(all(a<b for a,b in zip(values,values[1:])))
        for deg in (-2.5,0.,2.5):
            self.assertEqual(corrected_angle(deg,sector,1.15,4.,2.5),deg)
        self.assertGreater(corrected_angle(7.,sector,1.15,4.,2.5),abs(corrected_angle(-7.,sector,1.15,4.,2.5)))
        self.assertIsNone(corrected_angle(None,sector,1.15,4.,2.5))

    def test_range_interpolation_is_continuous_and_far_routing_independent(self):
        rule=load_profile()['angle_response']
        a,b=rule['mesh'][1:]
        mid=(a['range_ft']+b['range_ft'])/2
        left,right=gains_at(rule,mid,False)
        self.assertAlmostEqual(left,math.sqrt(a['left']*b['left']))
        self.assertAlmostEqual(right,math.sqrt(a['right']*b['right']))
        self.assertNotEqual(a['right'],b['right'])
        self.assertEqual(gains_at(rule,19.,True),(1.,1.))
        for r in rule['mesh']:
            self.assertAlmostEqual(gains_at(rule,r['range_ft']+1e-8,False)[1],r['right'],places=6)

    def test_invalid_source_fingerprint_or_gain_is_rejected(self):
        for field in ('base_profile_id','gain'):
            rule=deepcopy(load_profile())
            c=rule['angle_response']
            if field=='base_profile_id':c[field]='invalid'
            else:c['mesh'][1]['left']=0.
            c['id']=store.digest({k:v for k,v in c.items() if k!='id'})
            rule['id']=store.digest({k:v for k,v in rule.items() if k!='id'})
            with self.assertRaises(ValueError):load_profile(rule)

    def test_archived_point_and_weak_pair_from_signed_groups(self):
        # Normalized observations from the 10 ft forward, 4 ft right field repeat.
        rows=RIGHT_REPEAT
        result=predict_groups(load_profile(),rows)
        self.assertAlmostEqual(result['angle_response']['raw_bearing_deg'],6.20834253,places=5)
        self.assertAlmostEqual(result['bearing_deg'],12.93424230,places=5)
        self.assertAlmostEqual(math.hypot(result['forward_ft'],result['right_ft']),result['range_ft'])
        weak=[dict(r,min_power_over_empty_db=[3.1,6.2]) for r in rows]
        self.assertIsNone(predict_groups(load_profile(),weak)['bearing_deg'])

    def test_six_placements_are_in_the_26_visit_release_cohort_once(self):
        model=load_profile()
        response=model['angle_response']
        self.assertEqual(len(response['source_visit_ids']),26)
        self.assertEqual(len(set(response['source_visit_ids'])),26)
        self.assertEqual(response['previous_profile_id'],'32fef293df59e8c883f0c23b380c5aa7e7fb9e50e8576eec59d5877a02838ada')
        self.assertEqual(response['fit_sha256'],'bab4a434df4d3cb640600e704fed6cc991b687592212269701eac033f22faa2d')
        self.assertEqual(model['id'],'b45a402b75a936dcf6955e7e102ab307e9a61c90022382490ffaefed6b7790cc')


RIGHT_REPEAT = [
    dict(range_ft=10.55254825572835,feature=[25.89635553956253,1.1794484287124036],
         min_power_over_empty_db=[26.326023925952292,19.89976846599736]),
    dict(range_ft=10.55254825572835,feature=[26.013001382835572,1.3205743633110323],
         min_power_over_empty_db=[24.67043218497684,18.879286096310814]),
    dict(range_ft=10.298408156055686,feature=[26.250020426621703,1.3497363829461686],
         min_power_over_empty_db=[23.457809071871413,17.310878479326096]),
    dict(range_ft=10.806688355401018,feature=[25.932413849878287,1.2863594272240744],
         min_power_over_empty_db=[24.967279782586047,18.597207780924386]),
]
