"""Measured, single-reflector bearing from calibrated right/left excess IF powers."""
from pathlib import Path
import math
import numpy as np
from . import parked_range, store

METHOD='triangle right-left normalized excess gain, version 1'

def _invalid(reason,**info):
    return dict(valid=False,reason=reason,**info)

def measure_signature(powers,profile,result,*,window_ids,session_id):
    """Measure one signed receiver imbalance from four distinct paired PSD windows."""
    ids=[str(v) for v in window_ids]
    base=dict(method=METHOD,session_id=str(session_id or ''),source_windows=ids,
              range_profile_id=profile.get('id'),range_cell_ft=result.get('range_cell_ft'),
              range_ft=None,signature_db=None,signatures_db=[],interval_db=None,rx_excess_db=None)
    def reject(message):return _invalid(message,**base)
    if not base['session_id'] or len(ids)!=4 or not all(ids) or len(set(ids))!=4:
        return reject('Four distinct physical receiver windows and a session identity are required')
    if not profile.get('id') or result.get('primary_profile_id',result.get('profile_id'))!=profile['id']:
        return reject('Range profile identity mismatch')
    if 'rx_valid' in result and not all(result['rx_valid']):
        return reject('Incomplete or clipped receiver window')
    if 'valid_repeats' in result and any(len(v)!=4 for v in result['valid_repeats']):
        return reject('Four usable samples per receiver are required')
    ex=result.get('experimental')
    if ex is None:
        ex=parked_range._experimental_readout(result,profile)
    if ex.get('profile_id')!=profile['id'] or ex.get('estimate_ft') is None or ex.get('ambiguous'):
        return reject('An unambiguous in-gate experimental range is required')
    r=float(ex['estimate_ft']);apparent=float(ex['apparent_ft'])
    cell=float(result['range_cell_ft'])
    if not all(map(math.isfinite,(r,apparent,cell))) or not 0<=r<=20 or cell<=0:
        return reject('Invalid experimental range or resolution')
    base['range_ft']=r
    diag=parked_range.diagnostic_readout(result)
    if not diag['chosen'] or abs(diag['apparent_ft']-apparent)>.001:
        return reject('Range peak does not match its two-receiver evidence')
    # A second separated pair above the two recorded empty controls makes
    # the single-reflector amplitude model ambiguous even when it is weaker.
    for p in diag['pairs']:
        if abs(p['apparent_ft']-apparent)<=.5*cell or p['weaker_contrast_db']<=3.:continue
        selected=[next(c for c in rows if c['apparent_ft']==ft) for rows,ft in zip(result['candidates'],p['rx_ft'])]
        if all(c['primary_excess_v2_hz']>c['blank_level_limit_v2_hz'] and
               c['primary_prominence_v2_hz']>c['blank_prominence_limit_v2_hz'] for c in selected):
            return reject('A second separated reflector or reflection passed the receiver checks')
    x=np.asarray(powers,dtype=float)
    e=np.asarray(profile['empty_power'],dtype=float);z=np.asarray(profile['check_power'],dtype=float)
    freq=np.asarray(profile['if_hz'],dtype=float)
    if x.shape!=(2,4,len(freq)) or x.shape!=e.shape or z.shape!=e.shape:
        return reject('Four matched power spectra per receiver are required')
    span=float(profile['settings']['program']['slope_hz_s'])
    to_hz=2*span*parked_range.FT/parked_range.C
    mask=abs(freq-apparent*to_hz)<=.5*cell*to_hz
    if mask.sum()<2 or not np.isfinite(x).all() or np.any(x<0):
        return reject('Incomplete or invalid paired IF power spectra')
    target=x[:,:,mask].mean(-1)
    e=e[:,:,mask].mean(-1);z=z[:,:,mask].mean(-1)
    refs=np.array([v[:,lo:hi].mean(1) for v in (e,z) for lo,hi in ((0,4),(0,2),(2,4))])
    if not np.isfinite(refs).all() or np.min(refs)<=0:
        return reject('Empty-reference power unavailable')
    ratios=target[None,:,:]/refs[:,:,None]
    if np.min(ratios)<=10**.3:
        return reject('In at least one window the target is within 3 dB of an empty reference')
    excess_db=10*np.log10(ratios-1.)
    g=excess_db[:,0,:]-excess_db[:,1,:]
    base.update(signature_db=float(np.median(g[0])),signatures_db=g[0].tolist(),
                interval_db=[float(g.min()),float(g.max())],rx_excess_db=excess_db[0].tolist(),
                alternate_signatures_db=g[3].tolist(),band_hz=[float(freq[mask][0]),float(freq[mask][-1])])
    return dict(valid=True,reason='Measured paired receiver gain',**base)

