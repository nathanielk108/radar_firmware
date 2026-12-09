"""Frozen-rule scoring for surveyed outdoor validation and same-data comparisons.

Targets and controls are supplied to these post-reconstruction functions only.
Coordinates use the fixed survey frame in metres. Missing coverage stays unknown.
"""
import itertools
import math

import numpy as np

from .imaging import db


def _peaks(snap,power,limit):
    measured=np.where(np.isfinite(power),power,-np.inf)
    border=np.pad(measured,1,constant_values=-np.inf)
    height,width=power.shape
    peaks=measured>limit
    has_lower=np.zeros(power.shape,bool)
    for a,b in itertools.product(range(3),repeat=2):
        neighbor=border[a:a+height,b:b+width]
        # Cropping a rising shoulder at a coverage boundary does not produce a
        # measured peak. Require the surrounding 8 cells to have observations.
        peaks &= np.isfinite(neighbor)&(measured>=neighbor)
        has_lower |= measured>neighbor
    peaks &= has_lower
    iy,ix=np.nonzero(peaks)
    order=np.argsort(-power[iy,ix],kind="stable")
    x,y=np.asarray(snap["x_m"]),np.asarray(snap["y_m"])
    chosen=[]
    for i in order:
        px,py=float(x[ix[i]]),float(y[iy[i]])
        if all(math.hypot(px-p[0],py-p[1])>=.35 for p in chosen):
            chosen.append((px,py,int(iy[i]),int(ix[i])))
    return chosen


def _fwhm(snap,power,peak,direction):
    x,y,iy,ix=peak
    axis_x,axis_y=np.asarray(snap["x_m"]),np.asarray(snap["y_m"])
    pixel=float(axis_x[1]-axis_x[0])
    half=power[iy,ix]/2
    lengths=[]
    for side in (-1,1):
        for j in range(1,len(axis_x)+len(axis_y)):
            sx=int(round((x+side*j*pixel*direction[0]-axis_x[0])/pixel))
            sy=int(round((y+side*j*pixel*direction[1]-axis_y[0])/pixel))
            if not (0<=sx<len(axis_x) and 0<=sy<len(axis_y)) or not np.isfinite(power[sy,sx]):
                return None
            if power[sy,sx]<half:
                lengths.append((j-.5)*pixel)
                break
    return float(sum(lengths)) if len(lengths)==2 else None


def _surveys(targets):
    xyz=np.asarray(targets,dtype=float)
    if xyz.ndim!=2 or xyz.shape[1] not in (2,3) or not np.all(np.isfinite(xyz)):
        raise ValueError("Enter surveyed target coordinates in field metres.")
    return xyz[:,:2]


def score_map(snap,targets,controls=(),power=None,threshold=None):
    targets=_surveys(targets)
    power=np.asarray(snap["latest"] if power is None else power)
    threshold=np.asarray(snap.get("latest_threshold",snap["threshold"]) if threshold is None else threshold)
    peaks=_peaks(snap,power,threshold)
    x,y=np.meshgrid(snap["x_m"],snap["y_m"])
    # Unique assignment minimizes distance within a predeclared 1 m association
    # gate. Detection and the separate 0.50 m accuracy goal are both reported.
    matches={}
    used=set()
    def covered(tx,ty):
        # Survey coordinates need measured support at their own position.
        # Otherwise an interior maximum could be credited to an unknown mark
        # just across the range boundary through the 1 m association gate.
        cells=[]
        for coord,axis in ((tx,snap["x_m"]),(ty,snap["y_m"])):
            if not axis[0]<=coord<=axis[-1]:
                return False
            right=int(np.searchsorted(axis,coord))
            cells.append([right] if axis[right]==coord else [right-1,right])
        return np.isfinite(power[np.ix_(cells[1],cells[0])]).all()
    pairs=sorted((math.hypot(tx-px,ty-py),i,j) for i,(tx,ty) in enumerate(targets) if covered(tx,ty)
                 for j,(px,py,_,_) in enumerate(peaks))
    for distance,i,j in pairs:
        if distance<=1 and i not in matches and j not in used:
            matches[i]=j
            used.add(j)
    results=[]
    for i,(tx,ty) in enumerate(targets):
        disk=(x-tx)**2+(y-ty)**2<=.5**2
        observed_fraction=float(np.mean(np.isfinite(power[disk]))) if disk.any() else 0.
        if i not in matches:
            results.append(dict(detected=False,observed_fraction=observed_fraction))
            continue
        p=peaks[matches[i]]
        px,py,iy,ix=p
        distance=math.hypot(px,py)
        if distance==0:
            raise ValueError("A target overlaps the tape origin.")
        axis=(px/distance,py/distance)
        d2=(x-px)**2+(y-py)**2
        clutter=power[(d2>=.8**2)&(d2<=1.5**2)&np.isfinite(power)]
        results.append(dict(detected=True,observed_fraction=observed_fraction,xy_m=[px,py],
                    range_error_m=distance-math.hypot(tx,ty),lateral_error_m=px-tx,
                    localization_error_m=math.hypot(px-tx,py-ty),
                    correct_side=(px*tx>0) if tx!=0 else None,
                    radial_fwhm_m=_fwhm(snap,power,p,axis),lateral_fwhm_m=_fwhm(snap,power,p,(axis[1],-axis[0])),
                    contrast_db=float(db(power[iy,ix]/max(float(np.median(clutter)),1e-30))) if len(clutter) else None))
    controls_out=[]
    for xmin,xmax,ymin,ymax in controls:
        region=(x>=xmin)&(x<=xmax)&(y>=ymin)&(y<=ymax)
        count=sum(xmin<=p[0]<=xmax and ymin<=p[1]<=ymax for p in peaks)
        fraction=float(np.isfinite(power[region]).mean()) if region.any() else 0.
        controls_out.append(dict(rect_m=[xmin,xmax,ymin,ymax],peaks=count,observed_fraction=fraction))
    return dict(targets=results,controls=controls_out,peak_count=len(peaks))


