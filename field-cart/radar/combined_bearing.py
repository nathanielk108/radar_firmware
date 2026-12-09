"""Experimental cart-relative bearing from four independent paired range groups."""
from pathlib import Path

import numpy as np

from . import store, angle_response
from .experimental_bearing import ExperimentalBearing, _projections


def load_profile(source=None):
    if source is None:
        from ._combined_bearing_profile import PROFILE
        source = PROFILE
    rule = store.read(source) if isinstance(source, (str, Path)) else source
    if not isinstance(rule, dict) or rule.get('id') != store.digest({k:v for k,v in rule.items() if k != 'id'}):
        raise ValueError('Combined bearing profile integrity check failed')
    anchors = rule['anchors']
    points = np.asarray([[a['radar_radius_ft'], a['bearing_deg'], *a['feature']] for a in anchors], float)
    metric = np.asarray(rule['inverse_cov'], float)
    faces = np.asarray(rule['triangles'])
    if (points.ndim != 2 or points.shape[1] != 4 or not np.isfinite(points).all()
            or not np.all((points[:, 0] > 0) & (points[:, 0] <= 20))
            or not np.all(abs(points[:, 1]) < 90)
            or faces.ndim != 2 or faces.shape[1] != 3 or faces.dtype.kind not in 'iu'
            or not len(faces) or np.min(faces) < 0 or np.max(faces) >= len(anchors)
            or metric.shape != (2, 2) or not np.isfinite(metric).all()
            or not np.allclose(metric, metric.T) or np.linalg.eigvalsh(metric).min() <= 0):
        raise ValueError('Invalid surveyed bearing mesh or receiver metric')
    for face in faces:
        a, b, c = points[face, :2]
        d, e = b-a, c-a
        if abs(d[0]*e[1]-d[1]*e[0]) < 1e-9:
            raise ValueError('Degenerate surveyed bearing triangle')
    if 'routing' in rule:
        far = rule['far_rule']
        mesh = {k:v for k,v in rule.items() if k not in ('id','mesh_id','routing','far_rule','angle_response')}
        if (rule['routing'].get('version') not in (1,2) or rule['mesh_id']!=store.digest(mesh)
                or far['id']!=store.digest({k:v for k,v in far.items() if k!='id'})
                or far['range_profile_id']!=rule['range_profile_id']
                or far['range_gate_ft']!=rule['routing']['far_gate_ft']):
            raise ValueError('Combined bearing routing or constituent calibration integrity check failed')
    if 'angle_response' in rule:
        angle_response.validate(rule['angle_response'],{k:v for k,v in rule.items() if k not in ('id','angle_response')})
    return rule


def _domain(rule):
    radii = [a['radar_radius_ft'] for a in rule['anchors']]
    return [min(radii), max(radii)]


def _gate(rule, name, default):
    return rule.get('gates', {}).get(name, default)


def _slice(rule, radius):
    """Intersect measured triangles with constant radial range, retaining support quality."""
    segments = []
    for face in rule['triangles']:
        cuts = []
        for i,j in zip(face, face[1:]+face[:1]):
            a, b = rule['anchors'][i], rule['anchors'][j]
            ra, rb = a['radar_radius_ft'], b['radar_radius_ft']
            if abs(ra-rb) < 1e-9 or radius < min(ra,rb)-1e-9 or radius > max(ra,rb)+1e-9:
                continue
            t = np.clip((radius-ra)/(rb-ra), 0, 1)
            angle = a['bearing_deg']*(1-t) + b['bearing_deg']*t
            feature = np.asarray(a['feature'])*(1-t) + np.asarray(b['feature'])*t
            support = {k for k,w in ((i,1-t),(j,t)) if w > 1e-8}
            if not any(abs(v[0]-angle)<1e-8 for v in cuts):
                cuts.append((float(angle), feature, support))
        if len(cuts)==2:
            segments.append(sorted(cuts, key=lambda v:v[0]))
    return segments


def _project(rule, radius, feature):
    return _project_segments(rule,_slice(rule,radius),feature)


