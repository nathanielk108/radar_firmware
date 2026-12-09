"""Cart-relative plan view. Geometry uses the same pixels per foot on both axes."""
from functools import lru_cache
import math

from PIL import Image, ImageDraw
import numpy as np

from .display import font
from .target_coordinates import angle_text
from .units import length

BG = '#0d202a'
PANEL = '#142c37'
FAN = '#173a44'
GRID = '#315560'
BORDER = '#476b73'
INK = '#ecf4ef'
MUTED = '#a2b9be'
TEAL = '#80d6cb'
TARGET = '#ffdb83'
ASSUMED = '#9ed7ff'
HALF_ANGLE = 30
MAX_FT = 20
face = lru_cache(maxsize=48)(font)


def feet(ft):
    return length(ft * .3048)


def cart_pixel(origin, scale, forward_ft, right_ft):
    return (round(origin[0] + scale * right_ft), round(origin[1] - scale * forward_ft))


def polar_pixel(origin, scale, radius, degrees):
    theta = math.radians(degrees)
    return cart_pixel(origin, scale, radius * math.cos(theta), radius * math.sin(theta))


def draw_range_strip(draw, frame, origin_y, scale, x):
    """Show the two-receiver spectrum on its measured range axis."""
    levels = frame['common']
    if not frame['valid'].all() or not np.isfinite(levels).any():
        return
    ranges = np.linspace(0, MAX_FT, len(levels))
    for row in range(round(scale * MAX_FT) + 1):
        db = np.interp(row / scale, ranges, levels)
        if not np.isfinite(db):
            continue
        strength = float(np.clip(db / 18, 0, 1))
        color = tuple(round(lo + strength*(hi-lo)) for lo,hi in zip((28,56,67),(113,218,193)))
        draw.line((x,origin_y-row,x+9,origin_y-row),fill=color)
    draw.text((x-1,origin_y+8),'RX / empty',font=face(10,False),fill=MUTED)
    for radius in (0,10,20):
        draw.text((x-5,origin_y-radius*scale),f'{radius} ft',font=face(10,False),fill=MUTED,anchor='rm')


def current_return(history):
    """Return the bearing fix and its age, clearing it on bad data or discontinuity."""
    if not history.frames:
        return None, None
    last = history.frames[-1]
    replay_end = last['replay'] and history.mode == 'Replay finished'
    if history.mode != 'Running' and not replay_end:
        return None, None
    if last['estimate'] is None or last['cone_reset']:
        return None, None
    newer_sequence = None
    for frame in reversed(history.frames):
        elapsed = last['time'] - frame['time']
        if (elapsed > 3 or frame['cone_reset'] or frame['cone_key'] != last['cone_key']
                or not frame['valid'].all() or frame['estimate'] is None):
            break
        if frame is not last:
            if (last['sequence'] is None or frame['sequence'] is None
                    or newer_sequence != frame['sequence'] + 1
                    or not 0 < last['sequence'] - frame['sequence'] < 4):
                break
        newer_sequence = frame['sequence']
        point = frame.get('cone_point')
        if point:
            if abs(point['range_ft'] - last['estimate']) <= (last['cell'] or 0.0) + 1.e-8:
                return point, elapsed
            break
        if frame['bearing_updated']:
            break
    return None, None


def cone_display(history):
    """Describe this cone frame without writing display assumptions into the measurements."""
    point, age = current_return(history)
    if point:
        return dict(kind='point', point=point, age=age, range_ft=point['range_ft'],
                    forward_ft=point['forward_ft'], right_ft=point['right_ft'], bearing_deg=point['bearing_deg'])
    if history.frames:
        frame = history.frames[-1]
        active = history.mode == 'Running' or (frame['replay'] and history.mode == 'Replay finished')
        radius = frame['estimate']
        if (active and radius is not None and not frame['cone_reset']
                and frame['range_display_status'] in (None, 'consensus', 'provisional')):
            return dict(kind='assumed-center', point=None, age=None, range_ft=radius,
                        forward_ft=radius, right_ft=0., bearing_deg=0.)
    return dict(kind='none', point=None, age=None, range_ft=None, forward_ft=None,
                right_ft=None, bearing_deg=None)