def _compatible(snapshots):
    a=snapshots[0]
    if any(s.get("calibration_id")!=a.get("calibration_id") or
           not np.array_equal(a["x_m"],s["x_m"]) or not np.array_equal(a["y_m"],s["y_m"])
           for s in snapshots):
        raise ValueError("Compare only maps from matching field grids and calibration.")


def _first_detection(snap,targets):
    if "first_detection_s" in snap:
        return list(snap["first_detection_s"])
    updates=snap.get("updates",[])
    first=[None]*len(targets)
    if "start_s" not in snap:
        return first
    for partial in updates:
        age=partial.get("display_s",partial["time_s"])-snap["start_s"]
        if age<0:
            continue
        for i,result in enumerate(score_map(partial,targets)["targets"]):
            if result["detected"] and first[i] is None:
                first[i]=float(age)
    return first


def compare_passes(snapshots,targets,controls):
    if not snapshots:
        raise ValueError("Record validation passes before scoring.")
    _compatible(snapshots)
    targets=_surveys(targets)
    common=np.logical_and.reduce([np.isfinite(s["latest"]) for s in snapshots])
    scores=[]
    for s in snapshots:
        result=score_map(s,targets,controls)
        result["first_detection_s"]=_first_detection(s,targets)
        result["pass_id"]=s.get("pass_id")
        scores.append(result)
    target_summary=[]
    for i in range(len(targets)):
        found=[r["targets"][i] for r in scores if r["targets"][i]["detected"]]
        def median_error(field):
            return float(np.median([abs(v[field]) for v in found])) if found else None
        target_summary.append(dict(detected_passes=len(found),median_abs_range_error_m=median_error("range_error_m"),
                                   median_abs_lateral_error_m=median_error("lateral_error_m")))
    false_passes=sum(any(r["peaks"] for r in s["controls"]) for s in scores)
    controls_covered=bool(controls) and all(all(r["observed_fraction"]>=.95 for r in s["controls"]) for s in scores)
    groups=[]
    for n in (1,2,4,8):
        for reverse in (False,True):
            order=list(reversed(snapshots)) if reverse else snapshots
            for start in range(0,len(order)-n+1,n):
                ss=order[start:start+n]
                weights=np.stack([s["latest_weight"] for s in ss])
                weight=weights.sum(axis=0)
                def avg(key):
                    total=np.nansum(np.stack([s[key] for s in ss])*weights,axis=0)
                    return np.divide(total,weight,where=common&(weight>0),out=np.full_like(weight,np.nan))
                grouped=score_map(ss[-1],targets,controls,avg("latest"),avg("latest_threshold"))
                groups.append(dict(size=n,order="reverse" if reverse else "recorded",pass_ids=[s.get("pass_id") for s in ss],**grouped))
    qualified=(controls_covered and false_passes<=1 and all(r["detected_passes"]>=9 and
                   r["median_abs_range_error_m"]<=.5 and r["median_abs_lateral_error_m"]<=.5 for r in target_summary))
    return dict(passes=len(scores),per_pass=scores,targets=target_summary,passes_with_control_peak=false_passes,
                controls_covered=controls_covered,goals_met=bool(qualified) if len(scores)==10 and controls_covered else None,
                groups=groups,common_cells=int(common.sum()),disjoint_eight_pass_groups=len(scores)//8,
                rule="Interior local maxima above frozen per-cell power threshold with all eight neighbors observed. Suppress peaks within 0.35 m. Match targets uniquely within 1 m. Reverse order is correlated.")


