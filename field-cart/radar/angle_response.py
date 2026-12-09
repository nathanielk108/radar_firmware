"""Continuous, sign-preserving calibration of angular magnitude inside a measured sector."""
import math

from . import store


def validate(calibration, parent):
    payload = {k:v for k,v in calibration.items() if k!='id'}
    if (calibration.get('id') != store.digest(payload)
            or calibration['base_profile_id'] != store.digest(parent)
            or not 0 <= calibration['neutral_deg'] < 5
            or not 0 < calibration['outer_support_max_ft'] < 20):
        raise ValueError('Angular response calibration integrity check failed')
    if not 0 < calibration['parent_anchors'] < len(parent['anchors']):
        raise ValueError('Invalid parent calibration extent')
    for family in ('mesh','far'):
        rows = calibration[family]
        if not rows or any(not 0 < row['range_ft'] <= 20 or any(
                not math.isfinite(row[s]) or row[s] <= 0 for s in ('left','right')) for row in rows):
            raise ValueError('Invalid angular response gain')
        if any(a['range_ft'] >= b['range_ft'] for a,b in zip(rows,rows[1:])):
            raise ValueError('Invalid angular response range ordering')


def corrected_angle(angle, sector, gain_left, gain_right, neutral_deg):
    if angle is None or not sector:
        return angle
    limit = -sector[0] if angle < 0 else sector[1]
    magnitude = abs(angle)
    if magnitude <= neutral_deg or magnitude >= limit or limit <= neutral_deg:
        return angle
    gain = gain_left if angle < 0 else gain_right
    x = (magnitude - neutral_deg) / (limit - neutral_deg)
    y = gain*x / (1 + (gain-1)*x)
    return math.copysign(neutral_deg + y*(limit-neutral_deg), angle)


def gains_at(calibration, radius, far):
    rows = calibration['far'] if far else calibration['mesh']
    if radius <= rows[0]['range_ft']:
        return rows[0]['left'], rows[0]['right']
    for a,b in zip(rows,rows[1:]):
        if radius <= b['range_ft']:
            u = (radius-a['range_ft'])/(b['range_ft']-a['range_ft'])
            return tuple(math.exp((1-u)*math.log(a[s])+u*math.log(b[s])) for s in ('left','right'))
    return rows[-1]['left'], rows[-1]['right']


def apply(score, calibration):
    """Calibrate the magnitude after applying the existing group and ambiguity decisions."""
    sector = score['sector_deg']
    radius = score['range_ft']
    if not sector or radius is None:
        return score
    left,right = gains_at(calibration,radius,score['branch']=='far-local')
    def transform(value):
        return corrected_angle(value,sector,left,right,calibration['neutral_deg'])

    score['angle_response'] = dict(profile_id=calibration['id'], measured_range_ft=radius,
        left_gain=left, right_gain=right, raw_bearing_deg=score['bearing_deg'],
        raw_centroid_deg=score['centroid_deg'], raw_median_deg=score['median_deg'])
    for key in ('bearing_deg','centroid_deg','median_deg','tentative_deg'):
        score[key] = transform(score[key])
    if score['group_span_deg']:
        score['group_span_deg'] = [transform(v) for v in score['group_span_deg']]
    for p in score['projections']:
        if p.get('angle') is not None:
            p['raw_angle_deg'] = p['angle']
            p['angle'] = transform(p['angle'])
    angle=score['bearing_deg']
    if angle is not None:
        score.update(forward_ft=radius*math.cos(math.radians(angle)),right_ft=radius*math.sin(math.radians(angle)))
    return score
