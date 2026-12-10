"""Short-range phase-side and receive-array angle for a single stationary reflector."""
from copy import deepcopy
from math import atan2, cos, degrees, exp, hypot, isfinite, radians, sin, sqrt
from statistics import median

import numpy as np

from . import store
from ._short_bearing_profile import PROFILE


def bundled_profile():
    return deepcopy(PROFILE)


def checked(profile):
    if (not isinstance(profile,dict) or profile.get('schema')!='short-phase-array-v1'
            or profile.get('id')!=PROFILE['id'] or store.digest({k:v for k,v in profile.items() if k!='id'})!=PROFILE['id']):
        raise ValueError('Unknown or damaged short bearing calibration')
    return profile


def _finite(v):
    return isinstance(v,(int,float)) and not isinstance(v,bool) and isfinite(v)


def _finite_pair(values):
    if isinstance(values,np.ndarray):
        if values.shape!=(2,):
            return False
        values=values.tolist()
    elif not isinstance(values,(tuple,list)) or len(values)!=2:
        return False
    return all(_finite(v) for v in values)


def _weighted(entries, values):
    return sum(w*v for (_,w),v in zip(entries,values))/sum(w for _,w in entries)


def _family(model,r):
    width=model['cell_ft']
    near=[(p,p['weight']*exp(-.5*((p['r']-r)/width)**2)) for p in model['anchors']
          if abs(p['r']-r)<=2*width]
    centers=[x for x in near if x[0]['angle']==0]
    if not centers or min(abs(x['r']-r) for x,_ in centers)>width:
        return None
    z=[_weighted(centers,[x['feature'][k] for x,_ in centers]) for k in range(2)]
    # Interpolate the measured boresight electrical reference in radial order. The
    # number of 14 ft visits must not outweigh the actual 10 ft reference at 10 ft.
    knots=sorted((p['r'],p['phase'],p['center_repeat_spread_deg']) for p,_ in centers)
    _,phase,spread=knots[0] if r<=knots[0][0] else knots[-1]
    for (r0,p0,d0),(r1,p1,d1) in zip(knots,knots[1:]):
        if r0<=r<=r1 and r1>r0:
            frac=(r-r0)/(r1-r0)
            phase=p0+frac*((p1-p0+180)%360-180)
            spread=d0+frac*(d1-d0)
            break
    axes={}
    for sign in (-1,1):
        signed=[(p,w) for p,w in near if sign*p['angle']>0]
        nearby_angles=[abs(p['angle']) for p,w in signed if abs(p['r']-r)<=width]
        if not nearby_angles:
            continue
        denom=sum(w*p['angle']**2 for p,w in signed)
        # Local least-squares receiver response per degree, fixed at measured center.
        axes[sign]=([sum(w*abs(p['angle'])*(p['feature'][k]-z[k]) for p,w in signed)/denom
                     for k in range(2)], max(nearby_angles))
    return z,phase,axes,spread


def _project(feature,center,axis,scales):
    v,max_angle=axis
    u=[v[i]/scales[i] for i in range(2)]
    x=[(feature[i]-center[i])/scales[i] for i in range(2)]
    norm=sum(t*t for t in u)
    if max_angle*sqrt(norm)<1:
        return None
    a=min(max_angle,max(0.,sum(i*j for i,j in zip(x,u))/norm))
    d=hypot(*(x[i]-a*u[i] for i in range(2)))
    return a if d<=3 else None


def _electrical(p,center,deadband):
    if (not isinstance(p,dict) or not p.get('paired_strong') or p.get('aligned',0)<3
            or not _finite(p.get('phase_deg')) or not _finite(p.get('if_hz')) or p['if_hz']<=0
            or not _finite_pair(p.get('paired_contrast_db')) or min(p['paired_contrast_db'])<6):
        return None
    delta=(center-p['phase_deg']+180)%360-180
    return None if abs(delta)>90 else 0 if abs(delta)<=deadband else 1 if delta>0 else -1