def _project_segments(rule, segments, feature):
    """Project a receiver observation onto the supplied measured intervals with the released gates."""
    if not segments:
        return dict(angle=None, reason='No measured angular interval at this range')
    metric = np.asarray(rule['inverse_cov'], float)
    candidates = []
    flat = []
    for (lo,x,ls), (hi,y,hs) in segments:
        direction = y-x
        den = direction @ metric @ direction
        if den < 1e-12:
            delta = feature-x
            flat.append((lo,hi,float(np.sqrt(max(0,delta@metric@delta)))))
            continue
        u = float((feature-x) @ metric @ direction / den)
        t = np.clip(u, 0, 1)
        err = feature-x-t*direction
        candidates.append(dict(angle=float(lo+t*(hi-lo)), distance=float(np.sqrt(max(0,err@metric@err))),
                               outside=float(abs(u-t)*(hi-lo)),
                               anchors=sorted((ls if t<1-1e-8 else set()) | (hs if t>1e-8 else set()))))
    if not candidates:
        return dict(angle=None, reason='Angular changes are indistinguishable in these receiver features')
    candidates.sort(key=lambda p:(round(p['distance'],10),p['outside']))
    best = candidates[0]
    angle, distance = best['angle'], best['distance']
    sector = [min(v[0][0] for v in segments),max(v[1][0] for v in segments)]
    reasons = []
    if distance > _gate(rule,'max_off_curve',3):
        reasons.append('receiver response exceeds three noise units from the measured curve')
    if best['outside'] > _gate(rule,'max_extrapolated_angle_deg',5):
        reasons.append('response projects over 5 degrees beyond the measured segment')
    different = _gate(rule,'competing_prediction_deg',5)
    margin = _gate(rule,'competing_distance_difference',1)
    if (any(abs(p['angle']-angle)>different and p['distance']-distance<margin for p in candidates[1:])
            or any(max(abs(lo-angle),abs(hi-angle))>different and d-distance<margin for lo,hi,d in flat)):
        reasons.append('different bearings fit within one noise unit')
    return dict(angle=None if reasons else angle, nearest_deg=angle, distance_sd=distance,
                sector_deg=sector, anchors=best['anchors'], reason=', '.join(reasons))


def _status(rule, reason):
    return dict(status='unresolved', reason=reason, bearing_deg=None, forward_ft=None, right_ft=None,
                centroid_deg=None, tentative_deg=None, centroid_eligible=False, median_deg=None,
                in_family=0, group_span_deg=None, range_ft=None, range_domain_ft=_domain(rule),
                sector_deg=None, projections=[], centroid_endpoint=None, model_id=rule['id'],
                branch=None,branch_id=None,mesh_id=rule.get('mesh_id',rule['id']),
                range_profile_id=rule['range_profile_id'], qualified=False)


def _local_far(far, feature):
    best,other = _projections(feature,far['model'])
    reason = ''
    if best['distance']>far['max_curve_distance']:
        reason = 'Receiver response exceeds the far calibration curve allowance'
    elif abs(best['unbounded']-best['angle'])>far['max_edge_excess_deg']:
        reason = 'Receiver response exceeds the far sector edge allowance'
    elif (abs(other['angle']-best['angle'])>far['agreement_deg']
            and other['distance']-best['distance']<far['ambiguity_margin']):
        reason = 'Competing bearings fit the far receiver response'
    return dict(angle=None if reason else best['angle'], nearest_deg=best['angle'],
                distance_sd=best['distance'], sector_deg=[far['model']['angles'][0],far['model']['angles'][-1]],
                anchors=[], reason=reason)


def predict_groups(rule, groups):
    """Score four disjoint group observations in acquisition order, without survey labels."""
    score = _raw_score(rule, groups)
    correction = rule.get('angle_response')
    return angle_response.apply(score,correction) if correction else score


