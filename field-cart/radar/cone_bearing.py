"""Cart-relative live bearing selection from one common measured range."""
from copy import deepcopy
import math

from . import amplitude_bearing, phase_bearing, store
from .target_coordinates import diagnostic_position

TOLERANCE_DEG = 7.
LOCAL = dict(gain_db=[17.688876427019313,24.601371074840554,27.49636605281134],
             bearing_deg=[-15.945395900922854,0.,15.945395900922854],
             measured_radius_ft=[13.348089352127673,14.555254825572835],
             calibration_visits=['middle-02-left','middle-01-center','middle-03-right'])


def bundled_profile():
    data=dict(schema=1,policy='phase-side-array-v1',tolerance_deg=TOLERANCE_DEG,
              phase=phase_bearing.bundled_profile(),amplitude=amplitude_bearing.load_profile(),local=deepcopy(LOCAL))
    return dict(data,id=store.digest(data))


def checked(data):
    if (not isinstance(data,dict) or data.get('id')!=store.digest({k:v for k,v in data.items() if k!='id'})
            or data.get('policy')!='phase-side-array-v1' or data.get('tolerance_deg')!=TOLERANCE_DEG
            or data.get('local')!=LOCAL):
        raise ValueError('The cone calibration does not match its recorded policy')
    return data


def position(r,a,**metadata):
    rad=math.radians(a)
    return dict(range_ft=r,bearing_deg=a,forward_ft=r*math.cos(rad),right_ft=r*math.sin(rad),**metadata)


def local_estimate(global_amp,radius,rule):
    gain=global_amp.get('gain_db')
    lo,hi=rule['measured_radius_ft']
    if gain is not None and lo<=radius<=hi:
        xs,ys=rule['gain_db'],rule['bearing_deg']
        for i in (0,1):
            if xs[i]<=gain<=xs[i+1]:
                a=ys[i]+(gain-xs[i])/(xs[i+1]-xs[i])*(ys[i+1]-ys[i])
                return position(radius,a,status='diagnostic',reason='Local interpolation at the 14 ft marks')
    return dict(status='unavailable',reason='Outside the measured 14 ft power-ratio calibration')


def decision(state,reason,seq=None,point=None):
    return dict(state=state,source_sequence=seq,reason=reason,point=point)


class LiveConeBearing:
    def __init__(self,range_profile,profile=None):
        self.profile=checked(profile) if profile is not None else bundled_profile()
        self.phase=phase_bearing.PhaseBearing(range_profile,source=self.profile['phase'])
        self.reset()

    def reset(self):
        self.phase.reset()
        self.last=None

    def choose(self,models,radius,seq,rule,groups):
        """First classify side from phase. Only the array supplies off-axis magnitude."""
        phase=models['phase'].get('bearing_deg')
        array=models['array']
        array_angle=array.get('bearing_deg') if array['status']=='estimate' else None
        if phase is None:
            return decision('assumed-center','Phase side unresolved',seq)
        side=1 if phase>0 else -1
        if abs(phase)<=TOLERANCE_DEG:
            # At 14 ft, a real left target and true center both measured about 3° left.
            # Use the nearest surveyed power-ratio anchor only inside its measured domain.
            local=self.profile['local']
            gain=models['amplitude'].get('gain_db')
            lo,hi=local['measured_radius_ft']
            left,center,right=local['gain_db']
            local_side=None
            if gain is not None and lo<=radius<=hi and left<=gain<=right:
                local_side=-1 if gain<(left+center)/2 else 1 if gain>(right+center)/2 else 0
            if local_side==0 or (local_side is None and array_angle is not None and abs(array_angle)<=TOLERANCE_DEG):
                reason='Near center: phase and receiver response agree'
                return decision('resolved',reason,seq,position(radius,0.,status='near-center',reason=reason,
                                phase_bearing_deg=phase,center_band_deg=TOLERANCE_DEG))
            if (local_side!=side or phase==0 or array_angle is None
                    or array_angle*side<=TOLERANCE_DEG):
                return decision('assumed-center','Small phase offset; side unconfirmed',seq)
        if array_angle is not None and array_angle*side>0:
            angle,reason=array_angle,'Phase side, calibrated array angle'
        else:
            from .phase_side_array import array_on_side
            conditioned=array_on_side(rule,groups,radius,side)
            angle=conditioned.get('bearing_deg')
            if angle is None or angle*side<=0:
                name='right' if side>0 else 'left'
                return decision('assumed-center',f'Phase favors {name}; array angle unresolved',seq)
            reason='Phase side, array fitted on that side'
        return decision('resolved',reason,seq,position(radius,angle,status='estimate',reason=reason))

    def feed(self,path,frame,array_engine):
        groups=list(array_engine.groups)
        phase=self.phase.observe(path,frame)
        seq=frame['capture_sequence']
        consensus=frame.get('range_consensus') or {}
        radius=consensus.get('range_ft')
        if not frame.get('new_measurement') or not all(frame.get('rx_valid',[])):
            self.reset()
        if radius is None or not consensus.get('ready'):
            self.last=None
            state='no-range' if consensus.get('ready') else 'waiting'
            return {},decision(state,consensus.get('reason','Waiting for receiver groups'),seq)
        if not consensus.get('updated'):
            if self.last and 0<seq-self.last[1]['source_sequence']<4:
                return self.last
            return {},decision('waiting','Waiting for the next receiver update',seq)
        primary=frame.get('experimental_wall_point')
        diag=diagnostic_position(frame) if not primary else None
        array=dict(primary or diag or {},status='estimate' if primary else 'diagnostic' if diag else 'unavailable',
                   reason=frame.get('experimental_bearing_reason') or 'No array bearing')
        phase_point=phase.get('phase_wall_point')
        ph=dict(phase_point or {},status='estimate' if phase_point else 'unavailable',reason=phase['phase_bearing_reason'])
        amp=amplitude_bearing.amplitude_estimate(list(groups),radius,frame['primary_profile_id'],self.profile['amplitude'])
        amp['status']='diagnostic' if amp.get('bearing_deg') is not None else 'unavailable'
        models=dict(array=array,phase=ph,amplitude=amp,local_amplitude=local_estimate(amp,radius,self.profile['local']))
        for value in models.values():value.update(source_sequence=seq)
        self.last=(models,self.choose(models,radius,seq,array_engine.rule,groups))
        return self.last
