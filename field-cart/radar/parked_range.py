"""Stationary triangle-ramp range diagnostics from independent dual-IF power spectra."""
from itertools import combinations
from pathlib import Path
import hashlib
import json
import os
import tempfile
import numpy as np
from . import store
from .imaging import C

FT=.3048
PROG=('min_hz','max_hz','steps','span_hz','duration_us','delay_us','slope_hz_s','cycle_us')
VERT=('DISP','COUP','INV','BWL','PROB','RANG','OFFS')
RULE=dict(mode='triangle318',gate_ft=20.,edge_extension_cells=1.,split_match_cells=.5,rx_match_cells=.5,
          floor='primary fully empty, same setup and program',alternate='independent fully empty',
          strict='Veto any split-reproduced positive blank residual maximum within half a cell',
          margin='Both full target residual peak levels and local prominences must exceed the largest bidirectional blank level and peak prominence in the half-cell from full and split-mean differences',
          permutations='Peak must clear a 5 percent maximum-statistic label permutation on 0–20 ft plus one cell against each reference',
          pairing='Maximize weaker-RX target/empty peak contrast; ties favor smaller inter-RX range disagreement',
          comparable_db=3.,offset='mean of apparent minus survey distance across two raised training marks',
          geometry='raw edge is flagged separately; operational 0–20 ft gate applies to the offset-corrected estimate')

def profile_file(path):
    path=Path(path)
    return path if path.suffix.lower()=='.json' else path/'parked-range.json'

