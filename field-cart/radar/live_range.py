"""One signed stationary-calibrated range profile per physical dual-IF acquisition."""
from collections import deque
from copy import deepcopy
from pathlib import Path
import time

import numpy as np
from . import parked_range as parked
from . import bearing
from .target_coordinates import from_polar
from . import store

class LiveRange:
    def __init__(self,profile,bearing_profile=None):
        if isinstance(profile,(str,Path)):
            saved=parked.load_profile(profile)
        else:
            saved=deepcopy(profile)
            if store.digest({k:v for k,v in saved.items() if k!='id'})!=saved.get('id'):
                raise ValueError('Parked range profile integrity check failed')
        self.profile=saved
        self.bearing_model=None
        self.bearing_note="Bearing calibration needed"
        if bearing_profile is not None:
            try:
                self.bearing_model=bearing.load_bearing(bearing_profile)
                self.bearing_note="Waiting for a qualified paired range"
            except (OSError,ValueError,KeyError,TypeError) as exc:
                self.bearing_note=f"Bearing calibration unavailable · {exc}"
        self.numeric=dict(saved,empty_power=np.asarray(saved['empty_power']),check_power=np.asarray(saved['check_power']))
        self.reference=self.numeric['empty_power'].mean(1)
        self.f=np.asarray(saved['if_hz'])
        cfg=saved['settings']['program']
        width=.85*cfg['duration_us']*1e-6
        slope=cfg['slope_hz_s']
        self.cell=parked.C/(2*slope*width*parked.FT)
        fit=parked._experimental_readout(dict(candidates=[[],[]],range_cell_ft=self.cell),saved)
        self.offset=fit['offset_ft']
        self.range_ft=np.linspace(0,20,201)
        self.freq_grid=(self.range_ft+(self.offset or 0.))*parked.FT*2*slope/parked.C
        self.floor=self._display_grid(self.reference)
        self.group=deque(maxlen=4)
        self.session=None
        self.epoch=None
        self.last_sequence=None
        self.last_frame=None
        self.last_path=None
        self.closed_epochs=set()
        self.epoch_window_count=0

    def _display_grid(self,spectra):
        return np.stack([np.interp(self.freq_grid,self.f,row,left=np.nan,right=np.nan) for row in spectra])

    def reset(self):
        """Discard the current rolling estimate at an explicit pause or loss of continuity."""
        self.group.clear()
        self.epoch_window_count=0

    def _blank(self,path,sequence,epoch):
        return dict(range_ft=self.range_ft.copy(),signed_excess=np.full((2,len(self.range_ft)),np.nan),
                    empty_power=self.floor.copy(),raw_power=np.full((2,len(self.range_ft)),np.nan),
                    rx_valid=[False,False],estimate_ft=None,reason='Waiting for four consecutive usable windows',
                    windows_used=0,newest_window=str(path),capture_sequence=sequence,continuity_epoch=epoch,
                    new_measurement=False,group_folders=[],overlaps_previous_fit=False,
                    primary_profile_id=self.profile['id'],range_cell_ft=self.cell,offset_ft=self.offset,
                    axis_kind='corrected experimental range' if self.offset is not None else 'apparent range',
                    heatmap_source='newest window only',bearing_supported=False,field_pose_supported=False,
                    target_forward_ft=None,target_right_ft=None,target_bearing_deg=None,bearing_interval_deg=None,
                    bearing_signature=None,bearing_profile_id=None,bearing_reason=self.bearing_note,
                    motion_validated=False,strict_estimate_ft=None,amplitude_model_estimate_ft=None)

    def feed(self,folder,*,sequence=None,epoch=None):
        """Read a committed triangle record once. Returned PSD rows use fixed linear V²/Hz."""
        started=time.perf_counter()
        path=Path(folder).resolve()
        root=path.parent.parent
        try:
            w=store.read(path/'waveform.json',{})
        except (ValueError,OSError) as exc:
            self.reset()
            frame=self._blank(path,None,None)
            frame['reason']=f'Unreadable committed waveform metadata: {exc}'
            return frame
        override=sequence is not None or epoch is not None
        if w.get('live_range') is True and (override or 'capture_sequence' not in w or 'continuity_epoch' not in w):
            self.reset()
            frame=self._blank(path,None,None)
            frame['reason']='Live scope data requires its own recorded sequence and continuity epoch'
            return frame
        try:
            sequence=int(sequence if sequence is not None else (w.get('capture_sequence',w.get('repeat',0)) or 0))
        except (TypeError,ValueError,OverflowError):
            self.reset()
            frame=self._blank(path,None,None)
            frame['reason']='Invalid committed capture sequence'
            return frame
        epoch=epoch if epoch is not None else w.get('continuity_epoch',0)
        if self.last_path==path and self.last_frame is not None and epoch==self.epoch:
            return dict(self.last_frame,new_measurement=False,duplicate=True)
        frame=self._blank(path,sequence,epoch)
        frame['replay_sequence_override']=override
        if root==self.session and (epoch in self.closed_epochs or (
                epoch==self.epoch and self.last_sequence is not None and sequence and sequence<=self.last_sequence)):
            frame['reason']='Duplicate or out-of-order physical window'
            return frame
        changed=root!=self.session or self.epoch!=epoch
        if root!=self.session:self.closed_epochs.clear()
        elif self.epoch!=epoch:self.closed_epochs.add(self.epoch)
        gap=not changed and self.last_sequence is not None and sequence!=self.last_sequence+1
        if changed or gap:self.reset()
        self.session=root;self.epoch=epoch
        self.last_sequence=sequence if sequence else None
        frame.update(sequence_gap=gap,continuity_reset=changed or gap,
                     scene_stationary_asserted=w.get('scene_stationary') is True)
        try:
            if w.get('condition')!='triangle318' or w.get('status')!='complete' or sequence<1:
                raise ValueError('Missing complete triangle waveform or capture sequence')
            data=parked.session_spectra(root,require_all=False,window_only=path)
            if data['key']!=self.profile['settings']:
                raise ValueError('Recorded scope or triangle readback differs from the frozen profile')
            measured=data['power'][:,0,:]
            raw=self._display_grid(measured)
            good=np.isfinite(measured).all(axis=1)
            frame.update(new_measurement=bool(good.any()),raw_power=raw,signed_excess=raw-self.floor,
                         rx_valid=good.tolist(),clip_counts=data['clip_counts'],
                         waveform_program=data['key']['program'],actual_sample_rate_hz=data['key']['sample_rate_hz'])
            if not good.all():
                self.reset()
                frame['reason']='Clipped or incomplete receiver window; consecutive fit restarted'
            else:
                self.group.append((str(path),measured))
                self.epoch_window_count+=1
                frame.update(windows_used=len(self.group),group_folders=[r[0] for r in self.group],
                             overlaps_previous_fit=self.epoch_window_count>4)
                if len(self.group)==4:
                    ctx=dict(data,power=np.stack([v for _,v in self.group],axis=1),
                             valid_repeats=[[1,2,3,4],[1,2,3,4]])
                    fit=parked.extract(ctx,self.numeric)
                    view=parked._experimental_readout(fit,self.numeric)
                    frame.update(estimate_ft=view['estimate_ft'],reason=view['reason'] or 'Experimental paired triangle range',
                                 experimental=view,diagnostic=parked.diagnostic_readout(fit),
                                 candidates=fit['candidates'],model_choices=fit['choices'])
                    for model,field in (('strict','strict_estimate_ft'),('amplitude','amplitude_model_estimate_ft')):
                        chosen=fit['choices'][model]['chosen'];offset=self.profile['offset_ft'][model]
                        if chosen and offset is not None:
                            est=chosen['apparent_ft']-offset
                            if 0<=est<=20:frame[field]=est
                    if frame["estimate_ft"] is not None:
                        self._locate(frame,ctx["power"],root)
                else:
                    frame['reason']=f'New dual IF spectrum · {len(self.group)}/4 consecutive usable windows'
        except (OSError,ValueError,IndexError,KeyError,TypeError,ArithmeticError) as exc:
            self.reset()
            frame['reason']=str(exc)
        frame['processing_s']=time.perf_counter()-started
        self.last_frame=frame
        self.last_path=path
        return frame

    def _locate(self,frame,powers,root):
        """Estimate the side using the same four dual-channel windows as this range."""
        try:
            sig=bearing.measure_signature(powers,self.numeric,frame,window_ids=frame["group_folders"],
                                          session_id=root.name)
            frame["bearing_signature"]=sig
            if not sig["valid"]:
                frame["bearing_reason"]=sig["reason"]
                return
            if self.bearing_model is None:return
            angle=bearing.estimate_bearing(sig,self.bearing_model)
            frame.update(bearing_reason=angle["reason"],bearing_profile_id=angle["model_id"])
            if angle["valid"]:
                coords=from_polar(frame["estimate_ft"],angle["bearing_deg"])
                if coords and coords.get("bearing_supported"):
                    for key in ("target_forward_ft","target_right_ft","target_bearing_deg"):
                        frame[key]=coords[key]
                    frame.update(bearing_supported=True,bearing_interval_deg=angle["interval_deg"])
        except (ValueError,KeyError,TypeError,ArithmeticError) as exc:
            frame["bearing_reason"]=f"Bearing unavailable · {exc}"