def _stamp(model):
    model['id']=store.digest(model)
    return model

def _verified(obj):
    return isinstance(obj,dict) and bool(obj.get('id')) and obj['id']==store.digest({k:v for k,v in obj.items() if k!='id'})

def _rows(rows):
    verified=[]
    for row in rows:
        s=row['signature']
        if not s.get('valid') or s.get('method')!=METHOD:
            raise ValueError(s.get('reason') or 'Missing qualified receiver signature')
        placement=str(row.get('placement_id') or '')
        session=str(s.get('session_id') or '')
        ids=s.get('source_windows',[])
        if not placement or not session or len(ids)!=4 or len(set(ids))!=4 or not all(ids):
            raise ValueError('Separate physical stages and four identified windows per group are required')
        a=float(row['angle_deg']);r=float(row['survey_range_ft']);v=float(s['signature_db'])
        lo,hi=map(float,s['interval_db']);measured=float(s['range_ft']);cell=float(s['range_cell_ft'])
        individual=list(map(float,s['signatures_db']))
        if (len(individual)!=4 or not all(map(math.isfinite,[a,r,v,lo,hi,measured,cell,*individual]))
                or not 0<r<=20 or not 0<=measured<=20 or cell<=0 or not -90<a<90 or not lo<=v<=hi
                or min(individual)<lo-1e-8 or max(individual)>hi+1e-8 or not s.get('range_profile_id')):
            raise ValueError('Invalid survey or measured receiver evidence')
        if abs(measured-r)>.5*cell:
            raise ValueError('Measured reflector range differs from the surveyed mark by more than half a resolution cell')
        verified.append(dict(placement_id=placement,session_id=session,window_ids=list(ids),angle_deg=a,
            survey_range_ft=r,range_ft=measured,range_cell_ft=cell,signature_db=v,interval_db=[lo,hi],
            range_profile_id=s['range_profile_id']))
    return verified

def _check_independence(rows):
    used=set();session_stage={};stage_angle={}
    for r in rows:
        session=r['session_id'];stage=r['placement_id'];a=r['angle_deg']
        if session_stage.setdefault(session,stage)!=stage or stage_angle.setdefault(stage,a)!=a:
            raise ValueError('One capture session or placement was assigned to conflicting stages')
        for w in r['window_ids']:
            key=(session,str(w))
            if key in used:raise ValueError('Overlapping physical receiver windows cannot provide independent calibration evidence')
            used.add(key)