def _peaks(y):
    # Collapse equal-valued runs to their midpoint, then find strict local maxima.
    n=len(y)
    starts=np.r_[0,np.flatnonzero(y[1:]!=y[:-1])+1]
    ends=np.r_[starts[1:]-1,n-1]
    valid=(starts>0)&(ends<n-1)
    l,r=starts[valid],ends[valid]
    return ((l+r)//2)[(y[l]>y[l-1])&(y[r]>y[r+1])]

def _prominence(y,i):
    left=np.flatnonzero(y[:i]>y[i]);right=np.flatnonzero(y[i+1:]>y[i])
    a=int(left[-1]) if len(left) else 0
    b=int(right[0]+i+1) if len(right) else len(y)-1
    return float(y[i]-max(np.min(y[a:i+1]),np.min(y[i:b+1])))

def _density(y,fs,width):
    n=round(fs*width);fft=1<<(4*n-1).bit_length()
    hop=n-n//2
    window=.5-.5*np.cos(2*np.pi*np.arange(n)/n)
    windows=np.lib.stride_tricks.sliding_window_view(y,n)[::hop]
    if len(windows)<4:raise ValueError('Insufficient signed IF record length')
    total=np.zeros(fft//2+1)
    for j in range(0,len(windows),32):
        v=windows[j:j+32].astype(float)
        fourier=np.fft.rfft((v-v.mean(1,keepdims=True))*window,n=fft,axis=-1)
        total+=np.sum(abs(fourier)**2,axis=0)
    total/=len(windows)*fs*np.dot(window,window)
    total[1:-1]*=2
    return np.fft.rfftfreq(fft,1/fs),total

def _hash(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def session_spectra(session,require_all=True,window_only=None):
    """Read a complete diagnostic session or its slope-windows directory."""
    path=Path(session)
    base=path.parent if path.name=='slope-windows' else path
    directory=path if path.name=='slope-windows' else path/'slope-windows'
    manifest=store.read(base/'manifest.json')
    layout=store.read(base/'layout.json')
    if (manifest.get('synthetic') or manifest.get('layout_hash')!=store.digest(layout)
            or layout.get('channel_map')!=['CH1 J14B right','CH2 J14A left']):
        raise ValueError('Stationary triangle mode requires the recorded physical CH1 J14B right / CH2 J14A left layout.')
    seen=set();values=[{},{}];settings=None;files=[];all_clips=[]
    for folder in ([Path(window_only)] if window_only is not None else sorted(directory.glob('window-*'))):
        w=store.read(folder/'waveform.json',{})
        if w.get('condition')!='triangle318' or w.get('status')!='complete':continue
        p={k:w['program'].get(k) for k in PROG}
        active=w.get('active_readback',{});bounds=w.get('scope_host_bounds_s',[])
        live_window=window_only is not None and w.get('capture_sequence') is not None
        if ((w.get('scene_stationary') is not True and not live_window) or active.get('state')!='active' or active.get('mode')!='triangle' or w.get('stopped_readback',{}).get('state')!='stopped'
                or any(active.get(k)!=v for k,v in p.items()) or len(bounds)!=2 or
                not w['start_ack_host_s']+w['firmware_settle_s']<=bounds[0]<=bounds[1]<=w['stop_command_host_s']):
            raise ValueError(f'Active RF readback does not support the scope interval at {folder.name}')
        meta=store.read(folder/'capture.json')
        if not meta.get('triggered'):raise ValueError('Fresh simultaneous acquisition required')
        ch=meta['analog_channels'];rate=[1/float(c['preamble'][4]) for c in ch]
        if len(rate)!=2 or min(rate)<4e6*(1-1e-8) or not np.isclose(*rate,rtol=1e-8):raise ValueError('Invalid dual IF sample rate')
        for i,c in enumerate(ch):
            pre=c['preamble']
            if (c['file']!=f'analog-ch{i+1}.bin' or len(pre)!=10 or not np.isfinite(pre).all() or
                    pre[0]!=0 or pre[1]!=0 or pre[7]<=0 or not np.isclose(pre[2]/rate[i],.04,rtol=.05)):
                raise ValueError('Expected signed-voltage scaling for a 40 ms simultaneous scope record.')
        origin=[c['preamble'][5]-c['preamble'][6]*c['preamble'][4] for c in ch]
        if abs(origin[1]-origin[0])>0.25/rate[0]:raise ValueError('Channel sample clocks disagree.')
        fs=round(rate[0],4);width=.85*float(p['duration_us'])*1e-6
        opts=meta['scope_settings']
        if (min(p['duration_us'],p['steps'],p['span_hz'],p['slope_hz_s'])<=0 or
                abs(p['max_hz']-p['min_hz']-p['span_hz'])>2 or
                not np.isclose(p['slope_hz_s'],p['span_hz']/(p['duration_us']*1e-6),rtol=1e-7) or
                not np.isclose(p['cycle_us'],2*p['duration_us'],rtol=1e-5)):
            raise ValueError('Triangle frequency readback in Hz and duration in microseconds are inconsistent.')
        if opts.get('ACQ:MODE')!='RTIM' or opts.get('TRIG:EDGE:SOUR')!='CHAN1':
            raise ValueError('Expected simultaneous two-wire, ordinary analog channel acquisition.')
        for i,span in ((1,16.),(2,1.)):
            if any(opts[f'CHAN{i}:{k}']!=v for k,v in [('DISP','1'),('COUP','DC'),('INV','0'),('BWL','0')]) or any(
                    not np.isclose(float(opts[f'CHAN{i}:{k}']),v,rtol=.02,atol=.015) for k,v in [('RANG',span),('OFFS',0.),('PROB',10.)]):
                raise ValueError(f'CH{i} voltage span, probe or coupling is incompatible with the range profile.')
        key=dict(layout_hash=manifest['layout_hash'],scope=meta['scope']['idn'],sample_rate_hz=fs,
                 program=p,vertical={f'CHAN{i}:{k}':opts[f'CHAN{i}:{k}'] for i in (1,2) for k in VERT},
                 volt_scaling=[c['preamble'][7:10] for c in ch])
        if settings is None:settings=key
        if settings!=key:raise ValueError('Triangle scope or waveform settings changed')
        rep=int(w['repeat']) if window_only is None else 1
        if rep not in (1,2,3,4) or rep in seen:raise ValueError('Unexpected triangle repeat')
        seen.add(rep)
        src=folder/'analog-volts.npy'
        if src.is_file():
            wave=np.load(src,mmap_mode='r')
            source_fingerprint={'volts_sha256':_hash(src)}
        else:
            from .analog import traces
            _,wave,_=traces(folder,meta)
            source_fingerprint={'code_sha256':[_hash(folder/c['file']) for c in ch]}
        if wave.ndim!=2 or wave.shape[0]!=2 or any(wave.shape[1]!=int(c['preamble'][2]) for c in ch):
            raise ValueError('Incomplete paired IF samples')
        clips=meta['clip_or_hole_samples']
        all_clips.append(dict(repeat=rep,counts=clips))
        files.append(dict(folder=folder.name,repeat=rep,**source_fingerprint,capture_sha256=_hash(folder/'capture.json'),
                          waveform_sha256=_hash(folder/'waveform.json')))
        for i in range(2):
            if not clips[i]:
                f,power=_density(wave[i],fs,width)
                values[i][rep]=power
    if settings is None:raise ValueError('No verified stationary triangle acquisitions in this session.')
    if require_all and (seen!={1,2,3,4} or any(set(v)!=seen for v in values)):
        raise ValueError('Four complete, unclipped triangle repeats on each receiver are required; raw recordings remain available')
    fft=1<<(4*round(fs*width)-1).bit_length()
    f=np.fft.rfftfreq(fft,1/fs)
    missing=np.full(len(f),np.nan);cfg=manifest.get('settings',{})
    empty=cfg.get('empty_scene') is True or (manifest.get('purpose') in ('slope-empty','slope-empty-check') and
          cfg.get('survey_distance_m') is None and ('removed' in str(cfg.get('scene','')).lower() or 'empty' in str(cfg.get('scene','')).lower()))
    return dict(path=str(base.resolve()),source=dict(session=manifest['session'],manifest_hash=_hash(base/'manifest.json'),windows=files),
                key=settings,if_hz=f,width_s=width,power=np.asarray([[v.get(i,missing) for i in (1,2,3,4)] for v in values]),
                tape_m=cfg.get('survey_distance_m'),empty_scene=empty,clip_counts=all_clips,valid_repeats=[sorted(v) for v in values])

def _segments(power):
    return [power.mean(0),power[:2].mean(0),power[2:].mean(0)]

def _stat(x,y):
    se=np.sqrt(x.var(axis=0,ddof=1)/len(x)+y.var(axis=0,ddof=1)/len(y))
    return (x.mean(axis=0)-y.mean(axis=0))/np.maximum(se,1e-30)

def _comparison(x,y,mask):
    curves=_segments(x-y)
    indices=[_peaks(z) for z in curves]
    a=x[:,mask];b=y[:,mask]
    observed=_stat(a,b);combined=np.concatenate((a,b))
    null=[]
    for ind in combinations(range(8),4):
        take=np.zeros(8,bool);take[list(ind)]=True
        null.append(float(np.max(_stat(combined[take],combined[~take]))))
    return curves,indices,observed,np.asarray(null)

def _candidates(x,y,z,f,width,slope):
    apparent=f*C/(2*slope*FT);cell=C/(2*slope*width*FT)
    mask=apparent<=RULE['gate_ft']+cell
    a=_comparison(x,y,mask);b=_comparison(x,z,mask)
    blank=_segments(z-y)
    blank_peaks=[_peaks(v) for v in blank]
    blanks=blank+[-v for v in blank]
    all_blank_peaks=[_peaks(v) for v in blanks]
    def near(ii,k):return ii[abs(f[ii]-f[k])<=.5/width]
    def supported(curves,indices,k):
        return bool(curves[0][k]>0 and all(curves[j][k]>0 and len(near(indices[j],k)) for j in (1,2)))
    def pvalue(res,k):return float(np.mean(res[3]>=res[2][k]-1e-10))
    result=[]
    for i in a[1][0]:
        if not mask[i] or a[0][0][i]<=0:continue
        primary=supported(a[0],a[1],i)
        alt=[k for k in near(b[1][0],i) if supported(b[0],b[1],k)]
        alt.sort(key=lambda k:abs(f[k]-f[i]))
        blank_overlap=any(supported(blank,blank_peaks,k) for k in near(blank_peaks[0],i))
        nearby=abs(f-f[i])<=.5/width
        limit=max(0.,max(float(v[nearby].max()) for v in blanks))
        prom_limit=max([0.]+[_prominence(v,k) for v,pp in zip(blanks,all_blank_peaks) for k in near(pp,i) if v[k]>0])
        prom=_prominence(a[0][0],i)
        amp_ok=bool(alt and a[0][0][i]>limit and b[0][0][alt[0]]>limit and
                    prom>prom_limit and _prominence(b[0][0],alt[0])>prom_limit)
        p=pvalue(a,i);palt=pvalue(b,alt[0]) if alt and mask[alt[0]] else 1.
        result.append(dict(if_hz=float(f[i]),apparent_ft=float(apparent[i]),inside_gate=bool(apparent[i]<=20.),
                     contrast_db=float(10*np.log10(x.mean(0)[i]/y.mean(0)[i])),primary_excess_v2_hz=float(a[0][0][i]),
                     primary_prominence_v2_hz=prom,blank_level_limit_v2_hz=limit,blank_prominence_limit_v2_hz=prom_limit,
                     split_repeat=primary,alternate_repeat=bool(alt),blank_peak=blank_overlap,
                     primary_gate_plus_edge_p=p,alternate_gate_plus_edge_p=palt,
                     strict_ok=bool(primary and alt and not blank_overlap),
                     margin_ok=bool(primary and alt and amp_ok and p<=.05 and palt<=.05)))
    return result,cell

def extract(data,profile):
    if data['key']!=profile['settings']:raise ValueError('Saved primary empty settings differ from target scope or waveform')
    f=np.asarray(data['if_hz']);x=np.asarray(data['power']);y=np.asarray(profile['empty_power']);z=np.asarray(profile['check_power'])
    slope=abs(data['key']['program']['slope_hz_s'])
    rx=[]
    cell=C/(2.*slope*data['width_s']*FT)
    for i in range(2):
        rows=[]
        if np.isfinite(x[i]).all():
            rows,cell=_candidates(x[i],y[i],z[i],f,data['width_s'],slope)
        rx.append(rows)
    choices={}
    for variant,key in [('strict','strict_ok'),('amplitude','margin_ok')]:
        pairs=[]
        for a in rx[0]:
            for b in rx[1]:
                gap=abs(a['apparent_ft']-b['apparent_ft'])
                if a[key] and b[key] and gap<=.5*cell:
                    pairs.append(dict(apparent_ft=.5*(a['apparent_ft']+b['apparent_ft']),gap_ft=gap,
                                 rx_ft=[a['apparent_ft'],b['apparent_ft']],weaker_contrast_db=min(a['contrast_db'],b['contrast_db']),
                                 inside_gate=a['inside_gate'] and b['inside_gate']))
        pairs.sort(key=lambda p:(-p['weaker_contrast_db'],p['gap_ft']))
        ambiguous=variant=='amplitude' and bool(pairs) and any(
            abs(v['apparent_ft']-pairs[0]['apparent_ft'])>.5*cell and pairs[0]['weaker_contrast_db']-v['weaker_contrast_db']<=3. for v in pairs[1:])
        choices[variant]=dict(chosen=pairs[0] if pairs and not ambiguous else None,pairs=pairs,ambiguous=ambiguous)
    return dict(choices=choices,candidates=rx,source=data['source'],range_cell_ft=cell,associated_poses=0,
                clip_counts=data['clip_counts'],valid_repeats=data['valid_repeats'])

def load_profile(path):
    p=store.read(profile_file(path))
    if store.digest({k:v for k,v in p.items() if k!='id'})!=p['id']:raise ValueError('Parked range profile integrity check failed')
    return p

def build_profile(path,primary_empty,check_empty,training_sessions):
    """Freeze two empty references and two raised marks. Labels map to source session folders."""
    dst=profile_file(path)
    y,z=[session_spectra(s) for s in (primary_empty,check_empty)]
    if not y['empty_scene'] or not z['empty_scene'] or y['tape_m'] is not None or z['tape_m'] is not None or y['source']['session']==z['source']['session'] or y['key']!=z['key']:
        raise ValueError('Two distinct stationary empty reference sessions with matching scope and RF settings are required')
    sources={k:session_spectra(s) for k,s in training_sessions.items()}
    if len(sources)!=2 or len({d['tape_m'] for d in sources.values()})!=2 or any(d['tape_m'] is None or not np.isfinite(d['tape_m']) or d['tape_m']<=0 or d['empty_scene'] for d in sources.values()):
        raise ValueError('Two distinct surveyed target distances are required for a constant delay offset')
    identities=dict(primary=y['source'],check=z['source'],training={k:v['source'] for k,v in sources.items()})
    if dst.exists():
        prior=load_profile(dst)
        if prior['sources']!=identities:raise ValueError('This path already holds a frozen profile from a different source set')
        return prior
    profile=dict(schema=1,created_utc=store.stamp(),rule=RULE,sources=identities,settings=y['key'],
                 empty_power=y['power'].tolist(),check_power=z['power'].tolist(),if_hz=y['if_hz'].tolist())
    train={k:dict(extract(v,profile),tape_ft=float(v['tape_m'])/FT) for k,v in sources.items()}
    profile['training']=train
    profile['offset_ft']={}
    for name in ('strict','amplitude'):
        choices=[(v['choices'][name]['chosen'],v['tape_ft']) for v in train.values()]
        profile['offset_ft'][name]=(float(np.mean([p['apparent_ft']-d for p,d in choices])) if all(p for p,_ in choices) else None)
    profile['id']=store.digest(profile)
    dst.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dst.parent) as tmp:
        candidate=Path(tmp)/'profile.json'
        store.write(candidate,profile)
        try:os.link(candidate,dst)
        except FileExistsError:
            other=load_profile(dst)
            if other['sources']!=identities:raise ValueError('Another acquisition already froze a different profile here')
            return other
    return profile

def estimate_session(session,profile,include_spectra=True):
    """Apply the frozen profile; camera, field coordinates and tape remain outside reconstruction."""
    if isinstance(profile,(str,Path)):profile=load_profile(profile)
    elif store.digest({k:v for k,v in profile.items() if k!='id'})!=profile['id']:raise ValueError('Parked range profile integrity check failed')
    data=session_spectra(session,require_all=False);out=extract(data,profile)
    out['profile_id']=profile['id']
    source={p['session'] for p in (profile['sources']['primary'],profile['sources']['check'],*profile['sources']['training'].values())}
    out['independent_of_training']=data['source']['session'] not in source
    for key,item in out['choices'].items():
        p=item['chosen'];offset=profile['offset_ft'][key]
        item['diagnostic_offset_corrected_ft']=p['apparent_ft']-offset if p is not None and offset is not None else None
        item['in_gate_estimate_ft']=item['diagnostic_offset_corrected_ft'] if item['diagnostic_offset_corrected_ft'] is not None and 0<=item['diagnostic_offset_corrected_ft']<=20 else None
    if include_spectra:
        x=np.asarray([v[np.isfinite(v[:,0])].mean(0) if np.isfinite(v[:,0]).any() else v[0] for v in data['power']])
        y=np.asarray(profile['empty_power']).mean(1);z=np.asarray(profile['check_power']).mean(1)
        out['spectra']=dict(if_hz=data['if_hz'].tolist(),raw_v2_hz=x.tolist(),empty_v2_hz=y.tolist(),signed_excess_v2_hz=(x-y).tolist(),
                            alternate_excess_v2_hz=(x-z).tolist(),blank_excess_v2_hz=(z-y).tolist())
    return out

def diagnostic_readout(result):
    """Explore reproducible paired peaks. This output never supplies a calibrated range."""
    rx=[[v for v in channel if v['split_repeat'] and v['alternate_repeat']] for channel in result['candidates']]
    pairs=[]
    for a in rx[0]:
        for b in rx[1]:
            delta=abs(a['apparent_ft']-b['apparent_ft'])
            if delta<=.5*result['range_cell_ft']:
                pairs.append(dict(apparent_ft=.5*(a['apparent_ft']+b['apparent_ft']),rx_ft=[a['apparent_ft'],b['apparent_ft']],
                                  rx_contrast_db=[a['contrast_db'],b['contrast_db']],gap_ft=delta,
                                  weaker_contrast_db=min(a['contrast_db'],b['contrast_db']),
                                  inside_raw_gate=a['inside_gate'] and b['inside_gate']))
    pairs.sort(key=lambda p:(-p['weaker_contrast_db'],p['gap_ft']))
    top=pairs[0] if pairs else None
    tie=bool(top and any(abs(v['weaker_contrast_db']-top['weaker_contrast_db'])<1e-9 and
                        abs(v['gap_ft']-top['gap_ft'])<1e-9 and abs(v['apparent_ft']-top['apparent_ft'])>.5*result['range_cell_ft'] for v in pairs[1:]))
    return dict(apparent_ft=top['apparent_ft'] if top and not tie else None,rx_ft=top['rx_ft'] if top and not tie else None,
                chosen=top if not tie else None,pairs=pairs,ambiguous=tie,calibrated=False)

EXPERIMENTAL_RULE=dict(version=1,selector='frozen dual-RX primary/alternate split-reproduced raw triangle peak',
    blank='both RX residual level and prominence must exceed measured bidirectional local blank variation',
    minimum_weaker_rx_contrast_db=3.,competition_db=3.,competition_separation_cells=.5,
    fit='one constant apparent-minus-tape offset from the two original raised training marks only',
    operational_gate_ft=[0.,20.],label='experimental parked range; same calibrated waveform and layout')

def _experimental_pair(result):
    d=diagnostic_readout(result)
    chosen=d['chosen']
    if chosen is None:return None,'Tied candidates' if d['ambiguous'] else 'No matching repeat-supported peak on both receivers'
    if any(abs(x['apparent_ft']-chosen['apparent_ft'])>.5*result['range_cell_ft'] and
           chosen['weaker_contrast_db']-x['weaker_contrast_db']<=3. for x in d['pairs'][1:]):
        return None,'Another separated peak pair is within 3 dB'
    if chosen['weaker_contrast_db']<=3.:return None,'Weaker receiver contrast is at most 3 dB'
    for channel,ft in zip(result['candidates'],chosen['rx_ft']):
        c=next(x for x in channel if x['apparent_ft']==ft)
        if (c['primary_excess_v2_hz']<=c['blank_level_limit_v2_hz'] or
                c['primary_prominence_v2_hz']<=c['blank_prominence_limit_v2_hz']):
            return None,'Receiver peak level or prominence is within measured empty variation'
    return chosen,None

def experimental_readout(result,profile):
    """Apply a two-mark descriptive offset, retaining every formal-model result."""
    if isinstance(profile,(str,Path)):profile=load_profile(profile)
    elif store.digest({k:v for k,v in profile.items() if k!='id'})!=profile['id']:
        raise ValueError('Parked range profile integrity check failed')
    if result.get('profile_id')!=profile['id']:raise ValueError('Measurement and training profile differ')
    return _experimental_readout(result,profile)

def _experimental_readout(result,profile):
    fit=[]
    for label,training in sorted(profile['training'].items()):
        chosen,error=_experimental_pair(training)
        if chosen:
            fit.append(dict(label=label,source=training['source']['session'],tape_ft=training['tape_ft'],
                            apparent_ft=chosen['apparent_ft']))
    offset=float(np.mean([v['apparent_ft']-v['tape_ft'] for v in fit])) if len(fit)==2 else None
    ident=store.digest(dict(definition=EXPERIMENTAL_RULE,profile_id=profile['id'],fit=fit))
    winner,why=_experimental_pair(result)
    diag=diagnostic_readout(result)
    est=winner['apparent_ft']-offset if offset is not None and winner else None
    outside=est is not None and not 0.<=est<=20.
    if why is None and offset is None:why='Both raised training marks must pass the experimental checks'
    if outside:why='Offset-corrected result is outside the 0–20 ft operating range'
    return dict(estimate_ft=est if not outside else None,unbounded_estimate_ft=est,apparent_ft=diag['apparent_ft'],
                rx_ft=diag['rx_ft'],offset_ft=offset,range_cell_ft=result['range_cell_ft'],fit_size=len(fit),
                out_of_range=outside,ambiguous=diag['ambiguous'] or why=='Another separated peak pair is within 3 dB',
                raw_edge=bool(diag['chosen'] and not diag['chosen']['inside_raw_gate']),reason=why,rule_id=ident,
                profile_id=profile['id'],fit=fit,experimental=True,formal=False)

if __name__=='__main__':
    import argparse
    cli=argparse.ArgumentParser(description='Replay a parked, stationary triangle range recording.')
    cli.add_argument('session',type=Path)
    cli.add_argument('profile',type=Path,help='parked-range.json or its containing directory')
    cli.add_argument('--output',type=Path,help='Save full per-receiver signed spectra, peaks and controls')
    args=cli.parse_args()
    result=estimate_session(args.session,args.profile,include_spectra=bool(args.output))
    result['diagnostic']=diagnostic_readout(result)
    result['experimental']=experimental_readout(result,args.profile)
    if args.output:store.write(args.output,result)
    print(json.dumps(store.jsonable(dict(profile_id=result['profile_id'],choices=result['choices'],diagnostic=result['diagnostic'],experimental=result['experimental'])),indent=2))
