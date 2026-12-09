"""Signed target-minus-empty power differences, computed before peak finding."""
import numpy as np

from .imaging import db
from .novel_peaks import local_peaks


def describe(axis, target, empties, cell):
    """Use equal weights for independent empty records; retain peaks of either sign."""
    axis=np.asarray(axis,float)
    target=np.asarray(target,float)
    empties=np.asarray(empties,float)
    if (target.shape!=axis.shape or empties.ndim!=2 or empties.shape[1:]!=axis.shape or
            len(empties)<2 or not np.isfinite(empties).all() or not np.isfinite(target).all()):
        raise ValueError("Two or more compatible finite empty spectra are required.")
    mean=empties.mean(axis=0)
    delta=target-mean
    # Each empty acts once as unknown against all the other empty records.
    controls=(empties-mean)*(len(empties)/(len(empties)-1))
    control_peaks=[local_peaks(c) for c in controls]
    single=[local_peaks(target-e) for e in empties]
    rows=[]
    for i,prom in local_peaks(delta):
        nearby=abs(axis-axis[i])<=cell
        nearest=[]
        for j,peaks in enumerate(control_peaks):
            if not peaks:
                nearest.append(None)
                continue
            k,p=min(peaks,key=lambda pk:abs(axis[pk[0]]-axis[i]))
            nearest.append(dict(view=j+1,apparent_m=float(axis[k]),offset_m=float(axis[k]-axis[i]),
                                value_v2=float(controls[j,k]),prominence_v2=float(p)))
        offsets=[abs(p["offset_m"]) for p in nearest if p]
        rivals=[p for ps in control_peaks for k,p in ps if nearby[k]]
        rows.append(dict(kind="residual",index=i,apparent_m=float(axis[i]),
            residual_v2=float(delta[i]),prominence_v2=float(prom),
            empty_mean_v2=float(mean[i]),above_floor_db=float(db(target[i])-db(mean[i])),
            vs_each_empty_v2=(target[i]-empties[:,i]).tolist(),
            each_empty_peak_match=[any(nearby[k] for k,_ in peaks) for peaks in single],
            empty_control_v2=controls[:,i].tolist(),
            max_control_v2=float(controls[:,nearby].max()),max_control_prominence_v2=float(max(rivals,default=0.)),
            nearest_empty_peaks=nearest,no_empty_peak_one_cell=all(x>cell for x in offsets),
            no_empty_peak_half_cell=all(x>cell/2 for x in offsets)))
    return delta,rows
