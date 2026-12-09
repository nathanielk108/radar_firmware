"""Presentation of independent gyro updates, registered maps and unjoined IF."""
from pathlib import Path
import math

import numpy as np

from .analog import traces
from .imaging import C, Waveform
from .range_limit import OPERATING_RANGE_M
from . import store


def field_position(heading,motion):
    """Use an independently anchored translation or an operator-surveyed pivot."""
    if not heading or not heading.get("valid") or not heading.get("field_anchored"):
        return None
    angle=heading.get("field_heading_right_deg")
    if angle is None or not np.isfinite(angle) or heading.get("yaw_sigma_deg",np.inf)>5.:
        return None
    if heading.get("position_available") and heading.get("position_sigma_m",np.inf)<=.25:
        xy=np.asarray(heading.get("midpoint_m",[]),float)[:2]
        if xy.shape==(2,) and np.isfinite(xy).all():
            return xy
    if not motion or not motion.get("anchor_confirmed") or motion.get("mode") not in ("fixed","stepped"):
        return None
    pivot=np.asarray(motion["pivot_xy_m"],float)
    start=np.asarray(motion["start_xy_m"],float)
    delta=math.radians(angle+float(motion["heading_deg"]))
    c,s=math.cos(delta),math.sin(delta)
    return pivot+np.array([[c,s],[-s,c]])@(start-pivot)


def heading_presentation(snapshot,heading,motion=None):
    """A redraw changes only the viewing transform. Never mutate radar returns."""
    if snapshot is None or not heading:
        return snapshot
    result=dict(snapshot,heading_state=heading)
    position=field_position(heading,motion)
    if not np.isfinite(snapshot["power"]).any():
        return result
    if position is None:
        result["forward"]=np.full_like(snapshot["forward"],np.nan)
        return result
    result["view_midpoint_m"]=position
    h=math.radians(heading["field_heading_right_deg"])
    rr,bb=np.meshgrid(snapshot["range_m"],np.deg2rad(snapshot["bearing_deg"]),indexing="ij")
    x,y=snapshot["x_m"],snapshot["y_m"]
    ix=np.rint((position[0]+rr*np.sin(bb+h)-x[0])/(x[1]-x[0])).astype(int)
    iy=np.rint((position[1]+rr*np.cos(bb+h)-y[0])/(y[1]-y[0])).astype(int)
    covered=(ix>=0)&(iy>=0)&(ix<len(x))&(iy<len(y))&(rr<=OPERATING_RANGE_M)
    # Pixel rounding can select a cell just beyond the current radial limit.
    ii,jj=np.clip(ix,0,len(x)-1),np.clip(iy,0,len(y)-1)
    covered &= np.hypot(x[ii]-position[0],y[jj]-position[1])<=OPERATING_RANGE_M
    result["forward"]=np.full(rr.shape,np.nan)
    result["forward"][covered]=snapshot["power"][iy[covered],ix[covered]]
    return result


def window_spectrum(path,meta):
    """Both mixers' measured IF power, in frequency units without a ramp join."""
    if not meta.get("triggered") or meta.get("status") not in ("raw only","complete"):
        raise ValueError("Fresh simultaneous IF window unavailable.")
    _,v,codes=traces(Path(path),meta)
    dt=float(meta["analog_channels"][0]["preamble"][4])
    if dt<=0 or dt>1.00001/4e6:
        raise ValueError("IF window is below 4 MSa/s.")
    width=min(int(round(.00032/dt)),v.shape[-1])
    if width<128:
        raise ValueError("Too few signed IF samples.")
    window=np.hanning(width)
    nfft=1<<(width*4-1).bit_length()
    freq=np.fft.rfftfreq(nfft,dt)
    path=Path(path)
    board=meta.get("waveform",{})
    if not board and path.parent.name=="windows":
        board=store.read(path.parent.parent/"session.json",{})
    nominal_cutoff=None
    try:
        wave=Waveform.from_meta(board)
        if wave.step_hz>0 and wave.step_rate_hz>0 and np.isfinite(wave.step_hz*wave.step_rate_hz):
            nominal_cutoff=2*OPERATING_RANGE_M*wave.step_hz*wave.step_rate_hz/C
    except (KeyError,TypeError,ValueError):
        pass
    ceiling=100000. if nominal_cutoff is None else min(nominal_cutoff,freq[-1])
    use=(freq>0)&(freq<=ceiling)
    if use.sum()<2:
        raise ValueError("Too few frequency samples for the operating range.")
    pieces=np.lib.stride_tricks.sliding_window_view(v,width,axis=-1)[:,::width//2]
    # Equally spaced windows cap preview cost without favouring high returns.
    if pieces.shape[1]>64:
        pieces=pieces[:,np.linspace(0,pieces.shape[1]-1,64,dtype=int)]
    z=np.fft.rfft((pieces-pieces.mean(axis=-1,keepdims=True))*window,n=nfft,axis=-1)[...,use]
    power=(abs(z)**2).mean(axis=1)*(2/window.sum())**2
    clips=np.sum((codes<=1)|(codes>=255),axis=1)
    return dict(if_khz=freq[use]/1000.,if_power=power,if_valid_rx=(clips==0).tolist(),
                if_rail_codes=clips.tolist(),if_sample_rate_hz=1/dt,
                if_window_s=v.shape[-1]*dt,if_source=str(path),
                if_scope_bounds=meta.get("last_sample_host_bounds_s"),if_registered=False,
                if_cutoff_khz=None if nominal_cutoff is None else nominal_cutoff/1000.)


def attach_evidence(previous,evidence):
    if previous is None:
        x,y=np.arange(-6.,6.01,.08),np.arange(-1.,OPERATING_RANGE_M+.001,.08)
        unknown=np.full((len(y),len(x)),np.nan)
        r,b=np.linspace(0,OPERATING_RANGE_M,101),np.arange(-60.,61.)
        previous=dict(x_m=x,y_m=y,power=unknown,raw=unknown,latest=unknown,
            coverage=np.zeros_like(unknown),age_s=unknown,ambiguous=np.zeros(unknown.shape,bool),
            threshold=unknown,latest_threshold=unknown,range_m=r,bearing_deg=b,
            forward=np.full((len(r),len(b)),np.nan),range_power=np.full((2,len(r)),np.nan),
            raw_range_power=np.full((2,len(r)),np.nan),track=np.empty((0,14)),pixel_m=.08,
            nominal_resolution_m=None,measured_width_m=None,chirps=0)
    return dict(previous,**evidence,operating_range_m=OPERATING_RANGE_M,peak_comparison=None,novel_range_candidates=[[],[]],
                mode="Paired IF spectrum · individual chirps unregistered",window_only=True)