def freeze_bearing(training_rows):
    """Freeze the three monotone gain anchors without inspecting heldout recordings."""
    result=dict(schema=1,method=METHOD,created_utc=store.stamp(),training=[],status='unqualified')
    try:
        rows=_rows(training_rows);result['training']=rows
        _check_independence(rows)
        angles=sorted({r['angle_deg'] for r in rows})
        if len(angles)!=3 or not angles[0]<0==angles[1]<angles[2]:
            raise ValueError('Train on separate left, center at 0°, and right placements')
        profiles={r['range_profile_id'] for r in rows}
        if len(profiles)!=1:raise ValueError('Training groups used different range profiles')
        result['range_profile_id']=next(iter(profiles))
        marks=[r['survey_range_ft'] for r in rows];cell=min(r['range_cell_ft'] for r in rows)
        if max(marks)-min(marks)>.5*cell:
            raise ValueError('Bearing marks must be on the same surveyed range arc within half a resolution cell')
        nodes=[]
        for a in angles:
            group=[r for r in rows if r['angle_deg']==a]
            nodes.append(dict(angle_deg=a,center_db=float(np.median([r['signature_db'] for r in group])),
                lo_db=min(r['interval_db'][0] for r in group),hi_db=max(r['interval_db'][1] for r in group)))
        result['nodes']=nodes
        inc=all(l['hi_db']<r['lo_db'] for l,r in zip(nodes,nodes[1:]))
        dec=all(l['lo_db']>r['hi_db'] for l,r in zip(nodes,nodes[1:]))
        if not (inc or dec):
            raise ValueError('The measured left, center and right gain envelopes overlap or are not monotone')
        # The fitted function has no angular or range extrapolation mode.
        # Half a delay cell is the allowed range measurement tolerance at
        # the near-survey arc, not evidence of another calibrated range.
        result.update(status='frozen',reason='Training anchors frozen; independent left and right checks required',
            sign=1 if inc else -1,near_survey_ft=[min(marks),max(marks)],range_cell_ft=cell,
            range_gate_ft=[max(0.,min(marks)-.5*cell),min(20.,max(marks)+.5*cell)],
            angle_tolerance_deg=min(5.,.5*min(np.diff(angles))),sector_deg=[angles[0],angles[-1]])
    except (ValueError,TypeError,KeyError,IndexError) as e:
        result['reason']=str(e)
    return _stamp(result)

def _predict(s,fit,model_id):
    out=dict(valid=False,reason='',bearing_deg=None,interval_deg=None,model_id=model_id,range_ft=s.get('range_ft'),
             signature_db=s.get('signature_db'),reference='receiver midpoint; positive right')
    def reject(why):out['reason']=why;return out
    if not s.get('valid'):return reject(s.get('reason','Receiver signature unavailable'))
    if s.get('range_profile_id')!=fit['range_profile_id'] or s.get('method')!=METHOD:return reject('Bearing and range profile identities differ')
    rg=float(s['range_ft']);v=float(s['signature_db']);lo,hi=map(float,s['interval_db'])
    if not all(map(math.isfinite,(rg,v,lo,hi))) or not lo<=v<=hi:return reject('Invalid receiver signature')
    if not fit['range_gate_ft'][0]<=rg<=fit['range_gate_ft'][1]:return reject('Target range is outside the near-survey calibration')
    sign=fit['sign'];nodes=fit['nodes']
    y=np.array([n['angle_deg'] for n in nodes])
    x=np.array([n['center_db']*sign for n in nodes])
    lows=np.array([min(sign*n['lo_db'],sign*n['hi_db']) for n in nodes])
    highs=np.array([max(sign*n['lo_db'],sign*n['hi_db']) for n in nodes])
    v*=sign;lo,hi=sorted((lo*sign,hi*sign))
    if not x[0]<=v<=x[-1] or lo<lows[0] or hi>highs[-1]:
        return reject('Receiver response is outside the surveyed sector envelope')
    deg=float(np.interp(v,x,y))
    ab=[float(np.interp(lo,highs,y)),float(np.interp(hi,lows,y))]
    out['interval_deg']=ab
    if ab[0]<=0<=ab[1]:return reject('Bearing interval includes both sides of straight ahead')
    if ab[1]-ab[0]>2*fit['angle_tolerance_deg']:return reject('Receiver uncertainty spans too much of the surveyed sector')
    out.update(valid=True,bearing_deg=deg,reason='Surveyed single-reflector gain interpolation')
    return out

