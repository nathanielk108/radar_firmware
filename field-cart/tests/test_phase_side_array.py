import unittest

from radar.combined_bearing import predict_groups
from radar.phase_side_array import array_on_side,_far_on_side


def mesh(left):
    anchors=[dict(radar_radius_ft=r,bearing_deg=a,feature=[v,.4],tentative_only=False)
             for r in (10.,14.) for a,v in [(-20.,left),(0.,0.),(20.,1.)]]
    return dict(id='measured-fixture',range_profile_id='range',mesh_id='mesh',anchors=anchors,
        inverse_cov=[[1600.,0.],[0.,1600.]],triangles=[[0,3,4],[0,1,4],[1,4,5],[1,2,5]])


def obs(x):
    return [dict(range_ft=12.,feature=[x,.4],min_power_over_empty_db=[14.,15.]) for _ in range(4)]


class PhaseSideArrayTests(unittest.TestCase):
    def test_clipped_curves_recover_distinct_magnitudes_on_both_sides(self):
        rule=mesh(2.)
        groups=obs(.5)
        self.assertIsNone(predict_groups(rule,groups)['bearing_deg'])
        left=array_on_side(rule,groups,12.,-1)
        right=array_on_side(rule,groups,12.,1)
        self.assertAlmostEqual(left['bearing_deg'],-5.)
        self.assertAlmostEqual(right['bearing_deg'],10.)
        self.assertEqual(left['method'],'side-constrained-array')
        self.assertLess(left['right_ft'],0.)

    def test_same_signed_released_point_preserved_and_disagreeing_side_can_abstain(self):
        rule=mesh(-1.)
        groups=obs(.5)
        original=predict_groups(rule,groups)
        good=array_on_side(rule,groups,12.,1)
        for k in ('bearing_deg','range_ft','forward_ft','right_ft','status','group_span_deg'):
            self.assertEqual(good[k],original[k])
        self.assertIsNone(array_on_side(rule,groups,12.,-1)['bearing_deg'])
        self.assertIsNone(array_on_side(rule,groups,12.,0)['bearing_deg'])
        self.assertIsNone(array_on_side(rule,groups,13.,1)['bearing_deg'])

    def test_power_range_and_distance_gates_survive_clipping(self):
        rule=mesh(2.)
        groups=obs(.5)
        groups[0]['min_power_over_empty_db']=[4.,25.]
        self.assertIsNone(array_on_side(rule,groups,12.,1)['bearing_deg'])
        groups=obs(5.)
        self.assertIsNone(array_on_side(rule,groups,12.,1)['bearing_deg'])
        groups=obs(.5)
        for g in groups:g['range_ft']=16.
        self.assertIsNone(array_on_side(rule,groups,16.,1)['bearing_deg'])

    def test_far_branch_retains_absolute_distance_and_edge_gate(self):
        far=dict(model=dict(angles=[-18.,0.,18.],anchors=[[2.,.4],[0.,.4],[1.,.4]],
                            inverse_cov=[[1600.,0.],[0.,1600.]]),
                 max_curve_distance=3,max_edge_excess_deg=5,agreement_deg=5,ambiguity_margin=1)
        self.assertAlmostEqual(_far_on_side(far,[.5,.4],-1)['angle'],-4.5)
        self.assertIsNone(_far_on_side(far,[2.,1.],-1)['angle'])
        self.assertIsNone(_far_on_side(far,[0.,.4],1)['angle'])
