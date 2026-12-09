"""Level-target plan coordinates measured from the RX midpoint, right-positive."""
import math

import numpy as np

from .units import length


FT=.3048


def _unknown():
    return dict(bearing_supported=False,target_forward_ft=None,target_right_ft=None,target_bearing_deg=None)


def _number(v):
    try:
        n=float(v)
    except (ValueError,TypeError,OverflowError):
        return None
    return n if math.isfinite(n) else None


def from_polar(range_ft,bearing_deg):
    """Convert horizontal distance and signed clockwise-from-forward bearing."""
    r,angle=_number(range_ft),_number(bearing_deg)
    if r is None or angle is None or not 0<r<=20:
        return _unknown()
    angle=(angle+180.)%360.-180.
    rad=math.radians(angle)
    return dict(bearing_supported=True,target_bearing_deg=angle,
                target_forward_ft=r*math.cos(rad),target_right_ft=r*math.sin(rad))


def from_field_xy(target_xy_m,midpoint_xy_m,heading_rad):
    """Rotate field (right, forward) coordinates into the current cart frame."""
    a,b=np.asarray(target_xy_m,float),np.asarray(midpoint_xy_m,float)
    h=_number(heading_rad)
    if a.shape!=(2,) or b.shape!=(2,) or h is None or not np.isfinite([a,b]).all():
        return _unknown()
    dx,dy=a-b
    return from_polar(math.hypot(dx,dy)/FT,math.degrees(math.atan2(dx,dy)-h))


def frame_coordinates(frame,range_ft):
    """Only a qualified, fresh bearing belonging to this range yields a location."""
    if (not frame.get("bearing_supported") or any(frame.get(k) for k in
            ("bearing_stale","target_stale","pose_stale","stale"))):
        return _unknown()
    return from_polar(range_ft,frame.get("target_bearing_deg"))


def coordinate_text(value):
    if not value or not value.get("bearing_supported"):
        return "Position unresolved"
    f,r,a=(_number(value.get(key)) for key in ("target_forward_ft","target_right_ft","target_bearing_deg"))
    if None in (f,r,a):
        return "Position unresolved"
    forward=length(abs(f)*FT)+(" forward" if f>=0 else " behind")
    side="Centered" if abs(r)<.5/12 else length(abs(r)*FT)+(" right" if r>0 else " left")
    bearing=angle_text(a)
    return f"{forward}  ·  {side}  ·  {bearing}"


def angle_text(a):
    if abs(a)<.05:return "0° straight ahead"
    if abs(abs(a)-180.)<.05:return "180° behind"
    return f"{abs(a):.1f}".removesuffix(".0")+"° "+("right" if a>0 else "left")


def registered_targets(snap):
    """Cart coordinates of threshold-qualified field peaks at the displayed pose."""
    if not snap or any(snap.get(k) for k in ("pose_stale","bearing_stale","target_stale","stale")):
        return []
    power=np.asarray(snap.get("power"),float)
    limit=np.asarray(snap.get("threshold"),float)
    if power.ndim!=2 or limit.shape!=power.shape or not np.isfinite(power).any():return []
    heading=snap.get("heading_state")
    if heading is not None:
        angle=_number(heading.get("field_heading_right_deg"))
        sigma=_number(heading.get("yaw_sigma_deg"))
        if (not heading.get("valid") or not heading.get("field_anchored") or heading.get("stale")
                or sigma is None or sigma>5 or angle is None or "view_midpoint_m" not in snap):
            return []
        midpoint=np.asarray(snap["view_midpoint_m"],float)[:2]
        h=math.radians(angle)
        pose_source="field-anchored display pose"
    else:
        if snap.get("block_only") or snap.get("window_only") or snap.get("mode") in ("Range only","Awaiting IF"):
            return []
        track=np.asarray(snap.get("track"),float)
        stamp=_number(snap.get("time_s"))
        if (track.ndim!=2 or not len(track) or track.shape[1]<5 or stamp is None or
                not np.isfinite(track[-1,:5]).all() or abs(track[-1,0]-stamp)>1e-6):
            return []
        midpoint=track[-1,1:3]
        h=track[-1,4]
        pose_source="registered radar pose"
    if midpoint.shape!=(2,) or not np.isfinite(midpoint).all():return []
    from .analysis import _peaks
    age=snap.get("age_s")
    ambiguous=snap.get("ambiguous")
    rows=[]
    for px,py,iy,ix in _peaks(snap,power,limit):
        if ambiguous is not None and ambiguous[iy,ix]:continue
        elapsed=None if age is None else _number(age[iy,ix])
        if age is not None and (elapsed is None or elapsed<0 or elapsed>snap.get("max_age_s",180.)):continue
        # The scatterer is projected onto the field's reconstruction plane.
        relative=from_field_xy((px,py),midpoint,h)
        if not relative["bearing_supported"]:continue
        rows.append(dict(relative,field_x_m=px,field_y_m=py,
                         target_plan_range_ft=math.hypot(px-midpoint[0],py-midpoint[1])/FT,
                         pose_source=pose_source,age_s=elapsed,power=float(power[iy,ix])))
    return rows
