"""Live triangle range presentation. History contains radar updates on a time axis."""
from collections import deque
import math
import time
import tkinter as tk
from tkinter import ttk

import numpy as np
from PIL import Image, ImageDraw, ImageTk

from .display import font
from .units import length
from .target_coordinates import frame_coordinates,coordinate_text,angle_text,diagnostic_position
from .cone_view import render_cone


BG = "#0d202a"
PANEL = "#152d39"
INK = "#eff5f3"
DIM = "#a9bdc3"
GRID = "#324c58"
RIGHT = "#7cdbca"
LEFT = "#e9ad80"
MARK = "#ffdf8b"
MISSING = "#928895"
# After three missed one-second window updates, retire the live readout.
DISPLAY_FRESHNESS_S = 3.
UNKNOWN = (32, 49, 61)
FEET = np.linspace(0., 20., 201)
LEVELS = np.array([-12., -3., 0., 3., 8., 18., 30.])
COLORS = np.array([[47,68,93], [41,65,84], [32,62,75], [32,105,112],
                   [70,161,146], [192,215,150], [255,207,107]])


def distance(ft):
    return length(float(ft)*.3048)


def number(value):
    try:
        v=float(value)
        return v if math.isfinite(v) else None
    except (ValueError, TypeError):
        return None


def prediction_text(point):
    forward=number(point.get("forward_ft"))
    right=number(point.get("right_ft"))
    angle=number(point.get("bearing_deg"))
    spread=point.get("group_span_deg")
    if None in (forward,right,angle) or not isinstance(spread,(list,tuple)) or len(spread)!=2:
        return None
    lo,hi=map(number,spread)
    if lo is None or hi is None:return None
    side=("centered" if abs(right)<.5/12 else distance(abs(right))+(" right" if right>0 else " left"))
    title={"tentative":"Tentative wall position", "diagnostic":"Low-confidence angle estimate"}.get(point["status"], "Experimental wall position")
    detail=f"{angle_text(angle)}   ·   {distance(forward)} forward   ·   {side}"
    if point.get("at_sector_edge"):detail+=" (sector edge)"
    median=number(point.get("median_deg"))
    context=f"Group span {angle_text(lo)} to {angle_text(hi)}"
    if median is not None:context+=f"   ·   Median {angle_text(median)}"
    count=point.get("in_family")
    if isinstance(count,int):context+=f"   ·   {count}/4 groups in family"
    return title,detail,context