def _raw_score(rule,groups,*,mesh_project=_project,far_project=_local_far):
    result = _status(rule, 'Four disjoint groups with unique, usable paired ranges are required')
    if len(groups)!=4 or any(not isinstance(g,dict) for g in groups):
        return result
    for row in groups:
        if row.get('invalid_reason'):
            result['reason'] = row['invalid_reason']
            return result
    try:
        radii = np.array([g['range_ft'] for g in groups], float)
        features = np.array([g['feature'] for g in groups], float)
        contrasts = np.array([g['min_power_over_empty_db'] for g in groups], float)
    except (KeyError, TypeError, ValueError):
        return result
    if (radii.shape!=(4,) or features.shape!=(4,2) or contrasts.shape!=(4,2)
            or not all(np.isfinite(v).all() for v in (radii,features,contrasts))
            or np.any(features[:,1] < 0)):
        return result
    radius = float(radii.mean())
    result['range_ft'] = radius
    result['minimum_rx_margin_db'] = contrasts.min(axis=0).tolist()
    lo,hi = result['range_domain_ft']
    far = rule.get('far_rule')
    use_far = False
    if far is not None:
        start,end = far['range_gate_ft']
        if radii.min()>=start and radii.max()<=end:
            lo,hi = start,end
            use_far = True
        elif rule['routing']['version']==1 and radii.min()<start<=radii.max():
            result['reason'] = 'The four groups cross the boundary between the two calibrations'
            return result
        elif rule['routing']['version']==1:
            hi = min(hi,start)
    result.update(branch='far-local' if use_far else 'mesh',branch_id=far['id'] if use_far else result['mesh_id'],
                  range_domain_ft=[lo,hi])
    if radii.min()<lo or radii.max()>hi:
        result['reason'] = 'At least one paired range lies outside the surveyed radial coverage'
        return result
    if np.ptp(radii) > _gate(rule,'max_range_span_ft',2.967):
        result['reason'] = 'The four paired ranges differ by more than one range cell'
        return result
    if np.min(contrasts)<_gate(rule,'min_signal_over_blank_db',6):
        result['reason'] = 'At least one receiver fell below 6 dB above the stronger empty reference'
        return result
    if use_far:
        projections = [far_project(far,x) for x in features]
        center = far_project(far,features.mean(axis=0))
    else:
        calibration=rule.get('angle_response')
        if calibration and min(radii)>calibration['outer_support_max_ft']:
            # The two short-range extensions have no measured support on this middle range slice.
            rule=dict(rule,triangles=[f for f in rule['triangles'] if max(f)<calibration['parent_anchors']])
            result['branch_id']=rule['parent_mesh_id']
        projections = [mesh_project(rule,r,x) for r,x in zip(radii,features)]
        center = mesh_project(rule,radius,features.mean(axis=0))
    eligible = [p for p in projections if p['angle'] is not None]
    votes = [p['angle'] for p in eligible]
    sector = center.get('sector_deg')
    result.update(projections=projections, centroid_deg=center.get('nearest_deg'),
                  sector_deg=sector, in_family=len(votes),
                  group_span_deg=[min(votes),max(votes)] if votes else None)
    if len(votes)<3 or not sector or any('sector_deg' not in p for p in projections):
        result['reason'] = 'Fewer than three groups support a unique bearing on the measured response curve'
        return result
    median = float(np.median(votes))
    result['median_deg'] = median
    if not sector[0]-1e-8 <= median <= sector[1]+1e-8:
        result['reason'] = 'The group median lies outside the surveyed angular sector at the mean range'
        return result
    if min(votes)<-5 and max(votes)>5:
        result['reason'] = 'The four groups give conflicting directions at the measured range'
        return result
    centroid = center['angle']
    same_side = (centroid is not None and (min(votes)>0 and centroid>0 or max(votes)<0 and centroid<0
                or max(abs(v) for v in votes)<=5 and abs(centroid)<=5))
    if centroid is not None and max(abs(centroid-edge)<1e-6 for edge in sector):
        result['centroid_endpoint'] = 'left' if abs(centroid-sector[0])<1e-6 else 'right'
    sparse = any(rule['anchors'][i].get('tentative_only',False)
                 for p in [*eligible,center] for i in p.get('anchors',[]))
    consensus = sum(abs(v-median)<=_gate(rule,'agreement_deg',5) for v in votes)>=3
    if consensus and not sparse:
        angle = median
        result.update(status='experimental', reason='At least three disjoint groups agree within 5 degrees')
    elif same_side and not use_far:
        angle = centroid
        result.update(status='tentative',tentative_deg=centroid,centroid_eligible=True,
                      reason='Same-side group evidence on a sparsely checked range slice' if sparse
                      else 'Same-side centroid with substantial group-to-group scatter')
    else:
        result['reason'] = 'The four groups lack a stable, supported direction'
        return result
    a = np.deg2rad(angle)
    result.update(bearing_deg=float(angle), forward_ft=float(radius*np.cos(a)),right_ft=float(radius*np.sin(a)))
    return result