def angular_checks(single_channel,combined,marks,controls,measured_half_range_m,delay_cell_m):
    """Each channel set maps A/B/AB to lists of clockwise and reverse pass maps."""
    marks=_surveys(marks)
    if len(marks)!=2 or not marks[0,0]<0<marks[1,0] or delay_cell_m<=0:
        raise ValueError("Supply surveyed left and right marks and a positive measured delay cell.")
    sep=None
    if measured_half_range_m is not None and len(measured_half_range_m)==2 and all(np.isfinite(measured_half_range_m)):
        sep=float(abs(measured_half_range_m[0]-measured_half_range_m[1]))
    report=dict(primary_half_range_difference_m=sep,measured_cell_m=float(delay_cell_m),
                within_one_cell=bool(sep<=delay_cell_m) if sep is not None else None)
    for name,scenes in (("primary",single_channel),("combined",combined)):
        output={}
        for scene in ("A","B","AB"):
            output[scene]=[]
            for s in scenes.get(scene,[]):
                score=score_map(s,marks,controls)
                left,right=score["targets"]
                output[scene].append(dict(pass_id=s.get("pass_id"),peaks=score,
                    two_distinct_signed_peaks=bool(left.get("correct_side") and right.get("correct_side")),
                    peak_at_unused_mark=right["detected"] if scene=="A" else left["detected"] if scene=="B" else None))
        report[name]=output
    return report


def review_wall(snapshot,wall_segment,stations):
    """Flag geometric image-source alternatives across independent station maps.

    The plane must be observed in each view. Mirrored paths through the finite
    segment can exactly match the apparent direct path to the virtual image.
    Reflectivity is retained because either structure can also be real.
    """
    a,b=np.asarray(wall_segment,dtype=float)
    along=b-a
    length=np.linalg.norm(along)
    if length<=.3:
        raise ValueError("Enter distinct endpoints of an observed wall segment.")
    tangent=along/length
    normal=np.array([-tangent[1],tangent[0]])
    x,y=np.meshgrid(snapshot["x_m"],snapshot["y_m"])
    d=(x-a[0])*normal[0]+(y-a[1])*normal[1]
    u=(x-a[0])*tangent[0]+(y-a[1])*tangent[1]
    line=(abs(d)<.15)&(u>=0)&(u<=length)
    flagged=np.zeros(x.shape,bool)
    views=[]
    for pos,s in stations:
        _compatible([snapshot,s])
        if any(np.linalg.norm(np.array(pos)[:2]-v[0])<.5 for v in views):
            continue
        measured=line&np.isfinite(s["latest"])
        seen=measured&(s["latest"]>s["latest_threshold"])
        if seen.sum()<3 or np.ptp(u[seen])<.3*length:
            continue
        views.append((np.asarray(pos)[:2],s))
    if len(views)<2:
        return flagged,"A second laterally separated station with observed wall support is required."
    for px,py,_,_ in _peaks(snapshot,snapshot["latest"],snapshot["latest_threshold"]):
        p=np.array([px,py])
        signed=float((p-a)@normal)
        image=p-2*signed*normal
        alternative=(x-image[0])**2+(y-image[1])**2<.3**2
        if abs(signed)<.3:
            continue
        supported=0
        for source,s in views:
            d0=float((source-a)@normal)
            if d0*signed<=0:
                continue
            # The reflected ray from the station must intersect the actual wall.
            hit=source+(image-source)*(d0/(d0+signed))
            if 0<=(hit-a)@tangent<=length and np.any(alternative&(s["latest"]>s["latest_threshold"])):
                supported+=1
        if supported>=2:
            flagged |= alternative
    return flagged,("Geometrically plausible mirror returns; original power retained." if flagged.any()
                    else "No supported mirror pair; suppression inconclusive.")
