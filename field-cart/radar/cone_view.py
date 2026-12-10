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
# Distinct outlines keep coincident estimates visible at the same location.
MODEL_STYLES = {
    'array': ('Array', '#b6b5ff', 'ring'),
    'phase': ('Phase', '#86e4d4', 'triangle'),
    'amplitude': ('RX power', '#ee98c1', 'plus'),
    'local_amplitude': ('Local power', '#b6dc7a', 'square'),
    'short_bearing': ('6–16 ft fit', '#f6b674', 'square'),
}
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
    decision = last.get('live_cone_decision')
    if decision is not None:
        if (decision.get('state') == 'resolved' and _fresh(last, decision)
                and _position_valid(decision.get('point'), last)):
            return decision['point'], 0.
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


def _finite(value):
    return isinstance(value, (int, float, np.integer, np.floating)) and math.isfinite(value)


def _fresh(frame, record):
    if not frame['valid'].all() or frame['cone_reset'] or not _finite(frame['estimate']):
        return False
    seq, source = frame.get('sequence'), record.get('source_sequence')
    return source is None or (_finite(seq) and _finite(source) and 0 <= seq - source <= 3)


def _position_valid(record, frame):
    if not isinstance(record, dict):
        return False
    if not all(_finite(record.get(k)) for k in ('range_ft', 'bearing_deg', 'forward_ft', 'right_ft')):
        return False
    return (0 <= record['range_ft'] <= MAX_FT and abs(record['bearing_deg']) <= 90
            and abs(record['range_ft'] - frame['estimate']) <= (frame['cell'] or 0.) + 1e-7)


def _short_angle(value):
    return '0°' if abs(value) < .05 else f'{abs(value):.1f}'.removesuffix('.0') + ('° L' if value<0 else '° R')


def _short_distance(value):
    return feet(value).replace(' ft ', '′').replace(' ft', '′').replace(' in', '″')


def model_readouts(history):
    """Describe the four estimates for the current return, in display order."""
    frame = history.frames[-1] if history.frames else {}
    active = history.mode == 'Running' or (frame.get('replay') and history.mode == 'Replay finished')
    decision = frame.get('live_cone_decision') or {}
    records = frame.get('bearing_models') or {}
    rows = []
    local = records.get('local_amplitude') or {}
    show_short = 'short_bearing' in records and (
        (decision.get('point') or {}).get('method')=='short_bearing' or local.get('bearing_deg') is None)
    sources=('array','phase','amplitude','short_bearing' if show_short else 'local_amplitude')
    for source in sources:
        name, color, _ = MODEL_STYLES[source]
        record = records.get(source) or {}
        numeric = (active and frame and decision.get('state') in ('resolved', 'assumed-center')
                   and _fresh(frame, decision) and _fresh(frame, record)
                   and record.get('status') in ('estimate', 'near-center', 'diagnostic', 'tentative')
                   and _position_valid(record, frame))
        row = dict(source=source, label=name, color=color, status='unavailable',
                   reason=str(record.get('reason') or 'Awaiting a current estimate'),
                   drawable=False, side_supported=record.get('side_supported'))
        if numeric:
            row.update({k: record[k] for k in ('range_ft', 'bearing_deg', 'forward_ft', 'right_ft')})
            row.update(drawable=abs(record['bearing_deg']) <= HALF_ANGLE, status=record['status'],
                       interval_deg=record.get('interval_deg'), gain_db=record.get('gain_db'))
            if source in ('amplitude', 'local_amplitude') and not row['side_supported']:
                row['status'] = 'diagnostic'
        elif not active or decision.get('state') in ('waiting', 'no-range') or not record:
            row['reason'] = str(decision.get('reason') if active and decision.get('reason') else
                                'Awaiting a current estimate')
        rows.append(row)
    return rows


def cone_display(history):
    """Describe this cone frame without writing display assumptions into the measurements."""
    point, age = current_return(history)
    if history.frames and history.frames[-1].get('live_cone_decision') is not None:
        frame = history.frames[-1]
        decision = frame['live_cone_decision']
        active = history.mode == 'Running' or (frame['replay'] and history.mode == 'Replay finished')
        fresh = active and _fresh(frame, decision)
        assumed = fresh and decision.get('state') == 'assumed-center' and 0 <= frame['estimate'] <= MAX_FT
        radius = point['range_ft'] if point else frame['estimate'] if assumed else None
        return dict(kind='point' if point else 'assumed-center' if assumed else 'none', point=point,
                    age=age, range_ft=radius, forward_ft=point['forward_ft'] if point else radius,
                    right_ft=point['right_ft'] if point else 0. if assumed else None,
                    bearing_deg=point['bearing_deg'] if point else 0. if assumed else None,
                    decision_state=decision.get('state') if fresh or active and not frame['cone_reset'] and
                    decision.get('state') in ('waiting','no-range') else 'no-range',
                    reason=str(decision.get('reason', '')) if active else history.mode,
                    source_sequence=decision.get('source_sequence'), models=model_readouts(history))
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


