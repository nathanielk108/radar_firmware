"""Render the same metric views to the operator display and PNG export."""
import math
from pathlib import Path
import numpy as np
from PIL import Image,ImageDraw,ImageFont
from .units import brief
from .range_limit import OPERATING_RANGE_M
from .target_coordinates import registered_targets,coordinate_text

NAVY="#102631"; PANEL="#152f3c"; GRID="#38515c"; WHITE="#ecf4f3"; MUTED="#a0b7bd"
TEAL="#69d4c5"; GOLD="#ffca76"; UNKNOWN=(29,47,57)


def font(px,bold=False):
    name="segoeuib.ttf" if bold else "segoeui.ttf"
    try: return ImageFont.truetype(str(Path("C:/Windows/Fonts")/name),px)
    except OSError: return ImageFont.load_default()


def render(snap,size=(1200,550),variant="Average",raw_preview=None,caption="",heading=None):
    w,h=size
    im=Image.new("RGB",size,NAVY)
    d=ImageDraw.Draw(im)
    margin=16
    col=(w-margin*4)//3
    targets=registered_targets(snap)
    show_coordinates=bool(snap is not None and np.isfinite(snap["power"]).any())
    max_rows=2 if h>=455 else 1
    top=48; bottom=h-80-(16*min(max_rows,max(1,len(targets))) if show_coordinates else 0)
    dbmin,dbmax=-85.,-15.
    def label(x,y,text,sz=13,color=WHITE,bold=False):
        d.text((int(x),int(y)),str(text),font=font(sz,bold),fill=color)
    def compass(pos,state,large=False):
        l,t,r,b=pos
        radius=max(21,min(52,int((r-l)*.17))) if large else 21
        cx=(l+r)/2 if large else r-radius-9
        cy=(t+b)/2-8 if large else t+radius+12
        valid=bool(state and state.get("valid"))
        anchored=bool(valid and state.get("field_anchored") and state.get("field_heading_right_deg") is not None)
        angle=(state.get("field_heading_right_deg") if anchored else state.get("turn_right_deg")) if valid else None
        d.ellipse((cx-radius,cy-radius,cx+radius,cy+radius),fill=NAVY,outline=TEAL if valid else GRID,width=2)
        for a in range(0,360,45):
            dx,dy=math.sin(math.radians(a)),-math.cos(math.radians(a))
            d.line((cx+(radius-4)*dx,cy+(radius-4)*dy,cx+radius*dx,cy+radius*dy),fill=MUTED)
        if angle is not None and math.isfinite(angle):
            hrad=math.radians(angle);st,ct=math.sin(hrad),math.cos(hrad)
            shape=[(0,-.76),(.32,.42),(0,.25),(-.32,.42)]
            pts=[(cx+radius*(u*ct-v*st),cy+radius*(u*st+v*ct)) for u,v in shape]
            d.polygon(pts,fill=TEAL)
        if large:
            tag="Field heading" if anchored else "Turn since train start" if valid else "Waiting for heading"
            text=tag+(f"  {angle:+.1f}°" if angle is not None else "")
            bbox=d.textbbox((0,0),text,font=font(13,True));width=bbox[2]-bbox[0]
            d.rectangle((cx-width/2-5,cy+radius+5,cx+width/2+5,cy+radius+27),fill=NAVY)
            label(cx-width/2,cy+radius+6,text,13,TEAL if valid else MUTED,True)
    def xy(pos,xs,ys):
        l,t,r,b=pos
        return lambda x,y:(l+(x-xs[0])/(xs[-1]-xs[0])*(r-l),b-(y-ys[0])/(ys[-1]-ys[0])*(b-t))
    def grid(pos,xs,ys,title,xlab,ylab,y_ticks=True):
        l,t,r,b=pos
        xf=1/.3048 if xlab.endswith("(m)") else 1.
        yf=1/.3048 if ylab.endswith("(m)") else 1.
        xlab=xlab.replace("(m)","(ft)")
        ylab=ylab.replace("(m)","(ft)")
        label(l-30,12,title,17,WHITE,True)
        label(l-30,t-18,ylab,11,MUTED)
        for a in np.linspace(0,1,5):
            x=l+a*(r-l); y=b-a*(b-t)
            d.line([x,b,x,b+4],fill=GRID)
            xv=xs[0]+a*(xs[-1]-xs[0]);yv=ys[0]+a*(ys[-1]-ys[0])
            label(x-13,b+5,brief(xv) if xf!=1 else f"{xv:g}",10,MUTED)
            if y_ticks:label(l-38,y-6,brief(yv) if yf!=1 else f"{yv:g}",10,MUTED)
        label((l+r)/2-45,b+22,xlab,12,MUTED)
        d.rectangle(pos,outline=GRID)
    def raster(arr,det=None,amb=None,special=""):
        ok=np.isfinite(arr)
        if special=="Coverage": u=np.clip(np.nan_to_num(arr)/8,0,1)
        elif special=="Age": u=1-np.clip(np.nan_to_num(arr)/180,0,1)
        else: u=np.clip((10*np.log10(np.maximum(np.nan_to_num(arr),1e-20))-dbmin)/(dbmax-dbmin),0,1)
        xp=np.array([0,.30,.55,.78,1])
        pal=np.array([[11,39,57],[25,67,87],[34,118,129],[122,195,160],[255,205,118]])
        rgb=np.stack([np.interp(u,xp,pal[:,i]) for i in range(3)],axis=-1).astype("uint8")
        if det is not None:
            rgb[ok & det]=np.maximum(rgb[ok & det],[187,132,57])
        if amb is not None:
            yy,xx=np.indices(ok.shape)
            rgb[ok & amb & ((xx+yy)%6<2)]=[211,142,190]
        rgb[~ok]=UNKNOWN
        yy,xx=np.indices(ok.shape)
        rgb[~ok & ((xx+yy)%8==0)]=[41,60,68]
        return Image.fromarray(rgb[::-1])
    def lines(pos, xs, ys, lo,hi,color,domain=None):
        if len(xs)<2: return
        fun=xy(pos,domain if domain is not None else xs,[lo,hi])
        pts=[fun(float(x),float(np.clip(y,lo,hi))) for x,y in zip(xs,ys) if np.isfinite(y) and (domain is None or domain[0]<=x<=domain[-1])]
        if len(pts)>1: d.line(pts,fill=color,width=2)
    if snap is None and raw_preview:
        for i,(t,v) in enumerate(raw_preview[:2]):
            l=45+i*w//2; r=(i+1)*w//2-18; pos=(l,top,r,bottom)
            d.rectangle(pos,fill=PANEL)
            lo=float(v.min());hi=max(lo+.01,float(v.max()))
            lines(pos,t,v[:,1],lo,hi,TEAL);lines(pos,t,v[:,0],lo,hi,GOLD)
            grid(pos,t,[lo,hi],f"CH{i+1}  ·  signed IF","Scope time (ms)","Volts (V)")
        label(16,h-25,caption or "Raw acquisition · chirp registration pending",13,GOLD)
        return im
    for i,title in enumerate(("Field map","Cart-relative view","Latest pass")):
        pos=(margin+(col+margin)*i+35,top,margin+(col+margin)*i+col-4,bottom)
        l,t,r,b=pos
        d.rectangle(pos,fill=PANEL)
        xs=[-6.,6.];ys=[-1.,OPERATING_RANGE_M];xlabel="Field right (m)";ylabel="Forward (m)"
        if i==1: xs=[-60.,60.];ys=[0.,OPERATING_RANGE_M];xlabel="Bearing (degrees)";ylabel="Half-path range (m)"
        if snap is None:
            if i==0:compass(pos,heading,True)
            else:label(l+12,(t+b)/2,"Awaiting radar data",13,MUTED)
        else:
            key="forward" if i==1 else "latest" if i==2 else {"Raw":"raw","Coverage":"coverage","Age":"age_s"}.get(variant,"power")
            if i!=1: xs,ys=snap["x_m"],snap["y_m"]
            else: xs,ys=snap["bearing_deg"],snap["range_m"]
            arr=snap[key]
            forward_ok=np.isfinite(snap["forward"]).any()
            independent=bool(snap.get("window_only") or snap.get("block_only"))
            profile_panel=(i==1 and not forward_ok) or (i==2 and forward_ok and independent)
            if profile_panel and snap.get("window_only"):
                title="Live IF spectra";xs=snap["if_khz"];ys=[dbmin,dbmax]
                xlabel="Measured IF frequency (kHz)";ylabel="Power (dB re 1 V²)"
                for ch,color in enumerate((TEAL,GOLD)):
                    if snap["if_valid_rx"][ch] or variant=="Raw":
                        lines(pos,xs,10*np.log10(np.maximum(snap["if_power"][ch],1e-20)),*ys,color)
                label(l+6,t+4,"CH1",11,TEAL,True);label(l+42,t+4,"CH2",11,GOLD,True)
                invalid=[f"CH{j+1}" for j,v in enumerate(snap["if_valid_rx"]) if not v]
                caption="20 ft equivalent, unregistered" if snap.get("if_cutoff_khz") is not None else "Unregistered · waveform unknown"
                label(l+6,t+21,caption,11,MUTED)
                if invalid:label(l+6,t+37,"Clipping · "+", ".join(invalid),10,GOLD)
            elif profile_panel and snap.get("block_only") and (variant in ("Residual","Floor ratio") or
                    variant=="Average" and "residual_power_v2" in snap):
                ratio=variant=="Floor ratio"
                levels=snap.get("excess_db" if ratio else "residual_power_v2")
                title="Target / empty floor" if ratio else "Target − mean empty"
                xs=snap["range_m"]
                grid(pos,xs,[0,1],title,"Half-path range (m)","Power ratio (dB)" if ratio else "Signed spectral power (V²)",False)
                if levels is None:
                    label(l+8,(t+b)/2,"No matching empty records",12,MUTED)
                else:
                    for ch,colr in enumerate((TEAL,GOLD)):
                        t1=t+ch*(b-t)/2+4;b1=t+(ch+1)*(b-t)/2-5
                        row=np.asarray(levels[ch]);good=np.isfinite(row)
                        label(l+6,t1,f"CH{ch+1}",12,colr,True)
                        if not good.any():
                            label(l+45,t1,"Unavailable",11,MUTED);continue
                        lo=min(0.,float(np.min(row[good])));hi=max(0.,float(np.max(row[good])))
                        pad=max(1e-20,(hi-lo)*.07);lo-=pad;hi+=pad
                        area=(l+3,t1+24,r-2,b1)
                        zero=xy(area,xs,[lo,hi])(xs[0],0.)[1]
                        d.line((area[0],zero,area[2],zero),fill=GRID)
                        label(l+43,t1,f"{lo:.2g} to {hi:.2g} "+("dB" if ratio else "V²"),11,MUTED)
                        lines(area,xs,row,lo,hi,colr)
                        comparison=snap.get("peak_comparison")
                        if comparison:
                            for pk in comparison["channels"][ch]["peaks"]:
                                if pk["kind"]!=("excess" if ratio else "residual"):continue
                                posx=pk["display_range_m"]
                                val=pk["level_db"] if ratio else pk["residual_v2"]
                                if xs[0]<=posx<=xs[-1] and lo<=val<=hi:
                                    px,py=xy(area,xs,[lo,hi])(posx,val)
                                    d.ellipse((px-3,py-3,px+3,py+3),outline=colr,width=1)
                continue
            elif profile_panel:
                title="Receiver range profiles";xs=snap["range_m"];ys=[dbmin,dbmax]
                if snap.get("block_only") and "residual_power_v2" not in snap:title="Raw range · no matched empties"
                xlabel="Half-path range (m)";ylabel="Power (dB re 1 V²)"
                levels=snap["raw_range_power" if variant=="Raw" else "range_power"]
                cut=snap.get("range_threshold" if variant=="Raw" else "corrected_threshold")
                for ch,color in enumerate((TEAL,GOLD)):
                    axis=snap.get("calibrated_half_path_m",[xs,xs])[ch] if variant!="Raw" else xs
                    lines(pos,axis,10*np.log10(np.maximum(levels[ch],1e-20)),*ys,color,domain=xs)
                    if cut is not None:
                        posfn=xy(pos,xs,ys)
                        for tx,ty in zip(axis[::4],10*np.log10(np.maximum(cut[ch][::4],1e-20))):
                            if xs[0]<=tx<=xs[-1] and ys[0]<=ty<=ys[-1]:
                                xx,yy=posfn(tx,ty);d.point((int(xx),int(yy)),fill=color)
                label(l+5,t+4,"CH1",11,TEAL,True);label(l+38,t+4,"CH2",11,GOLD,True)
                if "valid_rx" in snap:
                    invalid=[f"CH{j+1}" for j,v in enumerate(snap["valid_rx"]) if not v]
                    if invalid:label(l+5,t+19,"Clipping: "+", ".join(invalid),11,GOLD)
            else:
                if key=="coverage": arr=np.where(arr,arr,np.nan)
                pic=raster(arr,None,snap["ambiguous"] if key=="power" else None,variant if i==0 else "")
                im.paste(pic.resize((r-l,b-t),Image.Resampling.NEAREST),(l,t))
                if key in ("power","latest"):
                    from .analysis import _peaks
                    threshold=snap["threshold" if key=="power" else "latest_threshold"]
                    for px,py,_,_ in _peaks(snap,arr,threshold):
                        mx,my=xy(pos,xs,ys)(px,py);d.ellipse((mx-3,my-3,mx+3,my+3),outline=GOLD,width=1)
                    if key=="power":
                        for n,item in enumerate(targets[:max_rows],1):
                            mx,my=xy(pos,xs,ys)(item["field_x_m"],item["field_y_m"])
                            d.rectangle((mx+4,my-10,mx+24,my+5),fill=NAVY)
                            label(mx+5,my-11,f"P{n}",11,GOLD,True)
                if i!=1 and len(snap["track"]):
                    convert=xy(pos,xs,ys)
                    hist=snap["track"]; pts=[convert(x,y) for x,y in hist[:,1:3] if xs[0]<=x<=xs[-1] and ys[0]<=y<=ys[-1]]
                    if len(pts)>1: d.line(pts,fill=WHITE,width=2)
                    for col_idx,color in ((5,TEAL),(8,GOLD),(11,"#dba0d4")):
                        ant=[convert(x,y) for x,y in hist[:,col_idx:col_idx+2] if xs[0]<=x<=xs[-1] and ys[0]<=y<=ys[-1]]
                        if len(ant)>1:d.line(ant,fill=color,width=1)
                    if pts:
                        xx,yy=pts[-1]; d.ellipse((xx-3,yy-3,xx+3,yy+3),fill=WHITE)
                        hd=hist[-1,4]; d.line((xx,yy,xx+12*math.sin(hd),yy-12*math.cos(hd)),fill=WHITE,width=2)
                if i==0:
                    compass(pos,heading,not np.isfinite(snap["power"]).any())
                    if "view_midpoint_m" in snap and heading and heading.get("field_anchored"):
                        px,py=snap["view_midpoint_m"]
                        if xs[0]<=px<=xs[-1] and ys[0]<=py<=ys[-1]:
                            mx,my=xy(pos,xs,ys)(px,py)
                            hd=math.radians(heading["field_heading_right_deg"])
                            d.ellipse((mx-3,my-3,mx+3,my+3),fill=TEAL)
                            d.line((mx,my,mx+16*math.sin(hd),my-16*math.cos(hd)),fill=TEAL,width=3)
        grid(pos,xs,ys,title,xlabel,ylabel)
    if show_coordinates:
        if targets:
            for n,item in enumerate(targets[:max_rows],1):
                extra=(f"   ·   {len(targets)-max_rows} more in peak list" if n==max_rows and len(targets)>max_rows else "")
                label(17,bottom+42+(n-1)*16,f"P{n} at displayed pose   ·   {coordinate_text(item)}{extra}",12,GOLD)
        else:
            label(17,bottom+42,"Target position unresolved at displayed pose",12,MUTED)
    label(17,h-32,"▧  Unknown",12,MUTED)
    label(w*.15,h-32,"●  Observed weak",12,TEAL)
    label(w*.34,h-32,"○  Peak above threshold",12,GOLD)
    label(w*.50,h-32,"╱  Variable return",12,"#d38ebe")
    label(w*.71,h-32,{"Coverage":"Scale 1–8 passes","Age":"Scale 0–180 s"}.get(variant,"Map · −85 to −15 dB re 1 V²"),12,MUTED)
    return im