def predict_receipt(rule, receipt):
    """Replay a hashed original four-group blind feature receipt without opening its session."""
    rule = load_profile(rule)
    if receipt.get('id') != store.digest({k:v for k,v in receipt.items() if k!='id'}):
        raise ValueError('Blind feature receipt integrity check failed')
    if receipt.get('range_profile_id') != rule['range_profile_id']:
        raise ValueError('Blind features belong to another range profile')
    rows = receipt.get('group_features', [])
    if [r.get('seq') for r in rows] != [4,8,12,16]:
        raise ValueError('The receipt must contain four disjoint groups from windows 1 through 16')
    groups = []
    for r in rows:
        coherence = r['group'][3]
        if coherence is None or not np.isfinite(coherence) or coherence<0:
            groups.append(None)
            continue
        groups.append(dict(range_ft=r['estimate_ft'], min_power_over_empty_db=r['min_power_over_empty_db'],
                           feature=[r['cross_relation'][3],float(np.arctanh(min(.9999,coherence)))]))
    return predict_groups(rule,groups)


class CombinedBearing(ExperimentalBearing):
    """Feed live windows and use exactly the same visit scorer as offline predictions."""
    def __init__(self, range_profile, source=None):
        self.rule = load_profile(source)
        super().__init__(range_profile)
        self.available = (self.available and self.rule['range_profile_id']==self.profile['range_profile_id']
                          and self.rule['empty_profile_id']==self.profile['id']
                          and self.rule['layout_hash']==self.profile['settings']['layout_hash'])

    def _blank(self, reason):
        out = super()._blank(reason)
        out.update(experimental_bearing_profile_id=self.rule['id'],
                   experimental_bearing_mesh_id=self.rule.get('mesh_id',self.rule['id']),
                   experimental_bearing_branch=None,experimental_bearing_branch_id=None,
                   experimental_bearing_domain_ft=self.rule.get('routing',{}).get('domain_ft',_domain(self.rule)),
                   experimental_bearing_sector_deg=None,
                   experimental_bearing_status='unresolved',experimental_bearing_qualified=False)
        return out

    def _group(self, frame):
        try:
            return self._observation(frame)
        except (OSError,KeyError,IndexError,ArithmeticError,TypeError,ValueError) as exc:
            return dict(invalid_reason=str(exc))

    def _score(self, sequence):
        score = predict_groups(self.rule,list(self.groups))
        out = self._blank(score['reason'])
        out.update(experimental_bearing_groups=len(self.groups), experimental_bearing_ready=len(self.groups)==4,
                   experimental_bearing_updated=True,experimental_bearing_source_sequence=sequence,
                   experimental_bearing_status=score['status'],experimental_bearing_in_family=score['in_family'],
                   experimental_bearing_branch=score['branch'],experimental_bearing_branch_id=score['branch_id'],
                   experimental_bearing_domain_ft=score['range_domain_ft'],
                   experimental_bearing_deg=score['bearing_deg'] if score['status']=='experimental' else None,
                   experimental_bearing_range_ft=score['range_ft'],experimental_bearing_sector_deg=score['sector_deg'],
                   experimental_bearing_group_span_deg=score['group_span_deg'],
                   experimental_bearing_median_deg=score['median_deg'],
                   experimental_bearing_angle_response=score.get('angle_response'),
                   experimental_bearing_tentative_deg=score['tentative_deg'],
                   experimental_bearing_centroid_deg=score['centroid_deg'],
                   experimental_bearing_centroid_eligible=score['centroid_eligible'],
                   experimental_bearing_centroid_endpoint=score['centroid_endpoint'],
                   experimental_bearing_rx_margin_db=score.get('minimum_rx_margin_db'),
                   experimental_bearing_group_projections=score['projections'])
        return out