def model_plot_geometry(size):
    """Return equal-axis plotting origin and pixels/foot for the comparison view."""
    w, h = max(460, int(size[0])), max(300, int(size[1]))
    pad = 8 if w < 730 else 18
    rail = max(219, round(w*.49)) if w < 730 else min(470, max(330, round(w*.39)))
    right = w - rail - 2*pad
    origin = ((pad + right)//2, h - 47)
    extent = min(origin[1] - 68, right-pad-(60 if w < 730 else 80))
    return origin, extent/MAX_FT, right, pad


def _model_glyph(draw, source, center, legend=False):
    x, y = center
    _, color, shape = MODEL_STYLES[source]
    radius = 5 if legend else {'ring': 12, 'triangle': 15, 'plus': 15, 'square': 10}[shape]
    if shape == 'ring':
        draw.ellipse((x-radius, y-radius, x+radius, y+radius), outline=color, width=2)
    elif shape == 'triangle':
        draw.polygon([(x,y-radius),(x+radius,y+radius//2),(x-radius,y+radius//2)], outline=color, width=2)
    elif shape == 'square':
        draw.rectangle((x-radius,y-radius,x+radius,y+radius), outline=color, width=2)
    else:
        for dx, dy in ((1,0),(-1,0),(0,1),(0,-1)):
            inner = 1 if legend else 8
            draw.line((x+dx*inner,y+dy*inner,x+dx*radius,y+dy*radius), fill=color, width=2)


def _fit_text(draw, text, max_width, ft):
    if draw.textlength(text, font=ft) <= max_width:
        return text
    while text and draw.textlength(text+'…', font=ft) > max_width:
        text = text[:-1]
    return text.rstrip() + '…'


def _comparison_rail(draw, box, display):
    left, top, right, bottom = box
    width = right-left
    compact = width < 300 or bottom-top < 330
    pad = 8 if compact else 14
    x = left+pad
    draw.rounded_rectangle(box, 10, fill=PANEL, outline=GRID)

    def put(xy, value, size, color=INK, bold=False, anchor='la', limit=None):
        ft = face(size,bold)
        if limit is not None:
            value = _fit_text(draw,value,limit,ft)
        draw.text(xy,value,font=ft,fill=color,anchor=anchor)

    state = display['decision_state']
    point = display['point']
    assumed = display['kind'] == 'assumed-center'
    near = bool(point and point.get('status')=='near-center')
    title = ('Center assumed' if assumed else
             'Near center' if near else
             'Diagnostic position' if point and point.get('status')=='diagnostic' else
             'Position estimate' if point else 'Waiting for consensus' if state=='waiting' else 'No current position')
    color = TARGET if point else ASSUMED if assumed else MUTED
    put((x,top+7), title, 15 if compact else 22,color,True)
    if display['range_ft'] is not None:
        side = display['right_ft']
        lateral = 'centered' if abs(side)<.5/12 else feet(abs(side))+(' R' if side>0 else ' L')
        put((x,top+(29 if compact else 39)),feet(display['range_ft'])+' range   ·   '+
            ('0° assumed' if assumed else '±'+str(point.get('center_band_deg',7)).removesuffix('.0')+'° band' if near
             else angle_text(display['bearing_deg'])), 11 if compact else 15)
        put((x,top+(44 if compact else 60)),feet(display['forward_ft'])+' forward   ·   '+('band midpoint' if near else lateral),
            10 if compact else 14, MUTED)
    else:
        put((x,top+(30 if compact else 41)),display['reason'] or 'Awaiting a fresh range',
            10 if compact else 13, MUTED,limit=width-2*pad)
    if not compact and display['range_ft'] is not None and display['reason']:
        put((x,top+82),display['reason'],11,MUTED,limit=width-2*pad)
    title_y = top+(63 if compact else 111)
    put((x,title_y),'Same return · model readings',11 if compact else 14,TEAL,True)
    columns = (left+.53*width,left+.74*width,right-pad)
    header_y = title_y+(17 if compact else 24)
    for end, header in zip(columns,('Angle','Forward','Side')):
        put((end,header_y),header,9 if compact else 11,MUTED,anchor='ra')
    first = header_y+(16 if compact else 23)
    row_h = min(67,(bottom-first-4)/4)
    for i,row in enumerate(display['models']):
        y = round(first+i*row_h)
        draw.line((x,y-3,right-pad,y-3),fill=GRID)
        _model_glyph(draw,row['source'],(x+5,y+8),legend=True)
        put((x+14,y),row['label'],10 if compact else 14,row['color'],True)
        numeric = row['status']!='unavailable'
        if numeric:
            number = row['right_ft']
            fmt = _short_distance if compact else feet
            values = (_short_angle(row['bearing_deg']),fmt(row['forward_ft']),
                      '0 in' if abs(number)<.5/12 else fmt(abs(number))+(' R' if number>0 else ' L'))
            for end,value in zip(columns,values):
                put((end,y),value,10 if compact else 13,anchor='ra')
            diagnostic = row['source'] in ('amplitude','local_amplitude') and not row['side_supported']
            info = ('Side unresolved' if diagnostic else 'Diagnostic' if row['status']=='diagnostic' else 'Estimate')
            if _finite(row.get('gain_db')):
                info += f" · {row['gain_db']:+.1f} dB"
            if not row['drawable']:
                info += ' · Outside cone'
        else:
            info = row['reason']
            put((columns[2],y),'—',10 if compact else 13,MUTED,anchor='ra')
        put((x+14,y+(14 if compact else 20)),info,9 if compact else 11,MUTED,limit=width-2*pad-14)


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
    frame = history.frames[-1] if history.frames else None
    modern = frame is not None and frame.get('live_cone_decision') is not None
    origin = ((pad+plot_right)//2,plot_bottom-25)
    half = math.radians(HALF_ANGLE)
    extent = min(origin[1]-top-28,(plot_right-pad-80)/(2*math.sin(half)))
    scale = extent/MAX_FT
    if modern:
        origin, scale, plot_right, pad = model_plot_geometry((w,h))
        plot_bottom = origin[1]+25
        extent = scale*MAX_FT
    d.rounded_rectangle((pad,top,plot_right,plot_bottom),12,fill=PANEL,outline=GRID)

    def text(pos,s,px=12,color=INK,bold=False,anchor='la'):
        d.text(pos,s,font=face(px,bold),fill=color,anchor=anchor)

    def arc(radius, start=-HALF_ANGLE, end=HALF_ANGLE):
        n = max(2,math.ceil(abs(end-start)/1.5))
        return [polar_pixel(origin,scale,radius,start+(end-start)*i/n) for i in range(n+1)]

    def label(pos,value,color=INK,anchor='mm',px=12):
        box=d.textbbox(pos,value,font=face(px,True),anchor=anchor)
        d.rounded_rectangle((box[0]-3,box[1]-2,box[2]+3,box[3]+2),3,fill=PANEL)
        text(pos,value,px,color,True,anchor)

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
        lateral='Centered' if abs(side)<.5/12 else feet(abs(side))+(' R' if side>0 else ' L')
        if not modern or not compact:
            label((ox-8*sign,(ty+oy)//2),feet(forward)+' fwd',TEAL,'rm' if sign>0 else 'lm',11)
            label((tx+16*sign,ty),lateral,TEAL,'lm' if sign>0 else 'rm',11)
            direction = 'Near center' if point.get('status')=='near-center' else angle_text(angle)
            label((ox+sign*10,oy-13),direction,TARGET,'lm' if sign>0 else 'rm',11)
    elif assumed:
        x,y=polar_pixel(origin,scale,radius,0)
        if not modern or not compact:
            label((x+16,y),feet(radius)+' range',ASSUMED,'lm',11)
    if modern:
        for row in display['models']:
            if row['drawable']:
                _model_glyph(d,row['source'],cart_pixel(origin,scale,row['forward_ft'],row['right_ft']))
    if point and not beyond_view:
        if point.get('status')=='diagnostic':
            d.polygon([(tx,ty-6),(tx+6,ty),(tx,ty+6),(tx-6,ty)],outline=TARGET,width=2)
        else:
            d.ellipse((tx-6,ty-6,tx+6,ty+6),fill=TARGET,outline=BG,width=2)
    elif assumed:
        d.ellipse((x-10,y-7,x+10,y+7),fill=ASSUMED,outline=BG,width=2)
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
    if modern:
        _comparison_rail(d,(plot_right+pad,top,w-pad,plot_bottom),display)
    elif compact:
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
    if modern:
        footer_text = ('Blue center marker · Direction assumed' if assumed else
                       'Positions from the receiver midpoint')
        if w >= 730:
            footer_text += '     ·     Two-station geometry requires a measured station baseline'
    text((pad,h-7),footer_text,11,MUTED,False,'lb')
    return image
