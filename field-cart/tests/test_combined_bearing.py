from copy import deepcopy
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from radar import store
from radar.combined_bearing import load_profile, predict_groups, predict_receipt
from radar.live_range import LiveRange


def square():
    # Known invertible feature surface; both radial edges have finite angular extent.
    anchors = [dict(radar_radius_ft=r,bearing_deg=a,feature=[a/10+(r-6)/10,1.0],
                    tentative_only=False) for r,a in ((6,-20),(6,20),(10,-20),(10,20))]
    rule = dict(anchors=anchors,triangles=[[0,2,3],[0,3,1]],
                inverse_cov=[[4,0],[0,4]],range_profile_id='range')
    rule['id']=store.digest(rule)
    return rule


def group(r,feature):
    return dict(range_ft=r,feature=feature,min_power_over_empty_db=[12,14])


class CombinedBearingTests(unittest.TestCase):
    def test_recording_uses_its_own_routing_snapshot(self):
        # Make a second valid calibration identity. The snapshot must win even when
        # a newer bundled calibration exists with identical receiver readbacks.
        archived=deepcopy(load_profile())
        archived.pop('angle_response',None)
        archived.pop('angle_response',None)
        archived['routing']['snapshot_fixture']='version retained in this recording'
        archived['id']=store.digest({k:v for k,v in archived.items() if k!='id'})
        axis=np.linspace(0,50000,51)
        p=dict(training={},settings={'program':{'duration_us':330.,'slope_hz_s':6e11}},
               if_hz=axis.tolist(), empty_power=np.ones((2,4,51)).tolist(),
               check_power=np.ones((2,4,51)).tolist(),offset_ft={'strict':None,'amplitude':None})
        p['id']=store.digest(p)
        with TemporaryDirectory() as folder:
            reference=Path(folder)/'parked-range.json'
            store.write(reference,p)
            store.write(reference.with_name('combined-bearing.json'),archived)
            engine=LiveRange(reference)
            self.assertEqual(engine.experimental_bearing.rule['id'],archived['id'])
            self.assertFalse(engine.experimental_bearing.available)
            self.assertNotEqual(engine.experimental_bearing.rule['id'],load_profile()['id'])

    def test_barycentric_position_at_radial_boundary_and_inside(self):
        rule=load_profile(square())
        for radius,angle in [(6,-20),(8,15),(10,0)]:
            rows=[group(radius,[angle/10+(radius-6)/10,1.]) for _ in range(4)]
            score=predict_groups(rule,rows)
            self.assertEqual(score['status'],'experimental')
            self.assertAlmostEqual(score['bearing_deg'],angle)
            self.assertAlmostEqual(score['forward_ft'],radius*np.cos(np.deg2rad(angle)))
            self.assertAlmostEqual(score['right_ft'],radius*np.sin(np.deg2rad(angle)))
            self.assertFalse(score['qualified'])

    def test_tentative_support_and_conflicting_groups(self):
        rule=square()
        for anchor in rule['anchors']: anchor['tentative_only']=True
        point=predict_groups(rule,[group(8,[1.2,1.]) for _ in range(4)])
        self.assertEqual(point['status'],'tentative')
        self.assertAlmostEqual(point['bearing_deg'],10.)
        mixed=predict_groups(rule,[group(8,[x,1.]) for x in (-1.8,-1.8,2.2,2.2)])
        self.assertIsNone(mixed['bearing_deg'])
        self.assertEqual(mixed['in_family'],4)
        self.assertEqual(len(mixed['projections']),4)

    def test_weak_unmatched_nonfinite_and_outside_guard(self):
        rule=load_profile()
        node=rule['anchors'][0]
        base=[group(node['radar_radius_ft'],node['feature']) for _ in range(4)]
        for update in [dict(range_ft=4),dict(range_ft=20.3),dict(feature=[np.nan,1]),
                       dict(min_power_over_empty_db=[40,5.99]),dict(invalid_reason='Paired range ambiguous')]:
            rows=deepcopy(base)
            rows[0].update(update)
            with self.subTest(change=update):
                score=predict_groups(rule,rows)
                self.assertIsNone(score['bearing_deg'])
                self.assertIsNone(score['right_ft'])
        changing=[group(r,node['feature']) for r in [7,7,11,11]]
        self.assertIn('range cell',predict_groups(rule,changing)['reason'])
        bad=deepcopy(rule)
        bad['anchors'][0]['feature'][1]+=.1
        with self.assertRaisesRegex(ValueError,'integrity'):
            load_profile(bad)

    def test_overlapping_range_domains_route_before_projection(self):
        rule=load_profile()
        cut=rule['far_rule']['range_gate_ft'][0]
        far_center=rule['far_rule']['model']['anchors'][1]
        rows=[group(r,far_center) for r in [cut-.15,cut,cut+.15,cut+.15]]
        score=predict_groups(rule,rows)
        self.assertEqual(score['branch'],'mesh')
        self.assertEqual(score['branch_id'],rule['parent_mesh_id'])
        self.assertEqual(len(score['projections']),4)
        for r in (cut,19.9,20.):
            rows=[group(r,far_center) for _ in range(4)]
            self.assertEqual(predict_groups(rule,rows)['branch'],'far-local')
            rows[0]['feature']=[-100,1]
            rows[1]['feature']=[-100,1]
            score=predict_groups(rule,rows)
            self.assertEqual(score['branch'],'far-local')
            self.assertIsNone(score['bearing_deg'])
            self.assertEqual(score['branch_id'],rule['far_rule']['id'])

    def test_coalescing_receiver_features_abstain(self):
        rule=square()
        for a in rule['anchors']:a['feature']=[1.,1.]
        score=predict_groups(rule,[group(8,[1.,1.]) for _ in range(4)])
        self.assertIsNone(score['bearing_deg'])
        self.assertEqual(score['in_family'],0)

    def test_measured_outer_anchors_are_tentative_and_need_four_strong_returns(self):
        rule=load_profile()
        for name,sign in [('short_outer_left',-1),('short_outer_right',1)]:
            anchor=next(a for a in rule['anchors'] if a['name']==name)
            self.assertTrue(anchor['tentative_only'])
            valid=group(anchor['radar_radius_ft'],anchor['feature'])
            rows=[deepcopy(valid) for _ in range(4)]
            result=predict_groups(rule,rows)
            self.assertEqual(result['status'],'tentative')
            self.assertGreater(sign*result['right_ft'],0)
            self.assertAlmostEqual(result['bearing_deg'],anchor['bearing_deg'])
            rows[-1].update(range_ft=1.4,min_power_over_empty_db=[3.4,3.7])
            self.assertIsNone(predict_groups(rule,rows)['bearing_deg'])

    def test_historical_thirteen_foot_receipt_replays_with_each_frozen_mesh(self):
        work=Path(__file__).resolve().parents[3]/'work'
        old=work/'combined-bearing/combined-routing-profile-v2.json'
        receipt=work/'bearing-blind-scores/blind-02-blind.json'
        if not old.is_file() or not receipt.is_file():self.skipTest('Historical calibration and feature receipt unavailable')
        former=predict_receipt(load_profile(old),store.read(receipt))
        self.assertAlmostEqual(former['bearing_deg'],17.87506,places=4)
        current=predict_receipt(load_profile(),store.read(receipt))
        self.assertIsNone(current['bearing_deg'])
        self.assertEqual(current['in_family'],3)
        self.assertGreater(current['median_deg'],current['sector_deg'][1])
        self.assertIn('surveyed angular sector',current['reason'])

    def test_receipt_hash_disjoint_windows_and_range_binding(self):
        rule=square()
        row=dict(group=[0,0,0,.76],cross_relation=[0,0,0,.2],estimate_ft=8.,min_power_over_empty_db=[14,13])
        receipt=dict(range_profile_id='range',group_features=[dict(row,seq=i) for i in (4,8,12,16)])
        def seal(d):
            d['id']=store.digest({k:v for k,v in d.items() if k!='id'})
            return d
        score=predict_receipt(rule,seal(receipt))
        self.assertAlmostEqual(score['bearing_deg'],0.)
        receipt['group_features'][2]['seq']=9
        with self.assertRaisesRegex(ValueError,'integrity'):predict_receipt(rule,receipt)
        with self.assertRaisesRegex(ValueError,'disjoint'):predict_receipt(rule,seal(receipt))
        receipt['range_profile_id']='different'
        with self.assertRaisesRegex(ValueError,'another range'):predict_receipt(rule,seal(receipt))

    def test_physical_far_and_short_visits_through_live_entry(self):
        # Historical labeled visits only. Survey and session name are never inputs to prediction.
        base=Path.home()/'Documents/radar-field-data/cart-j14-right-left'
        cases=[('20261209T212814.471492Z-live-wall-range-758f5','far-local',-18.435),
               ('20261209T212645.549247Z-live-wall-range-35682','far-local',.6814),
               ('20261209T212944.016120Z-live-wall-range-e23f0','far-local',None),
               ('20261209T210029.552226Z-live-wall-range-34548','mesh',-11.7704),
               ('20261209T211109.684788Z-live-wall-range-3601d','mesh',None),
               ('20261209T203352.800371Z-live-wall-range-80949','mesh',2.2206),
               ('20261209T212227.417510Z-live-wall-range-01338','mesh',None),
               ('20261209T212336.670939Z-live-wall-range-613ec','mesh',None),
               ('20261209T212445.991373Z-live-wall-range-0c866',None,None)]
        if any(not (base/name/'slope-windows').is_dir() for name,_,_ in cases):
            self.skipTest('Archived physical test visits are not installed')
        for name,branch,expected in cases:
            session=base/name
            with self.subTest(name=name):
                engine=LiveRange(session/'calibration'/'parked-range.json')
                windows=sorted((session/'slope-windows').glob('window-*'))[:16]
                self.assertEqual(len(windows),16)
                for j,window in enumerate(windows,1):
                    frame=engine.feed(window)
                    if j<16:self.assertIsNone(frame['experimental_wall_point'])
                self.assertEqual(frame['experimental_bearing_branch'],branch)
                self.assertFalse(frame['bearing_supported'])
                point=frame['experimental_wall_point']
                if expected is None:self.assertIsNone(point)
                else:
                    self.assertAlmostEqual(point['bearing_deg'],expected,places=3)
                    self.assertFalse(point['registered'])
                    self.assertEqual(point['branch_id'],frame['experimental_bearing_branch_id'])
                self.assertFalse(engine.feed(windows[-1])['experimental_bearing_updated'])
