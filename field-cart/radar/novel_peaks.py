"""Descriptive spectral peaks against every frozen outdoor clear direction."""
import numpy as np

from .imaging import db


def local_peaks(level):
    """All interior maxima and their topographic prominence on the complete grid."""
    y=np.asarray(level,float)
    i=1
    found=[]
    while i<len(y)-1:
        if not y[i]>y[i-1]:
            i+=1
            continue
        end=i
        while end+1<len(y) and y[end+1]==y[i]:
            end+=1
        if end<len(y)-1 and y[end]>y[end+1]:
            h=y[i]
            higher_l=np.flatnonzero(y[:i]>h)
            higher_r=np.flatnonzero(y[end+1:]>h)
            l=int(higher_l[-1]+1) if len(higher_l) else 0
            r=int(higher_r[0]+end+1) if len(higher_r) else len(y)
            base=max(float(np.min(y[l:i+1])),float(np.min(y[end:r])))
            found.append(((i+end)//2,float(h-base)))
        i=end+1
    return found


def analyze(observation,bg,empties):
    """Use measured block bandwidth for matching. Preserve every subthreshold peak."""
    if len(empties)<2 or observation["instrument_key"]!=bg["instrument_key"] or any(
        e["instrument_key"]!=observation["instrument_key"] for e in empties):
        raise ValueError("Peak comparison needs at least two compatible empty records.")
    axis=np.asarray(observation["range_m"])
    rx=np.asarray(observation["power"])
    floor=np.asarray(bg["floor"])
    empty=np.stack([np.asarray(e["power"]) for e in empties])
    cell=float(observation["window_resolution_m"])
    result=[]
    for ch in range(2):
        if not observation.get("valid_rx",[True,True])[ch]:
            result.append(dict(valid=False,rail_codes=observation["rx"][ch]["analysis_rail_codes"],peaks=[]))
            continue
        rows=[]
        for kind in ("raw","excess"):
            reference=(floor[ch] if kind=="excess" else 1.)
            level=db(rx[ch]/reference)
            empty_curves=db(empty[:,ch,:]/reference)
            lists=[local_peaks(y) for y in empty_curves]
            for i,prominence in local_peaks(level):
                nearest=[]
                for view,pp in enumerate(lists):
                    if not pp:
                        nearest.append(None)
                        continue
                    j,_=min(pp,key=lambda p:abs(axis[p[0]]-axis[i]))
                    nearest.append(dict(view=view+1,apparent_m=float(axis[j]),offset_m=float(axis[j]-axis[i]),
                                        level_db=float(empty_curves[view,j])))
                distances=[abs(p["offset_m"]) for p in nearest if p]
                similar=abs(axis-axis[i])<=cell
                peak_raw=float(rx[ch,i])
                rows.append(dict(kind=kind,apparent_m=float(axis[i]),prominence_db=prominence,
                                 level_db=float(level[i]),raw_db_re_v2=float(db(peak_raw)),
                                 above_floor_db=float(db(peak_raw/floor[ch,i])),
                                 within_frozen_search=bool(1.5<=axis[i]<=10),
                                 above_threshold=bool(peak_raw>bg["threshold_ratio"][ch]*floor[ch,i]) if "threshold_ratio" in bg else None,
                                 nearest_empty_peaks=nearest,
                                 no_empty_peak_one_cell=all(v>cell for v in distances),
                                 no_empty_peak_half_cell=all(v>cell/2 for v in distances),
                                 vs_strongest_empty_at_bin_db=float(db(peak_raw/empty[:,ch,i].max())),
                                 vs_strongest_empty_within_cell_db=float(db(peak_raw/empty[:,ch,similar].max()))))
        result.append(dict(valid=True,peaks=rows))
    return dict(cell_m=cell,half_cell_m=cell/2,channels=result)