def validate_bearing(frozen_model,heldout_rows):
    """Evaluate immutable anchors on independent physical placements, left and right."""
    model=dict(schema=1,method=METHOD,created_utc=store.stamp(),status='unqualified',checks=[])
    try:
        if not _verified(frozen_model) or frozen_model.get('status')!='frozen':
            raise ValueError('A verified frozen three-anchor fit is required')
        fit=frozen_model;model.update(frozen=fit,frozen_id=fit['id'],range_profile_id=fit['range_profile_id'])
        raw=list(heldout_rows);checks=_rows(raw)
        if not checks or not {np.sign(r['angle_deg']) for r in checks}=={-1,1}:
            raise ValueError('Independent left and right checks with known signed angles are required')
        known_sessions={r['session_id'] for r in fit['training']}
        known_places={r['placement_id'] for r in fit['training']}
        if any(r['session_id'] in known_sessions or r['placement_id'] in known_places for r in checks):
            raise ValueError('Heldout marks must be independently restaged and recorded in new sessions')
        _check_independence(fit['training']+checks)
        accepted=True
        for source,r in zip(raw,checks):
            pred=_predict(source['signature'],fit,fit['id'])
            a=r['angle_deg']
            delta=pred['bearing_deg']-a if pred['valid'] else None
            lo,hi=fit['near_survey_ft'];half=.5*fit['range_cell_ft']
            on_arc=(lo-half<=r['survey_range_ft']<=hi+half and fit['sector_deg'][0]<=a<=fit['sector_deg'][1])
            contains=(pred['interval_deg'] is not None and pred['interval_deg'][0]-fit['angle_tolerance_deg']<=a<=pred['interval_deg'][1]+fit['angle_tolerance_deg'])
            ok=bool(on_arc and pred['valid'] and contains and a*pred['bearing_deg']>0 and abs(delta)<=fit['angle_tolerance_deg'])
            model['checks'].append(dict(**r,prediction=pred,error_deg=delta,passed=ok))
            accepted=accepted and ok
        if not accepted:raise ValueError('An independent marked angle failed sign, accuracy, sector or range checks')
        model.update(status='qualified',reason='Independent left and right placements passed',
                     heldout_max_abs_error_deg=max(abs(r['error_deg']) for r in model['checks']))
    except (ValueError,TypeError,KeyError,IndexError) as e:
        model['reason']=str(e)
    return _stamp(model)

def fit_bearing(training_rows,heldout_rows):
    return validate_bearing(freeze_bearing(training_rows),heldout_rows)

def estimate_bearing(signature,model):
    if not _verified(model) or model.get('status')!='qualified' or not _verified(model.get('frozen')) or model['frozen']['id']!=model.get('frozen_id'):
        return _invalid('No independently qualified bearing calibration',bearing_deg=None,interval_deg=None,
                        model_id=model.get('id') if isinstance(model,dict) else None,range_ft=signature.get('range_ft'),signature_db=signature.get('signature_db'))
    out=_predict(signature,model['frozen'],model['id'])
    out['heldout_max_abs_error_deg']=model['heldout_max_abs_error_deg']
    return out

def _file(path):
    path=Path(path)
    return path if path.suffix.lower()=='.json' else path/'live-bearing.json'

def save_bearing(path,model):
    if (not _verified(model) or model.get('status')!='qualified' or not _verified(model.get('frozen'))
            or model['frozen']['id']!=model.get('frozen_id') or not all(v['passed'] for v in model['checks'])):
        raise ValueError('A failed or unfrozen bearing model cannot be installed')
    store.write(_file(path),model)
    return _file(path)

def load_bearing(path):
    model=store.read(_file(path))
    if (not _verified(model) or model.get('status')!='qualified' or not _verified(model.get('frozen'))
            or model['frozen']['id']!=model.get('frozen_id')):
        raise ValueError('Bearing calibration integrity or heldout qualification failed')
    return model
