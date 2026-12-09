"""Range-only consensus for a parked target from disjoint four-window paired peaks."""
import math

from . import store

RULE = dict(schema=1, windows_per_group=4, groups_per_visit=4, minimum_strong_groups=3,
            minimum_weaker_rx_peak_contrast_db=6.0, maximum_range_spread_cells=1.0,
            estimator='Arithmetic mean of all strong groups; abstain if any strong group disagrees',
            working_range_ft=[0,20])
RULE_ID = store.digest(RULE)


def observation(frame):
    """Retain the original paired estimate and both matched-peak contrast measurements."""
    exp = frame.get('experimental') or {}
    chosen = (frame.get('diagnostic') or {}).get('chosen') or {}
    radius = frame.get('estimate_ft')
    rx = frame.get('rx_valid') or []
    levels = chosen.get('rx_contrast_db')
    pair_ok = (radius is not None and math.isfinite(radius) and 0 <= radius <= 20
               and len(rx)==2 and all(rx) and not exp.get('ambiguous')
               and exp.get('apparent_ft') is not None
               and chosen.get('apparent_ft')==exp['apparent_ft'] and chosen.get('rx_ft')==exp.get('rx_ft'))
    levels_ok = isinstance(levels,(list,tuple)) and len(levels)==2 and all(
        isinstance(v,(float,int)) and math.isfinite(v) for v in levels)
    strong = bool(pair_ok and levels_ok and min(levels)>=RULE['minimum_weaker_rx_peak_contrast_db'])
    if not pair_ok:
        reason = frame.get('reason') or 'No unique usable paired range'
    elif not levels_ok:
        reason = 'Paired receiver contrasts are unavailable'
    elif not strong:
        reason = 'Weaker receiver peak is below 6 dB'
    else:
        reason = 'Both paired receiver peaks meet 6 dB'
    return dict(end_sequence=frame.get('capture_sequence'), range_ft=radius, paired_contrast_db=levels,
                strong=strong,used=False,reason=reason)


def aggregate(groups,cell_ft,sequence=None,updated=False):
    rows = [dict(g,used=False) for g in groups]
    strong = [g for g in rows if g['strong']]
    ready = len(rows)==RULE['groups_per_visit']
    source = rows[-1]['end_sequence'] if rows else None
    result = dict(rule_id=RULE_ID,range_ft=None,groups=rows,strong_count=len(strong),ready=ready,
                  updated=updated,source_sequence=source,
                  age_windows=sequence-source if isinstance(sequence,int) and isinstance(source,int) else None,
                  reason='Waiting for four disjoint groups')
    if not ready:
        return result
    if len(strong)<RULE['minimum_strong_groups']:
        result['reason']='Fewer than three groups meet 6 dB on both receivers'
        return result
    radii = [r['range_ft'] for r in strong]
    if not math.isfinite(cell_ft) or cell_ft<=0 or max(radii)-min(radii)>cell_ft:
        result['reason']='Strong paired ranges differ by more than one range cell'
        return result
    for row in strong: row['used']=True
    result['range_ft']=sum(radii)/len(radii)
    result['reason']=f'{len(strong)} of 4 strong paired ranges agree within one range cell'
    return result
