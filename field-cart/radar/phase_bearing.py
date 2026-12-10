"""One-way receive-path phase interferometry from a stationary cart's two signed triangle IFs."""
from collections import deque
from copy import deepcopy
from functools import lru_cache
import math
from pathlib import Path

import numpy as np

from . import analog, paired_range, store
from ._phase_bearing_profile import ASSETS, RULE
from ._short_phase_reference import REFERENCE as SHORT_REFERENCE
from .parked_range import C, FT


def _payload_id(obj):
    return store.digest({k:v for k,v in obj.items() if k!='id'})


@lru_cache(maxsize=1)
def _bundle():
    if _payload_id(RULE)!=RULE['id'] or _payload_id(ASSETS)!=ASSETS['id'] or ASSETS['rule_id']!=RULE['id']:
        raise ValueError('Frozen phase reference failed its integrity check')
    profile=dict(schema='cart-physical-phase-v1',rule=RULE,assets=ASSETS)
    profile['id']=store.digest(profile)
    return profile


def bundled_profile():
    """Return an independent, portable snapshot with all matched reference coefficients."""
    return deepcopy(_bundle())


def load_profile(source=None):
    if source is None:
        return bundled_profile()
    obj=source if isinstance(source,dict) else store.read(Path(source))
    if (obj.get('id')!=_bundle()['id'] or _payload_id(obj)!=obj['id']
            or obj.get('schema')!='cart-physical-phase-v1'):
        raise ValueError('Unknown or damaged phase-bearing calibration')
    return deepcopy(obj)


def load_short_reference(obj):
    """Load the optional portable empty reference attached to a short-range cone snapshot."""
    if (not isinstance(obj,dict) or obj.get('id')!=SHORT_REFERENCE['id'] or _payload_id(obj)!=obj['id']
            or obj.get('legacy_assets_id')!=ASSETS['id'] or obj.get('range_profile_id')!=ASSETS['range_profile_id']):
        raise ValueError('Unknown or damaged short-range phase reference')
    return deepcopy(obj)


def short_reference():
    return load_short_reference(SHORT_REFERENCE)


def _zscore(x):
    x=x-x.mean(axis=-1,keepdims=True)
    return x/np.maximum(x.std(axis=-1,keepdims=True),1e-20)


def _circular(x,axis=None):
    return np.angle(np.mean(np.exp(1j*np.deg2rad(x)),axis=axis),deg=True)


