"""One signed stationary-calibrated range profile per physical dual-IF acquisition."""
from collections import deque
from copy import deepcopy
from pathlib import Path
import time

import numpy as np
from . import parked_range as parked
from . import bearing
from . import paired_range
from .combined_bearing import CombinedBearing
from .cone_bearing import LiveConeBearing, decision
from .target_coordinates import from_polar
from . import store

class LiveRange:
    def __init__(self,profile,bearing_profile=None,*,combined_profile=None,cone_profile=None):
        if isinstance(profile,(str,Path)):
            saved=parked.load_profile(profile)
            snapshot=Path(profile).with_name('combined-bearing.json')
            if combined_profile is None and snapshot.is_file():
                combined_profile=snapshot
        else:
            saved=deepcopy(profile)
            if store.digest({k:v for k,v in saved.items() if k!='id'})!=saved.get('id'):
                raise ValueError('Parked range profile integrity check failed')
        self.profile=saved
        self.experimental_bearing=CombinedBearing(saved,combined_profile)
        self.cone_bearing=LiveConeBearing(saved,cone_profile)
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
        self.range_groups=deque(maxlen=paired_range.RULE['groups_per_visit'])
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
        self.range_groups.clear()
        self.epoch_window_count=0
        self.experimental_bearing.reset()
        self.cone_bearing.reset()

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
                    motion_validated=False,strict_estimate_ft=None,amplitude_model_estimate_ft=None,
                    display_range_ft=None,range_display_status='waiting',bearing_models={},
                    live_cone_decision=decision('waiting','Waiting for fresh receiver windows'),
                    range_consensus=paired_range.aggregate([],self.cell,sequence))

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
            return dict(self.last_frame,new_measurement=False,duplicate=True,experimental_bearing_updated=False,
                        experimental_wall_point=None,display_range_ft=None,range_display_status='unresolved',
                        bearing_models={},live_cone_decision=decision('no-range','Duplicate window'),
                        range_consensus=dict(self.last_frame['range_consensus'],updated=False))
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
                    paired=paired_range.observation(frame)
                    committed=self.epoch_window_count%paired_range.RULE['windows_per_group']==0
                    if committed:self.range_groups.append(paired)
                    consensus=paired_range.aggregate(self.range_groups,self.cell,sequence,committed)
                    frame['range_consensus']=consensus
                    if consensus['ready']:
                        frame['display_range_ft']=consensus['range_ft']
                        frame['range_display_status']='consensus' if consensus['range_ft'] is not None else 'unresolved'
                    elif paired['strong']:
                        frame.update(display_range_ft=paired['range_ft'],range_display_status='provisional')
                    else:
                        frame['range_display_status']='weak' if paired['range_ft'] is not None else 'unresolved'
                else:
                    frame['reason']=f'New dual IF spectrum · {len(self.group)}/4 consecutive usable windows'
        except (OSError,ValueError,IndexError,KeyError,TypeError,ArithmeticError) as exc:
            self.reset()
            frame['reason']=str(exc)
        try:
            frame.update(self.experimental_bearing.feed(frame))
            frame["experimental_wall_point"]=experimental_point(frame)
        except (OSError,ValueError,TypeError,KeyError,IndexError,ArithmeticError) as error:
            self.experimental_bearing.reset()
            frame.update(experimental_wall_point=None,experimental_bearing_reason=f"Prediction unavailable · {error}")
        try:
            models,pick=self.cone_bearing.feed(path,frame,self.experimental_bearing)
            frame.update(bearing_models=models,live_cone_decision=pick,cone_model_profile_id=self.cone_bearing.profile['id'])
        except (OSError,ValueError,TypeError,KeyError,IndexError,ArithmeticError) as error:
            self.cone_bearing.reset()
            radius=frame['range_consensus'].get('range_ft')
            frame.update(bearing_models={},live_cone_decision=decision('assumed-center' if radius is not None else 'no-range',
                f'Bearing comparison unavailable · {error}',sequence))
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


def experimental_point(frame):
    """A current cart-relative prediction, isolated from qualified bearing and map coordinates."""
    rx=frame.get("rx_valid",())
    if (not frame.get("new_measurement") or not frame.get("experimental_bearing_ready")
            or not frame.get("experimental_bearing_updated") or frame.get("duplicate")
            or frame.get("experimental_bearing_source_sequence")!=frame.get("capture_sequence")
            or frame.get("experimental_bearing_range_profile_id")!=frame.get("primary_profile_id")
            or not frame.get("experimental_bearing_profile_id") or len(rx)!=2 or not all(rx)
            or any(frame.get(k) for k in ("stale","target_stale","pose_stale","bearing_stale"))):
        return None
    r=frame.get("experimental_bearing_range_ft")
    latest=frame.get("estimate_ft")
    domain=frame.get("experimental_bearing_domain_ft",[14.,16.])
    if (domain is None or len(domain)!=2 or not np.isfinite(domain).all()
            or r is None or latest is None or not 0<r<=20 or not 0<latest<=20
            or not domain[0]<=r<=domain[1] or not domain[0]<=latest<=domain[1]):
        return None
    a=frame.get("experimental_bearing_deg")
    status="experimental"
    if a is None:
        if not frame.get("experimental_bearing_centroid_eligible"):return None
        a=frame.get("experimental_bearing_centroid_deg")
        status="tentative"
    sector=frame.get("experimental_bearing_sector_deg",[-20.,20.])
    if (a is None or not np.isfinite(a) or sector is None or len(sector)!=2 or not np.isfinite(sector).all()
            or not sector[0]-1.e-7<=a<=sector[1]+1.e-7):return None
    coords=from_polar(r,a)
    if not coords.get("bearing_supported"):return None
    span=frame.get("experimental_bearing_group_span_deg")
    if span is None or len(span)!=2 or not np.isfinite(span).all() or span[0]>span[1]:return None
    return dict(status=status,bearing_deg=float(a),forward_ft=coords["target_forward_ft"],right_ft=coords["target_right_ft"],
                range_ft=float(r),group_span_deg=list(span),in_family=frame.get("experimental_bearing_in_family"),
                range_domain_ft=list(domain),sector_deg=list(sector),qualified=False,
                median_deg=frame.get("experimental_bearing_median_deg"),
                at_sector_edge=bool(frame.get("experimental_bearing_centroid_endpoint")) if status=="tentative"
                    else min(abs(a-edge) for edge in sector)<1.e-6,
                source_sequence=frame["capture_sequence"],continuity_epoch=frame["continuity_epoch"],
                model_id=frame["experimental_bearing_profile_id"],range_profile_id=frame["primary_profile_id"],
                branch=frame.get("experimental_bearing_branch"),branch_id=frame.get("experimental_bearing_branch_id"),
                reason=frame.get("experimental_bearing_reason",""),registered=False)