def normalize(frame):
    """Keep the corrected operating grid, original missing regions and estimator decision."""
    clock=number(frame.get("elapsed_s"))
    if clock is None or clock<0:
        raise ValueError("Live range frame needs a finite elapsed time.")
    a=np.asarray(frame.get("range_ft",[]),float)
    density=np.asarray(frame.get("signed_excess",[]),float)
    base=np.asarray(frame.get("empty_power",[]),float)
    valid=np.asarray(frame.get("rx_valid",[False,False]),bool)
    energy=np.full((2,len(FEET)),np.nan)
    reference=np.full_like(energy,np.nan)
    if (a.ndim==1 and len(a)>=2 and np.isfinite(a).all() and (np.diff(a)>0).all()
            and density.shape==base.shape==(2,len(a)) and valid.shape==(2,)):
        for i in range(2):
            if not valid[i]:continue
            # Interpolation honors NaN holes. No zero-fill or extrapolation.
            energy[i]=np.interp(FEET,a,density[i],left=np.nan,right=np.nan)
            reference[i]=np.interp(FEET,a,base[i],left=np.nan,right=np.nan)
    else:
        valid=np.zeros(2,bool)
    for ch in range(2):
        ok=np.isfinite(energy[ch]) & np.isfinite(reference[ch]) & (reference[ch]>0)
        energy[ch,~ok]=np.nan
        reference[ch,~ok]=np.nan
    available=np.isfinite(energy).any(axis=1)
    # This display scale is the weaker channel's measured total / empty
    # ratio. Signed difference remains independently visible in native units.
    with np.errstate(invalid="ignore",divide="ignore"):
        ratio=1+energy/reference
        contrast=10*np.log10(np.maximum(ratio,1e-12))
    common=np.minimum(contrast[0],contrast[1])
    estimate=number(frame.get("display_range_ft",frame.get("estimate_ft")))
    reason=frame.get("reason") or ""
    if estimate is not None and (estimate<0 or estimate>20 or not available.all()):
        estimate=None
    if estimate is not None and not np.isfinite(np.interp(estimate,FEET,common)):
        estimate=None
    clips=frame.get("clip_counts")
    clips=[] if clips is None else list(clips)
    if len(clips) and isinstance(clips[-1],dict):clips=clips[-1].get("counts",[])
    clips=[int(x or 0) for x in clips] if isinstance(clips,(list,tuple)) and len(clips)==2 else [0,0]
    calibrated=frame.get("axis_kind")!="apparent range"
    if not calibrated:estimate=None
    interval=frame.get("bearing_interval_deg")
    if isinstance(interval,(list,tuple,np.ndarray)) and np.asarray(interval).shape==(2,):
        interval=[number(x) for x in interval]
    else:interval=None
    point=frame.get("experimental_wall_point")
    domain=point.get("range_domain_ft",[14.,16.]) if isinstance(point,dict) else None
    limits=list(map(number,domain)) if isinstance(domain,(list,tuple)) and len(domain)==2 else []
    in_domain=(estimate is not None and len(limits)==2 and None not in limits
               and 0<=limits[0]<=estimate<=limits[1]<=20)
    if (not isinstance(point,dict) or point.get("status") not in ("experimental","tentative")
            or not in_domain or not available.all() or
            any(frame.get(k) for k in ("target_stale","pose_stale","stale","bearing_stale"))):
        point=None
    readout=point
    if readout is None and estimate is not None and available.all():
        readout=diagnostic_position(frame)
    coords=frame_coordinates(frame,estimate)
    cone_point=readout
    if cone_point and any(number(cone_point.get(key)) is None for key in
                          ('range_ft','bearing_deg','forward_ft','right_ft')):
        cone_point=None
    if coords['bearing_supported']:
        cone_point=dict(status='measured',bearing_deg=coords['target_bearing_deg'],forward_ft=coords['target_forward_ft'],
                        right_ft=coords['target_right_ft'],range_ft=estimate)
    stale=any(frame.get(k) for k in ('target_stale','pose_stale','bearing_stale','stale'))
    predicted=prediction_text(readout) if readout is not None else None
    predictor_reason=(point or {}).get("reason") or frame.get("experimental_bearing_reason")
    if (point is None and frame.get("experimental_bearing_ready") and not frame.get("experimental_bearing_updated")
            and frame.get("experimental_bearing_source_sequence") is not None):
        predictor_reason="Waiting for the next independent four-window update"
    return dict(time=clock,energy=energy,reference=reference,common=common,valid=available,clips=clips,calibrated=calibrated,
                live_cone_decision=frame.get('live_cone_decision'),bearing_models=frame.get('bearing_models') or {},
                predicted=predicted,prediction_point=point if predicted else None,
                prediction_reason=predictor_reason,
                prediction_groups=frame.get("experimental_bearing_groups"),replay=bool(frame.get("replay")),
                coordinates=coords,cone_point=cone_point,sequence=frame.get('capture_sequence'),
                cone_key=(frame.get('source_session'),frame.get('continuity_epoch'),frame.get('primary_profile_id'),
                          frame.get('experimental_bearing_profile_id')),
                bearing_updated=bool(frame.get('experimental_bearing_updated')),
                cone_reset=bool(stale or frame.get('continuity_reset') or frame.get('sequence_gap') or not available.all()),
                range_display_status=frame.get('range_display_status'),
                bearing_reason=frame.get("bearing_reason") or "Bearing calibration needed",
                bearing_interval=interval if interval and all(x is not None for x in interval) else None,
                estimate=estimate,reason=str(reason),cell=number(frame.get("range_cell_ft")),
                used=frame.get("windows_used"),newest=frame.get("newest_window"))