@lru_cache(maxsize=1)
def _timing_constants():
    fs=ASSETS['clock_hz']
    n=ASSETS['record_samples']
    bins=ASSETS['bins']
    # Evaluate the original fourth-order Butterworth SOS transfer functions on a
    # zero-padded FFT grid. Its spare tail exceeds 12 ms at 10 MSa/s, over 25
    # time constants of the slowest filter. Steady-state input extension and
    # forward/reverse passes preserve the calibrated zero-phase alignment.
    nfft=1<<(n+2*27+int(.01*fs)-1).bit_length()
    h=[]
    z=np.exp(-2j*np.pi*np.arange(nfft//2+1)/nfft)
    for sections in ASSETS['sos']:
        response=np.ones(z.shape,complex)
        for b0,b1,b2,a0,a1,a2 in sections:
            response*=(b0+z*(b1+z*b2))/(a0+z*(a1+z*a2))
        h.append(response)
    t=np.arange(n)/fs
    indices=np.floor(t/ASSETS['period_s']*bins).astype(np.intp)%bins
    quads=[]
    for start,end in ((.001,.009),(.011,.019),(.021,.029),(.031,.039)):
        s=slice(int(start*fs),int(end*fs))
        i=indices[s]
        quads.append((s,i,np.bincount(i,minlength=bins)))
    w=np.exp(-.5*(np.arange(-8,9)/2.)**2)
    kernel=np.zeros(bins)
    kernel[np.arange(-8,9)%bins]=w/w.sum()
    return nfft,h,quads,np.fft.rfft(kernel)


def _fold(x,quads):
    return np.asarray([[np.bincount(indices,weights=ch[s],minlength=ASSETS['bins'])/count
                        for ch in x] for s,indices,count in quads])


def _align(template,obs):
    ref=np.conj(np.fft.rfft(template))
    cc=np.fft.irfft(np.mean(ref[None,:,:]*np.fft.rfft(obs),axis=1),axis=-1)/ASSETS['bins']
    first=cc[:2].mean(axis=0)
    second=cc[2:].mean(axis=0)
    pos=int(np.argmax(first))
    half=ASSETS['bins']//2
    delta=(pos-int(np.argmax(second))+half)%(half*2)-half
    good=(second[pos]>.4 and second[pos]-second[(pos+half)%(half*2)]>.25
          and abs(delta)/ASSETS['bins']<.04)
    return pos,good


def _shift(waves):
    nfft,responses,quads,gaussian=_timing_constants()
    pad=27
    x=np.asarray(waves,dtype=np.float64)
    ext=np.concatenate((2*x[:,:1]-x[:,pad:0:-1],x,2*x[:,-1:]-x[:,-2:-pad-2:-1]),axis=1)
    size=ext.shape[1]
    spectrum=np.fft.rfft(ext-ext[:,:1],nfft)
    folded=[]
    for i,h in enumerate(responses):
        forward=np.fft.irfft(spectrum*h,nfft)[:,:size]
        rev=forward[:,::-1]
        filtered=np.fft.irfft(np.fft.rfft(rev-rev[:,:1],nfft)*h,nfft)[:,:size][:,::-1][:,pad:-pad]
        if i<2:
            power=np.log(np.maximum(_fold(filtered**2,quads),1e-24))
            folded.append(_zscore(np.fft.irfft(np.fft.rfft(power)*gaussian)))
        else:
            low=_zscore(_fold(filtered,quads))
    broad,_=_align(np.asarray(ASSETS['template_envelope']),np.concatenate(folded,axis=1))
    signed,valid=_align(np.asarray(ASSETS['template_low']),low)
    shift=signed+ASSETS['low_offset']
    bins=ASSETS['bins']
    delta=(shift-broad+bins//2)%bins-bins//2
    error_us=abs(delta)*ASSETS['period_s']*1e6/bins
    return shift if valid and error_us<ASSETS['time_tolerance_us'] else None


def _legs(waves,shift,hz):
    fs=ASSETS['clock_hz']
    period=ASSETS['period_s']
    n=round(period*.5*.64*fs)
    t=np.arange(n)
    hann=np.hanning(n)
    basis=2*hann*np.exp(-2j*np.pi*hz*t/fs)/hann.sum()
    out=[]
    for leg in (0.,.5):
        phase=(shift+ASSETS['timing_origin'])/ASSETS['bins']+leg+.09
        starts=np.rint((np.arange(-1,63)+phase)*period*fs).astype(int)
        starts=starts[(starts>=.001*fs)&(starts+n<waves.shape[1]-.001*fs)]
        y=waves[:,starts[:,None]+t].astype(float)
        # The target-frequency basis is common to both simultaneous receivers.
        coeff=np.einsum('ijk,k->ij',y-y.mean(-1,keepdims=True),basis,optimize=False)
        out.append(np.mean(coeff[0]*coeff[1].conj()))
    return out


def _inverse(phi,rule):
    k=rule['spatial_electrical_deg']*rule['sign']
    angles=[]
    for wrap in range(-3,4):
        sine=(phi-rule['offset_deg']+360*wrap)/k
        if abs(sine)<=1:
            angle=math.degrees(math.asin(sine))
            if rule['bearing_domain_deg'][0]<=angle<=rule['bearing_domain_deg'][1]:
                angles.append(angle)
    return angles


class PhaseBearing:
    """Process four disjoint four-window groups per phase position, independently of angular gain."""

    def __init__(self,range_profile,source=None,*,short_reference=None):
        self.profile=load_profile(source)
        self.short=load_short_reference(short_reference) if short_reference is not None else None
        self.rule=self.profile['rule']
        self.available=(range_profile.get('id')==ASSETS['range_profile_id'] and
                        _payload_id(range_profile)==ASSETS['range_profile_id'] and
                        store.digest(range_profile.get('settings'))==ASSETS['settings_hash'])
        self.slope=range_profile.get('settings',{}).get('program',{}).get('slope_hz_s')
        self.reset()

    def reset(self):
        self.key=None
        self.last_sequence=None
        self.windows=deque(maxlen=4)
        self.groups=deque(maxlen=4)

    def blank(self,reason='Waiting for 16 consecutive triangle windows'):
        out=dict(phase_bearing_ready=False,phase_bearing_updated=False,phase_bearing_deg=None,
            phase_bearing_range_ft=None,phase_forward_ft=None,phase_right_ft=None,phase_bearing_reason=reason,
            phase_bearing_groups=[],phase_wall_point=None,phase_bearing_profile_id=self.rule['id'],
            phase_bearing_snapshot_id=self.profile['id'],phase_bearing_asset_id=ASSETS['id'],
            phase_bearing_domain_ft=self.rule['radius_gate_ft'],phase_bearing_sector_deg=self.rule['bearing_domain_deg'])
        if self.short is not None:
            out.update(short_phase_groups=[],short_phase_source_sequence=None,short_phase_reference_id=self.short['id'])
        return out

    def _group(self,frame):
        obs=paired_range.observation(frame)
        r=frame.get('estimate_ft')
        row=dict(end=frame['capture_sequence'],range_ft=r,paired_strong=obs['strong'],paired_contrast_db=obs['paired_contrast_db'],
                 aligned=sum(s is not None for _,s in self.windows),phase_deg=None,if_hz=None,angle_deg=None)
        lo,hi=self.rule['radius_gate_ft']
        if not obs['strong']:return dict(row,reason=obs['reason'])
        middle=lo<=r<=hi
        reference=ASSETS
        if not middle:
            if self.short is None or not self.short['group_radius_ft'][0]<=r<=self.short['group_radius_ft'][1]:
                return dict(row,reason='Paired range is outside phase calibration')
            reference=self.short
        if row['aligned']<3:return dict(row,reason='Fewer than three aligned triangle windows')
        hz=frame['experimental']['apparent_ft']*2*self.slope*FT/C
        idx=round(hz/reference['if_step_hz'])
        index=idx-reference['first_if_bin']
        if abs(hz-idx*reference['if_step_hz'])>.0001 or not 0<=index<len(reference['empty_leg_means']):
            return dict(row,reason='No matched empty reference at the measured IF')
        cross=np.array([_legs(w,s,hz) for w,s in self.windows if s is not None])
        refs=np.asarray(reference['empty_leg_means'][index]).mean(axis=0)
        halves=_circular(np.angle(cross-(refs[:,0]+1j*refs[:,1]),deg=True),axis=0)
        phi=float(_circular([halves[0],-halves[1]]))
        row.update(if_hz=hz,phase_deg=phi,half_deg=halves.tolist())
        if not middle:
            return dict(row,reason='Measured electrical phase at the paired short-range IF')
        matches=_inverse(phi,self.rule)
        row.update(angle_deg=matches[0] if len(matches)==1 else None,
                   reason='Unique calibrated phase angle' if len(matches)==1 else 'No unique wrapped angle in calibrated sector')
        return row

    def _score(self,frame):
        rows=list(self.groups)
        out=self.blank()
        out.update(phase_bearing_groups=rows,phase_bearing_ready=True,phase_bearing_updated=True,
                   phase_bearing_source_sequence=frame['capture_sequence'])
        consensus=frame.get('range_consensus') or {}
        r=consensus.get('range_ft')
        if (not consensus.get('ready') or not consensus.get('updated') or
                consensus.get('source_sequence')!=frame['capture_sequence'] or
                [g.get('end_sequence') for g in consensus.get('groups',[])]!=[g['end'] for g in rows] or r is None):
            out['phase_bearing_reason']='No matching 16-window paired range consensus'
            return out
        if (self.short is not None and consensus.get('rule_id')==paired_range.RULE_ID and
                self.short['visit_radius_ft'][0]<=r<=self.short['visit_radius_ft'][1]):
            out.update(short_phase_groups=rows,short_phase_source_sequence=frame['capture_sequence'])
        lo,hi=self.rule['radius_gate_ft']
        if not math.isfinite(r) or not lo<=r<=hi:
            out['phase_bearing_reason']='Measured range is outside the phase calibration'
            return out
        angles=[g['angle_deg'] for g in rows if g['angle_deg'] is not None]
        if len(angles)<3:
            out['phase_bearing_reason']='Fewer than three groups have an aligned unique phase bearing'
            return out
        a=float(np.median(angles))
        if min(angles)<-5 and max(angles)>5 or sum(abs(v-a)<=5 for v in angles)<3:
            out['phase_bearing_reason']='Independent phase bearings disagree'
            return out
        forward=r*math.cos(math.radians(a))
        right=r*math.sin(math.radians(a))
        reason='Three or more independent phase bearings agree within 5 degrees'
        point=dict(status='experimental',bearing_deg=a,range_ft=r,forward_ft=forward,right_ft=right,
            group_span_deg=[min(angles),max(angles)],in_family=len(angles),source_sequence=frame['capture_sequence'],
            continuity_epoch=frame.get('continuity_epoch'),range_domain_ft=[lo,hi],sector_deg=self.rule['bearing_domain_deg'],
            model_id=self.rule['id'],snapshot_id=self.profile['id'],range_profile_id=ASSETS['range_profile_id'],
            qualified=False,registered=False,reason=reason)
        out.update(phase_wall_point=point,phase_bearing_deg=a,phase_bearing_range_ft=r,
                   phase_forward_ft=forward,phase_right_ft=right,phase_bearing_reason=reason)
        return out

    def observe(self,path,frame):
        if not self.available or frame.get('primary_profile_id')!=ASSETS['range_profile_id']:
            self.reset()
            return self.blank('No matched phase reference for this range calibration')
        seq=frame.get('capture_sequence')
        key=(Path(path).parent.parent,frame.get('continuity_epoch'))
        if frame.get('duplicate') or (self.key==key and isinstance(seq,int)
                                      and self.last_sequence is not None and seq<=self.last_sequence):
            return self.blank('Duplicate or out-of-order window')
        if (not frame.get('new_measurement') or frame.get('rx_valid')!=[True,True] or
                not isinstance(seq,int) or seq<1 or any(frame.get(k) for k in ('stale','target_stale','bearing_stale'))):
            self.reset()
            return self.blank('Waiting for consecutive valid receiver records')
        if self.key!=key or frame.get('continuity_reset') or seq!=self.last_sequence+1:
            self.reset()
        self.key=key
        self.last_sequence=seq
        try:
            _,waves,codes=analog.traces(path)
            if waves.shape!=(2,ASSETS['record_samples']) or np.any((codes==0)|(codes==255)):
                raise ValueError('Incomplete or clipped signed receivers')
            self.windows.append((waves,_shift(waves)))
            if (frame.get('range_consensus') or {}).get('updated'):
                if len(self.windows)==4:
                    self.groups.append(self._group(frame))
                else:
                    self.groups.clear()
                self.windows.clear()
                if len(self.groups)==4:return self._score(frame)
        except (OSError,ValueError,KeyError,TypeError,ArithmeticError) as exc:
            self.reset()
            return self.blank(f'Phase observation unavailable: {exc}')
        return self.blank()