def _group(value,p,model,family,side):
    if not isinstance(value,dict) or _electrical(p,family[1],model['electrical_deadband_deg']) is None:
        return None
    r,phi=p.get('range_ft'),p.get('phase_deg')
    margin,levels=value.get('min_power_over_empty_db'),p.get('paired_contrast_db')
    x=value.get('feature')
    if (not all(_finite(v) for v in (r,phi,value.get('range_ft'),p.get('if_hz')))
            or abs(r-value['range_ft'])>1e-5 or p['if_hz']<=0
            or not all(_finite_pair(pair) for pair in (x,margin,levels))
            or min(*margin,*levels)<6):
        return None
    z,center_phase,axes,spread=family
    phase_delta=(center_phase-phi+180)%360-180
    if abs(phase_delta)>90:
        return None
    center_dist=hypot(*[(xi-ci)/sigma for xi,ci,sigma in zip(x,z,model['feature_scales'])])
    if side is None and abs(phase_delta)<=model['electrical_deadband_deg']:
        return 0. if center_dist<=model['center_sigma'] else None
    sign=side if side is not None else 1 if phase_delta>0 else -1
    a=_project(x,z,axes[sign],model['feature_scales']) if sign in axes else None
    return sign*a if a is not None and a>model['center_angle_deg'] else None


def _estimate(groups,phase_groups,radius_ft,range_profile_id,model):
    ans=dict(status='unresolved',bearing_deg=None,range_ft=radius_ft,forward_ft=None,right_ft=None,
             group_angles_deg=[],group_span_deg=None,supported_side=None,phase_side_votes=[],
             reason='No matching short-range paired return',
             model_id=model['id'],qualified=False,registered=False,source='short phase and receiver array')
    if (range_profile_id!=model['range_profile_id'] or not _finite(radius_ft)
            or not model['range_ft'][0]<=radius_ft<=model['range_ft'][1]
            or len(groups)!=4 or len(phase_groups)!=4 or any(not isinstance(p,dict) for p in phase_groups)):
        return ans
    ends=[p.get('end') for p in phase_groups]
    if any(not isinstance(n,int) or isinstance(n,bool) or n<4 for n in ends) or any(b-a!=4 for a,b in zip(ends,ends[1:])):
        return dict(ans,reason='Four consecutive nonoverlapping phase groups are required')
    ranges=[p.get('range_ft') for p in phase_groups if p.get('paired_strong')]
    if (len(ranges)<3 or not all(_finite(r) for r in ranges)
            or max(ranges)-min(ranges)>model['cell_ft'] or abs(sum(ranges)/len(ranges)-radius_ft)>1e-5):
        return dict(ans,reason='Group ranges do not reproduce this measured radius')
    family=_family(model,radius_ft)
    if family is None:
        return dict(ans,reason='No measured center reference within one range cell')
    center_votes=[_electrical(p,family[1],model['electrical_deadband_deg']) for p in phase_groups]
    votes=[_electrical(p,family[1],model['electrical_deadband_deg']+family[3]) for p in phase_groups]
    side=next((s for s in (-1,1) if votes.count(s)>=3 and -s not in votes),None)
    ans.update(supported_side=side,phase_side_votes=votes,center_phase_deg=family[1],center_repeat_spread_deg=family[3])
    angles=[_group(x,p,model,family,side) for x,p in zip(groups,phase_groups)]
    valid=[a for a in angles if a is not None]
    ans.update(group_angles_deg=angles,source_sequence=ends[-1],in_family=len(valid))
    if len(valid)<3:
        return dict(ans,reason='Fewer than three groups support an angle on the measured receiver response')
    a=median(valid)
    if side is None and not (center_votes.count(0)>=3 and valid.count(0.)>=3):
        return dict(ans,reason='Fewer than three independent electrical-phase votes confirm one side')
    if side is None:
        a=0.
    # Require three receiver projections on the phase-selected side and bound their
    # total scatter. The full observed group span is exported with every estimate.
    if side is not None and (min(side*v for v in valid)<=0 or max(valid)-min(valid)>model['max_span_deg']):
        return dict(ans,reason='Short-range phase and receiver groups disagree')
    ang=radians(a)
    return dict(ans,status='near-center' if a==0 else 'estimate',bearing_deg=a,
                forward_ft=radius_ft*cos(ang),right_ft=radius_ft*sin(ang),
                group_span_deg=[min(valid),max(valid)],
                reason='Short-range phase and receiver array agree on the measured center' if a==0
                else 'Short-range phase side and receiver-array magnitude agree')


def estimate(groups,phase_groups,radius_ft,range_profile_id,*,profile=None):
    """Use four range-matched group pairs. Positive angle and side are cart-right."""
    return _estimate(groups or [],phase_groups or [],radius_ft,range_profile_id,checked(profile) if profile is not None else PROFILE)