def render_cone(history, size=(1100,545)):
    w,h = (max(460,int(size[0])),max(300,int(size[1])))
    image = Image.new('RGB',(w,h),BG)
    d = ImageDraw.Draw(image)
    compact = w < 730
    pad = 12 if compact else 18
    top = 42
    footer = 25
    rail = 0 if compact else min(300,max(215,round(w*.26)))
    plot_right = w-pad if compact else w-rail-2*pad
    plot_bottom = h-footer-(57 if compact else 0)
    d.rounded_rectangle((pad,top,plot_right,plot_bottom),12,fill=PANEL,outline=GRID)
    origin = ((pad+plot_right)//2,plot_bottom-25)
    half = math.radians(HALF_ANGLE)
    extent = min(origin[1]-top-28,(plot_right-pad-80)/(2*math.sin(half)))
    scale = extent/MAX_FT

    def text(pos,s,px=12,color=INK,bold=False,anchor='la'):
        d.text(pos,s,font=face(px,bold),fill=color,anchor=anchor)

    def arc(radius, start=-HALF_ANGLE, end=HALF_ANGLE):
        n = max(2,math.ceil(abs(end-start)/1.5))
        return [polar_pixel(origin,scale,radius,start+(end-start)*i/n) for i in range(n+1)]

    def label(pos,value,color=INK,anchor='mm',px=12):
        box=d.textbbox(pos,value,font=face(px,True),anchor=anchor)
        d.rounded_rectangle((box[0]-3,box[1]-2,box[2]+3,box[3]+2),3,fill=PANEL)
        text(pos,value,px,color,True,anchor)

    frame = history.frames[-1] if history.frames else None
    replay = bool(frame and frame['replay'])
    show = bool(frame and (history.mode=='Running' or (replay and history.mode=='Replay finished')))
    display = cone_display(history)
    point,age = display['point'],display['age']
    radius = display['range_ft']
    assumed = display['kind'] == 'assumed-center'
    # A custom layout can report a qualified angle outside this standard plan view.
    beyond_view = point is not None and abs(point['bearing_deg']) > HALF_ANGLE
    text((pad,10),'Cart-relative cone',19,INK,True)
    state = ('Replay' if replay and history.mode=='Running' else history.mode)
    text((w-pad,14),state,13,TEAL if show else MUTED,True,'ra')

    d.polygon([origin,*arc(MAX_FT)],fill=FAN)
    for theta in (-30,-15,0,15,30):
        tip=polar_pixel(origin,scale,MAX_FT,theta)
        d.line([origin,tip],fill=BORDER if theta in (-30,0,30) else GRID,width=1)
        if theta in (-30,0,30):
            text((tip[0],tip[1]-4),'0°' if theta==0 else f'30° {"L" if theta<0 else "R"}',11,MUTED,False,'mb')
    for r in (5,10,15,20):
        d.line(arc(r),fill=BORDER if r==20 else GRID,width=1)
        x,y=polar_pixel(origin,scale,r,-HALF_ANGLE)
        text((x-6,y+1),f'{r} ft',10,MUTED,False,'rm')
    if radius is not None:
        d.line(arc(radius),fill=TEAL,width=2)
    if show and w>=930 and h>=400 and origin[0]-extent*math.sin(half)>pad+100:
        draw_range_strip(d,frame,origin[1],scale,pad+47)
    if point and not beyond_view:
        forward,side,angle=point['forward_ft'],point['right_ft'],point['bearing_deg']
        tx,ty=cart_pixel(origin,scale,forward,side)
        ox,oy=origin
        d.line((ox,oy,ox,ty),fill=TEAL,width=2)
        d.line((ox,ty,tx,ty),fill=TEAL,width=2)
        d.line((ox,oy,tx,ty),fill=TARGET,width=2)
        d.line(arc(min(radius*.55,3.7),min(0,angle),max(0,angle)),fill=TARGET,width=2)
        sign=1 if side>=0 else -1
        # Put the forward label on the opposite side of the boresight projection.
        label((ox-8*sign,(ty+oy)//2),feet(forward)+' fwd',TEAL,'rm' if sign>0 else 'lm',11)
        lateral='Centered' if abs(side)<.5/12 else feet(abs(side))+(' R' if side>0 else ' L')
        label((tx+9*sign,ty),lateral,TEAL,'lm' if sign>0 else 'rm',11)
        label((ox+sign*10,oy-13),angle_text(angle),TARGET,'lm' if sign>0 else 'rm',11)
        if point.get('status')=='diagnostic':
            d.polygon([(tx,ty-6),(tx+6,ty),(tx,ty+6),(tx-6,ty)],outline=TARGET,width=2)
        else:
            d.ellipse((tx-6,ty-6,tx+6,ty+6),fill=TARGET,outline=BG,width=2)
    elif assumed:
        x,y=polar_pixel(origin,scale,radius,0)
        d.ellipse((x-10,y-7,x+10,y+7),fill=ASSUMED,outline=BG,width=2)
        label((x+14,y),feet(radius)+' range',ASSUMED,'lm',11)
    d.polygon([(origin[0],origin[1]-5),(origin[0]-5,origin[1]+4),(origin[0]+5,origin[1]+4)],fill=INK)
    text((origin[0],origin[1]+7),'RX midpoint',10,MUTED,False,'ma')
    provisional = bool(frame and frame['range_display_status']=='provisional')
    status = ('Outside cone view' if beyond_view else
              'Group median' if point and point.get('status')=='diagnostic' else
              'Recorded estimate' if point and replay else
              'Position estimate' if point else 'Center assumed' if assumed else
              'Awaiting a return' if history.mode=='Running' else history.mode)
    side = point['right_ft'] if point else None
    lateral = ('—' if side is None else 'Centered' if abs(side)<.5/12 else
               feet(abs(side))+(' right' if side>0 else ' left'))
    values=[('Boresight'+(' (assumed)' if assumed else ''),feet(display['forward_ft']) if radius is not None else '—'),
            ('Lateral'+(' (assumed)' if assumed else ''),'0 in' if assumed else lateral),
            ('Angle'+(' (assumed)' if assumed else ''),'0°' if assumed else angle_text(point['bearing_deg']) if point else '—'),
            ('Provisional range' if provisional else 'Radial range',feet(radius) if radius is not None else '—')]
    if compact:
        col=(w-2*pad)/4
        for i,(name,value) in enumerate(values):
            x=pad+col*i
            text((x,plot_bottom+7),name,11,MUTED)
            text((x,plot_bottom+24),value,13,INK,True)
    else:
        left=plot_right+pad
        d.rounded_rectangle((left,top,w-pad,plot_bottom),12,fill=PANEL,outline=GRID)
        text((left+15,top+13),status,14,TARGET if point else ASSUMED if assumed else MUTED,True)
        row=min(77,(plot_bottom-top-43)/4)
        for i,(name,value) in enumerate(values):
            y=top+43+i*row
            text((left+15,y),name,12,MUTED)
            text((left+15,y+17),value,22 if row>=57 else 16,INK,True)
            if i<3:d.line((left+15,y+row-5,w-pad-15,y+row-5),fill=GRID)
    footer_text='Boresight is straight ahead   ·   Distances from the receiver midpoint'
    if point and age and age>0.05:footer_text=f'Last bearing {age:.1f} s ago   ·   Distances from the receiver midpoint'
    elif beyond_view:footer_text='Return is outside the ±30° display sector'
    elif assumed:footer_text='Blue marker assumes center   ·   Bearing unresolved'
    text((pad,h-7),footer_text,11,MUTED,False,'lb')
    return image
