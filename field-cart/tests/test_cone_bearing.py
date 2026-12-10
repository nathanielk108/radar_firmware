import unittest
from unittest.mock import patch

from radar import cone_bearing as cb


class ConeBearingTests(unittest.TestCase):
    def test_current_and_archived_snapshots_keep_separate_calibrations(self):
        profile=cb.bundled_profile()
        self.assertEqual(cb.checked(profile)['policy'],cb.SHORT_POLICY)
        archived={k:v for k,v in profile.items() if k not in ('id','short_phase_reference','short_bearing')}
        archived.update(schema=1,policy='phase-side-array-v1')
        archived['id']=cb.store.digest(archived)
        self.assertEqual(cb.checked(archived)['id'],'b20523e32006baecaedbd49feda31889016ac04c3a2ba4107f75490e2de1c217')
        altered=dict(profile,short_bearing={})
        altered['id']=cb.store.digest({k:v for k,v in altered.items() if k!='id'})
        with self.assertRaises(ValueError):
            cb.checked(altered)

    def chooser(self,array,phase,gain=None,radius=14.):
        estimator=cb.LiveConeBearing.__new__(cb.LiveConeBearing)
        estimator.profile={'local':cb.LOCAL}
        models={'array':{'status':'estimate' if array is not None else 'unavailable','bearing_deg':array},
                'phase':{'bearing_deg':phase},'amplitude':{'gain_db':gain}}
        return estimator.choose(models,radius,16,{},[])

    def test_phase_supplies_side_and_array_supplies_whole_angle(self):
        for side in [-1,1]:
            result=self.chooser(side*19.,side*10.,24.)
            self.assertEqual(result['point']['bearing_deg'],side*19.)
            self.assertEqual(result['point']['right_ft']>0,side>0)

    def test_true_center_and_near_zero_phase_at_a_real_left_mark(self):
        centered=self.chooser(19.,-2.77,24.60)
        self.assertEqual(centered['point']['status'],'near-center')
        self.assertEqual(centered['point']['bearing_deg'],0.)
        off_axis=self.chooser(-17.88,-2.90,17.69)
        self.assertEqual(off_axis['point']['bearing_deg'],-17.88)
        for args in [(19.,-3.,17.69),(19.,None,24.6),(None,-3.,17.69),
                     (19.,-3.,24.6,18.)]:
            with self.subTest(args=args):
                self.assertEqual(self.chooser(*args)['state'],'assumed-center')

    def test_unavailable_array_fits_on_the_phase_selected_side(self):
        with patch('radar.phase_side_array.array_on_side',return_value={'bearing_deg':-13.}) as fit:
            result=self.chooser(None,-11.,20.)
            self.assertEqual(fit.call_args.args[-1],-1)
            self.assertEqual(result['point']['bearing_deg'],-13.)
        with patch('radar.phase_side_array.array_on_side',return_value={'bearing_deg':None}):
            result=self.chooser(17.,-12.,20.)
            self.assertEqual(result['state'],'assumed-center')
            self.assertIsNone(result['point'])