class RangeHistory:
    def __init__(self,seconds=45.):
        self.seconds=float(seconds)
        self.frames=deque()
        self.mode="Ready"
        self.note=""
        self.scale=[None,None]

    def reset(self):
        self.frames.clear()
        self.scale=[None,None]
        self.mode="Ready"
        self.note=""

    def push(self,frame):
        if frame.get("duplicate"):return False
        f=normalize(frame)
        # Replayed or coalesced deliveries replace their own timestamp and
        # cannot retroactively overwrite a newer result.
        if self.frames and f["time"]<self.frames[-1]["time"]:return False
        if self.frames and f["calibrated"]!=self.frames[-1]["calibrated"]:self.reset()
        if self.frames and f["time"]==self.frames[-1]["time"]:self.frames.pop()
        self.frames.append(f)
        while self.frames and self.frames[0]["time"]<f["time"]-self.seconds:
            self.frames.popleft()
        self.mode="Running"
        self.note=""
        for ch in range(2):
            if self.scale[ch] is None and f["valid"][ch]:
                # Lock signed trace scales to the reference for the session.
                vals=f["reference"][ch]
                typical=float(np.nanpercentile(vals,95))
                self.scale[ch]=max(4*typical,1e-30)
        return True


def heat_colors(values):
    arr=np.asarray(values,float)
    return np.stack([np.interp(np.nan_to_num(arr,nan=0.),LEVELS,COLORS[:,i]) for i in range(3)],axis=-1).astype("uint8")


