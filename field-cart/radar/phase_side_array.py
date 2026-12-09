"""Fit angular magnitude on the measured array-response side selected by independent phase."""
import math

import numpy as np

from . import angle_response
from .combined_bearing import _project_segments,_raw_score,_slice,predict_groups


def _side_segments(segments,side):
    """Clip against bearing zero by interpolation in the measured receiver-feature plane."""
    selected=[]
    for start,end in segments:
        lo,x,ls=start
        hi,y,hs=end
        if (side<0 and lo>=0) or (side>0 and hi<=0):
            continue
        if lo<0<hi:
            zero=(0.,x+(-lo/(hi-lo))*(y-x),ls|hs)
            if side<0:end=zero
            else:start=zero
        if end[0]-start[0]>1e-8:
            selected.append((start,end))
    return selected


def _bounded(rule,segments,feature,side):
    p=_project_segments(rule,_side_segments(segments,side),feature)
    if p.get('angle') is not None and side*p['angle']<=1e-8:
        p.update(angle=None,reason='Array response ends at center with no signed angular support')
    return p


def _far_on_side(far,feature,side):
    model=far['model']
    nodes=[(float(a),np.asarray(x),set()) for a,x in zip(model['angles'],model['anchors'])]
    bounds=dict(inverse_cov=model['inverse_cov'],gates=dict(max_off_curve=far['max_curve_distance'],
        max_extrapolated_angle_deg=far['max_edge_excess_deg'],competing_prediction_deg=far['agreement_deg'],
        competing_distance_difference=far['ambiguity_margin']))
    return _bounded(bounds,zip(nodes,nodes[1:]),feature,side)


def array_on_side(rule,groups,radius,side):
    """Score the released four-group array at its measured radius, given signed phase side −1 or +1."""
    result=dict(bearing_deg=None,range_ft=radius,forward_ft=None,right_ft=None,status='unresolved',
                side=side,qualified=False,registered=False,source='phase-selected array',method=None,
                model_id=rule['id'],reason='A signed phase side and its matching paired range are required')
    if side not in (-1,1) or isinstance(side,bool) or radius is None or not math.isfinite(radius) or not 0<radius<=20:
        return result
    original=predict_groups(rule,groups)
    result['original_bearing_deg']=original['bearing_deg']
    if original['range_ft'] is None or abs(original['range_ft']-radius)>1e-6:
        result['reason']='The array groups do not select the same paired range as phase'
        return result
    if original['bearing_deg'] is not None and side*original['bearing_deg']>0:
        score=original
        method='released-array'
    else:
        # Use the same radial routing, receive-power/family gates, group agreement,
        # sparse-support downgrade and final signed angular calibration.
        score=_raw_score(rule,groups,
            mesh_project=lambda local,r,x:_bounded(local,_slice(local,r),x,side),
            far_project=lambda far,x:_far_on_side(far,x,side))
        if 'angle_response' in rule:
            score=angle_response.apply(score,rule['angle_response'])
        method='side-constrained-array'
    result.update(method=method,reason=score['reason'],branch=score['branch'],branch_id=score['branch_id'],
        in_family=score['in_family'],sector_deg=score['sector_deg'],range_domain_ft=score['range_domain_ft'],
        group_span_deg=score['group_span_deg'],group_projections=score['projections'],
        angle_response=score.get('angle_response'))
    a=score['bearing_deg']
    if a is not None and side*a>0 and score['status'] in ('experimental','tentative'):
        result.update(bearing_deg=a,status=score['status'],forward_ft=score['forward_ft'],right_ft=score['right_ft'])
    return result