def render_history(history,size=(1100,545)):
    width,height=map(int,size)
    width=max(460,width);height=max(300,height)
    im=Image.new("RGB",(width,height),BG)
    d=ImageDraw.Draw(im)
    narrow=width<780
    pad=16 if width>=950 else 11
    def text(x,y,value,px=13,color=INK,bold=False,anchor="la"):
        d.text((round(x),round(y)),str(value),fill=color,font=font(px,bold),anchor=anchor)
    def fit(s,space,px):
        f=font(px)
        if d.textlength(s,font=f)<=space:return s
        while s and d.textlength(s+"…",font=f)>space:s=s[:-1]
        return s+"…"
    def card(box):
        d.rounded_rectangle(box,radius=12,fill=PANEL,outline="#2c4551")
    f=history.frames[-1] if history.frames else None
    stopped=history.mode not in ("Ready","Running")
    estimate=f["estimate"] if f else None
    header_h=88 if height>=435 else 77
    top_label="Last estimated range" if stopped and f else "Estimated range"
    text(pad+2,5,top_label,13,DIM)
    distance_text=distance(estimate) if estimate is not None else "—"
    text(pad,22,distance_text,35 if height>=435 else 30,INK,True)
    located=bool(f and not stopped and f["coordinates"]["bearing_supported"])
    if f and (located or not f["predicted"]):
        location=(coordinate_text(f["coordinates"]) if located else "Forward / side / bearing unresolved")
        text(pad+2,60 if height>=435 else 53,location,13,RIGHT if located else DIM,located)
    archived=bool(f and f["replay"] and history.mode=="Replay finished")
    tentative_point=f["prediction_point"] if f and (not stopped or archived) else None
    diagram=bool(located or tentative_point) and width>=930
    if diagram:
        # Both diagram axes share a scale and use the cart's receiver midpoint.
        cx,cy=round(width*.50),round(header_h*.46);radius=min(29,cy-3)
        d.ellipse((cx-radius,cy-radius,cx+radius,cy+radius),outline=GRID)
        d.line((cx-radius,cy,cx+radius,cy),fill=GRID)
        d.line((cx,cy-radius,cx,cy+radius),fill=GRID)
        right=f["coordinates"]["target_right_ft"] if located else tentative_point["right_ft"]
        forward=f["coordinates"]["target_forward_ft"] if located else tentative_point["forward_ft"]
        x=cx+right*radius/20
        y=cy-forward*radius/20
        d.line((cx,cy,x,y),fill=RIGHT if located else MARK,width=2)
        d.ellipse((x-3,y-3,x+3,y+3),fill=MARK)
        d.polygon([(cx,cy-4),(cx-3,cy+2),(cx+3,cy+2)],fill=INK)
        text(cx+radius+7,cy-12,"Cart view" if located else "Model · cart view",11,DIM)
        text(cx+radius+7,cy+1,"20 ft radius",10,DIM)
    status=history.mode
    if history.mode=="Running" and f:
        status=("Experimental · paired peak" if estimate is not None else "Receiver data unavailable"
                if not f["valid"].all() else "Range unresolved")
    status_color=(RIGHT if estimate is not None and not stopped else MISSING if f and not f["valid"].all() else DIM)
    text(width-pad,7,status,15,status_color,True,"ra")
    sub=""
    if f:
        words=[]
        if f["cell"]:words.append("Delay cell "+distance(f["cell"]))
        if isinstance(f["used"],(list,tuple)):words.append(f"{len(f['used'])} windows")
        elif isinstance(f["used"],(float,int,np.number)):words.append(f"{int(f['used'])} windows")
        words.append(f"{f['time']:.1f} s elapsed")
        sub="  ·  ".join(words)
    else:sub="Triangle waveform  ·  0–20 ft"
    text(width-pad,30,fit(sub,width*.64,12),12,DIM,anchor="ra")
    reason=history.note or (f["reason"] if f and estimate is None else "")
    if not reason and f and not stopped:
        if located and f["bearing_interval"]:
            reason="Bearing interval · "+" to ".join(angle_text(x) for x in f["bearing_interval"])
        elif not located:reason=f["bearing_reason"]
    if reason:text(width-pad,48,fit(reason,width*(.34 if diagram or narrow else .52),12),12,DIM if located else LEFT,anchor="ra")
    if f and (f["prediction_groups"] is not None or f["predicted"]):
        # A completed replay can show the last recorded observation under its
        # own time. Live pause, stop, timeout and disconnect retire the cue.
        prediction=f["predicted"] if not stopped or archived else None
        if prediction:
            title,detail,context=prediction
            y=header_h-2
            if archived:title=f"Recorded {title.lower()} · {f['time']:.1f} s"
            text(pad+3,y,title,13,MARK,True)
            if width>=910:
                text(pad+3,y+20,detail,15,INK,True)
                text(width-pad,y+4,fit(context,width*.53,12),12,DIM,anchor="ra")
                why=f["prediction_reason"] or "Four disjoint groups · single reflector"
                text(width-pad,y+23,fit(why,width*.49,11),11,DIM,anchor="ra")
                header_h+=43
            else:
                text(pad+3,y+17,fit(detail,width-2*pad,14),14,INK,True)
                text(pad+3,y+36,fit(context,width-2*pad,11),11,DIM)
                header_h+=53
        elif not stopped and f["prediction_reason"]:
            label="Wall prediction · "+str(f["prediction_reason"])
            text(pad+3,header_h-1,fit(label,width-2*pad,12),12,DIM)
            header_h+=21
    bottom=height-9
    if narrow and height>=505:
        divide=round(header_h+.58*(bottom-header_h))
        heat=(pad,header_h,width-pad,divide-3)
        cards=[(pad,divide+5,width//2-4,bottom),(width//2+4,divide+5,width-pad,bottom)]
    else:
        mid=round(width*(.64 if width>=780 else .57))
        heat=(pad,header_h,mid-5,bottom)
        split=(header_h+bottom)//2
        cards=[(mid+4,header_h,width-pad,split-4),(mid+4,split+4,width-pad,bottom)]
    card(heat)
    hl,ht,hr,hb=heat
    text(hl+13,ht+10,"Range history",17,INK,True)
    text(hr-12,ht+13,"Elapsed time · 1 s bins",11,DIM,anchor="ra")
    l,t,r,b=hl+42,ht+39,hr-15,hb-63
    if b<=t+5:b=t+6
    w,h=r-l+1,b-t+1
    now=f["time"] if f else 0.
    end=math.floor(now)+1. if f else history.seconds
    start=max(0.,end-history.seconds)
    # A cell represents the newest update in a one-second display bin.
    # No data are interpolated between time bins.
    yy,xx=np.indices((h,w))
    tile=np.zeros((h,w,3),dtype="uint8");tile[:]=UNKNOWN
    tile[(yy+xx)%11==0]=[41,58,70]
    marks=[]
    def x(ft):return l+ft/20*(w-1)
    def y(tm):return int(round((end-tm)/(end-start)*(h-1)))
    gx=np.linspace(0,20,w)
    bins={int(sample["time"]):sample for sample in history.frames}
    for second,sample in bins.items():
        if second<start:continue
        row=y(second+.5)
        curve=np.interp(gx,FEET,sample["common"])
        ok=np.isfinite(curve)
        lo=max(0,y(second+1));hi=min(h,y(second)+1)
        if ok.any():tile[lo:hi,ok]=heat_colors(curve[ok])
        else:tile[lo:hi,::4]=[142,128,143]
        if sample["estimate"] is not None:marks.append((x(sample["estimate"]),t+row))
    im.paste(Image.fromarray(tile),(l,t))
    for ft in (0,5,10,15,20):
        px=x(ft);d.line((px,t,px,b),fill=GRID);text(px,b+3,str(ft),11,DIM,anchor="ma")
    for s in np.unique(np.rint(np.linspace(start,end,4))):
        py=t+y(s)
        text(l-5,py,f"{s:.0f}" if end-start>=3 else f"{s:.1f}",10,DIM,anchor="rm")
    for px,py in marks:
        d.ellipse((px-4,py-4,px+4,py+4),outline=BG,width=3)
        d.ellipse((px-3,py-3,px+3,py+3),outline=MARK,width=1)
    if not history.frames:
        text((l+r)/2,(t+b)/2,"Waiting for the first scan",14,DIM,anchor="mm")
    text((l+r)/2,b+20,"Corrected range (ft)" if not f or f["calibrated"] else "Apparent range (ft)",12,DIM,anchor="ma")
    legend_y=hb-17
    if hr-hl>=375:
        text(hl+13,legend_y,"Weaker RX / empty",11,DIM,anchor="lm")
        sw=54;sx=hl+118
        vals=np.linspace(LEVELS[0],LEVELS[-1],sw);im.paste(Image.fromarray(np.repeat(heat_colors(vals)[None],8,axis=0)),(sx,legend_y-3))
        text(sx+sw+6,legend_y,"−12 to +30 dB",10,DIM,anchor="lm")
        if hr-hl>=510:
            text(hr-12,legend_y,"Dim = weak   ○ Paired   Hatched = gap",11,DIM,anchor="rm")
        elif hr-hl>=375:
            text(hr-8,legend_y,"○ Peak · Hatched gap",10,DIM,anchor="rm")
    else:text(hl+10,legend_y,"−12 to +30 dB  ·  ○ Paired  ·  Hatched gaps",10,DIM,anchor="lm")
    for ch,box in enumerate(cards):
        card(box);cl,ct,cr,cb=box
        color=(RIGHT,LEFT)[ch]
        text(cl+12,ct+9,"Right receiver" if ch==0 else "Left receiver",15,INK,True)
        text(cr-10,ct+11,f"CH{ch+1}",11,color,True,"ra")
        compact=cb-ct<150
        text(cl+12,ct+31,"Signed excess · symlog V²/Hz",11,DIM)
        a1,a2=cl+15,cr-13
        v1,v2=ct+51,cb-(24 if compact else 32)
        if v2<=v1+4:v1=ct+43;v2=cb-17
        center=(v1+v2)/2
        d.line((a1,center,a2,center),fill=GRID)
        for ft in (0,10,20):
            px=a1+ft*(a2-a1)/20
            text(px,v2+2,str(ft)+" ft" if ft==20 else str(ft),10,DIM,anchor="ma" if ft==10 else "la" if ft==0 else "ra")
        if not f:continue
        if not f["valid"][ch]:
            label=f"Clipped · {f['clips'][ch]} rail samples" if f["clips"][ch] else "Missing / invalid"
            text((a1+a2)/2,center,label,12,MISSING,anchor="mm");continue
        # Signed, symmetric log axis resolves weak changes around zero and
        # uses fixed reference-derived scaling for the entire acquisition.
        scale=history.scale[ch]
        floor=scale/100
        mapped=np.arcsinh(f["energy"][ch]/floor)/np.arcsinh(scale/floor)
        text(cr-12,ct+31,("±"+f"{scale:.1g}") if cr-cl>=258 else "",10,DIM,anchor="ra")
        mask=np.isfinite(mapped);idx=np.flatnonzero(mask)
        for seg in np.split(idx,np.flatnonzero(np.diff(idx)!=1)+1):
            if not len(seg):continue
            pts=[(a1+FEET[k]*(a2-a1)/20,center-np.clip(mapped[k],-1.,1.)*(v2-v1)/2) for k in seg]
            if len(pts)>1:d.line(pts,fill=color,width=2)
            else:d.point(pts[0],fill=color)
        if estimate is not None:
            position=a1+estimate*(a2-a1)/20
            dot=center-np.clip(np.interp(estimate,FEET,mapped),-1.,1.)*(v2-v1)/2
            for py in range(int(v1),int(v2),6):
                d.point((int(position),py),fill=DIM)
            d.ellipse((position-3,dot-3,position+3,dot+3),outline=MARK,width=2)
        if np.any(abs(mapped[mask])>1):
            text(cr-12,ct+46,"Trace exceeds scale",9,LEFT,anchor="ra")
    return im


class LiveRangeView(ttk.Frame):
    """Push frames and lifecycle events from Tk's UI thread."""
    def __init__(self,parent):
        super().__init__(parent)
        self.history=RangeHistory()
        self.view=tk.StringVar(value='cone')
        toolbar=ttk.Frame(self)
        toolbar.pack(fill='x',pady=(0,4))
        for label,value in (('Cone map','cone'),('Receiver history','history')):
            ttk.Radiobutton(toolbar,text=label,variable=self.view,value=value,command=self._schedule,
                            style='Toolbutton').pack(side='left',padx=(0,4))
        self.canvas=tk.Canvas(self,background=BG,highlightthickness=0)
        self.canvas.pack(fill="both",expand=True)
        self._image=None;self._item=None;self._pending=None
        self._expiry=None
        self.canvas.bind("<Configure>",lambda _:self._schedule())

    def reset(self):
        self._cancel_expiry()
        self.history.reset();self._schedule()

    def push(self,frame):
        if not self.history.push(frame):return
        self._cancel_expiry()
        if not frame.get("replay"):
            stamp=number(frame.get("window_host_s"))
            age=0. if stamp is None else max(0.,time.perf_counter()-stamp)
            remaining=DISPLAY_FRESHNESS_S-age
            if remaining<=0:self._expire()
            else:self._expiry=self.after(math.ceil(remaining*1000),self._expire)
        self._schedule()

    def set_status(self,state,note=""):
        self._cancel_expiry()
        self.history.mode=str(state);self.history.note=str(note or "");self._schedule()

    def _cancel_expiry(self):
        if self._expiry is not None:
            self.after_cancel(self._expiry)
            self._expiry=None

    def _expire(self):
        self._expiry=None
        self.set_status("Awaiting fresh radar","Latest receiver window is over 3 s old")

    def render_image(self,size=None):
        if size is None:size=(self.canvas.winfo_width(),self.canvas.winfo_height())
        return render_cone(self.history,size) if self.view.get()=='cone' else render_history(self.history,size)

    def _schedule(self):
        if self._pending is None:self._pending=self.after_idle(self._draw)

    def _draw(self):
        self._pending=None
        if self.canvas.winfo_width()<20 or self.canvas.winfo_height()<20:return
        self._image=ImageTk.PhotoImage(self.render_image())
        if self._item is None:self._item=self.canvas.create_image(0,0,image=self._image,anchor="nw")
        else:self.canvas.itemconfigure(self._item,image=self._image)
