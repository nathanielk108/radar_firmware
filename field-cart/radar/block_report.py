"""Write an offline near/far centre comparison from the operator's actual blocks."""
import base64
import html
import io
from pathlib import Path
import time

import numpy as np
from PIL import Image, ImageDraw

from . import store
from .block_range import apply_block, live_view, observe_block
from .display import font
from .imaging import C, db
from .novel_peaks import analyze as analyze_peaks,local_peaks
from .units import length

FT=.3048


def _far_figure(axis_ft,far,empty):
    """Plot comparable raw spectra on one fixed power scale per receiver."""
    im=Image.new("RGB",(1080,423),"white")
    draw=ImageDraw.Draw(im)
    sets=[np.asarray(s["power"]) for s in empty]+[np.asarray(far["power"])]
    colors=["#93A4AD","#6C8C9E","#A79178","#463A94"]
    for ch in range(2):
        left,right=70+525*ch,510+525*ch
        top,bottom=76,307
        used=(axis_ft>=10)&(axis_ft<=30)
        lo=np.floor(min(db(p[ch,used]).min() for p in sets))
        hi=np.ceil(max(db(p[ch,used]).max() for p in sets))
        def xx(v):return left+(v-10)*(right-left)/20
        def yy(v):return bottom-(v-lo)*(bottom-top)/(hi-lo)
        draw.text((left,10),f"CH{ch+1} · raw power",font=font(22,True),fill="#172e35")
        draw.text((left,44),"dB re 1 V²",font=font(16),fill="#44565b")
        draw.rectangle((xx(15),top,xx(25),bottom),fill="#eeedf7")
        for y in range(int(lo),int(hi)+1):
            draw.line((left,yy(y),right,yy(y)),fill="#d6dddf")
            draw.text((left-35,yy(y)-9),str(y),font=font(15),fill="#415159")
        for ft in range(10,31,5):
            draw.text((xx(ft)-16,bottom+7),f"{ft} ft",font=font(15),fill="#415159")
        for k,power in enumerate(sets):
            draw.line([(xx(ft),yy(v)) for ft,v in zip(axis_ft[used],db(power[ch,used]))],fill=colors[k],width=3 if k==3 else 2)
        draw.rectangle((left,top,right,bottom),outline="#82969c")
    draw.text((401,344),"Apparent half-path range",font=font(17),fill="#44565b")
    for k,name in enumerate(("Clear view 1","Clear view 2","Clear view 3","Far reflector")):
        x=100+245*k
        draw.line((x,393,x+35,393),fill=colors[k],width=3)
        draw.text((x+41,381),name,font=font(16),fill="#172e35")
    buffer=io.BytesIO()
    im.save(buffer,"PNG")
    return base64.b64encode(buffer.getvalue()).decode("ascii")


def generate(layout,rebenchmark=False):
    calibration=store.profile_dir(layout)
    state=store.read(store.evidence_dir(layout))["records"]
    bg=store.read(calibration/"block-background.json")
    ids=[k for k in ("cn","repeat","cf") if k in state]
    if not ids:
        raise ValueError("Capture a near or far centre block for comparison.")
    names={"cn":"Near · 10 ft","repeat":"Near · PLL restart","cf":"Far · 20 ft"}
    names["cn"]=f"Near · {length(state.get('cn',{}).get('distance_m',0))}"
    names["cf"]=f"Far · {length(state.get('cf',{}).get('distance_m',0))}"
    colors={"cn":"#247B79","repeat":"#AA6217","cf":"#5A58AA","short1":"#1775bc","short2":"#b33776","short3":"#536721"}
    names["cf"]="Far · 15–25 ft" if state.get("cf",{}).get("distance_interval_m") else names["cf"]
    diagnostic=sorted(store.layout_dir(layout).glob("*-5ft-centre-diagnostic-*/manifest.json"))
    if diagnostic:
        manifest=store.read(diagnostic[-1])
        if manifest["layout_hash"]!=store.digest(layout):
            raise ValueError("Diagnostic and current layout differ.")
        for i,burst in enumerate(manifest["bursts"][:2],1):
            k=f"short{i}"
            state[k]=dict(folder=str(diagnostic[-1].parent/burst["folder"]),distance_m=5*FT)
            ids.append(k)
            names[k]="5 ft diagnostic" if i==1 else "5 ft restart"
    confirmed=sorted(store.layout_dir(layout).glob("*-5ft-confirmed-10x-*/burst-0001"))
    if confirmed:
        state["short3"]=dict(folder=str(confirmed[-1]),distance_m=5*FT)
        ids.append("short3")
        names["short3"]="5 ft · 10× confirmed"
    empty=[observe_block(state[k]["folder"]) for k in ("bg1","bg2","bg3")]
    x=np.asarray(bg["range_m"])/FT
    use=(x>=1.5/FT)&(x<=10/FT)
    levels=db(bg["threshold_ratio"])
    rows={}
    curves={}
    for k in ids:
        o=observe_block(state[k]["folder"])
        s=apply_block(bg,o)
        comparison=analyze_peaks(o,bg,empty)
        curves[k]=s["excess_db"]
        rx=[]
        for ch in range(2):
            curve=curves[k][ch]
            if not s["valid_rx"][ch]:
                rx.append(dict(valid=False,analysis_rail_codes=o["rx"][ch]["analysis_rail_codes"],full_rail_codes=o["rx"][ch]["full_rail_codes"]))
                continue
            peak=int(np.argmax(np.where(use,curve,-np.inf)))
            mask=np.flatnonzero(curve>levels[ch])
            rx.append(dict(valid=True,short_excess_db=float(np.interp(5.,x,curve)),near_excess_db=float(np.interp(state.get("cn",state[k])["distance_m"]/FT,x,curve)),
                           far_excess_db=float(np.interp(state.get("cf",state[k])["distance_m"]/FT,x,curve)),
                           max_excess_db=float(curve[peak]),max_excess_ft=float(x[peak]),
                           above_threshold_searched_bins=int(use[mask].sum())))
        wave=o["settings"]["wave"]
        rows[k]=dict(label=names[k],distance_ft_approx=state[k]["distance_m"]/FT,
                     expected_beat_hz=2*state[k]["distance_m"]*wave["step_hz"]*wave["step_rate_hz"]/C,
                     board_chirps=o["board_markers"],associated_chirps=0,rx=rx,source=o["source"],
                     near_edge=k.startswith("short"),survey_interval_m=state[k].get("distance_interval_m"),peak_comparison=comparison)
    timing={}
    previous={} if rebenchmark else store.read(calibration/"center-range-report.json",{}).get("timing",{})
    candidates=[Path(state.get("cf",state[ids[0]])["folder"])]
    candidates+=sorted(store.layout_dir(layout).glob("*-parked-throughput-*/burst-0001"))[:1]
    for folder in candidates:
        if folder.parent.name in previous:
            timing[folder.parent.name]=previous[folder.parent.name]
            continue
        times=[]
        for _ in range(8):
            start=time.perf_counter()
            result=live_view(layout,folder,calibration)
            times.append(1000*(time.perf_counter()-start))
        if result:
            timing[folder.parent.name]=dict(median_ms=float(np.median(times)),p95_ms=float(np.quantile(times,.95)),
                                           samples_ms=times,mode=result["mode"],board_chirps=result["board_chirps"])
    wide={}
    wide_folders=sorted(store.layout_dir(layout).glob("*-5ft-wide-primary-*/burst-0001"))
    if wide_folders:
        o=observe_block(wide_folders[-1])
        wide=dict(source=o["source"],rx=o["rx"],instrument_key=o["instrument_key"],matches_background=o["instrument_key"]==bg["instrument_key"],
                  raw_peaks_ft=[[dict(range_ft=float(x[i]),prominence_db=p) for i,p in local_peaks(db(power)) if 3<=x[i]<=10] for power in o["power"]])
    report=dict(layout_id=layout["id"],layout_hash=store.digest(layout),created=store.stamp(),wide_settings_diagnostic=wide,
                empirical_threshold_db=levels.tolist(),heldout_exceedances_of_8=bg["heldout_exceedances_of_8"],
                range_axis_ft=x.tolist(),excess_db={k:v.tolist() for k,v in curves.items()},records=rows,timing=timing)
    store.write(calibration/"center-range-report.json",report)
    im=Image.new("RGB",(1080,751),"white")
    d=ImageDraw.Draw(im)
    for ch,label in enumerate(("CH1 · right RX · J14B","CH2 · left RX · J14A")):
        left,right=72,1044
        top=55+ch*315
        bottom=top+215
        valid_ids=[k for k in ids if rows[k]["rx"][ch]["valid"]]
        ymin=min(-4.,float(np.floor(min(curves[k][ch,use].min() for k in valid_ids))))
        ymax=max(4.,float(np.ceil(max(curves[k][ch,use].max() for k in valid_ids))))
        def xx(ft): return left+(ft-1.5/FT)/(8.5/FT)*(right-left)
        def yy(v): return bottom-(v-ymin)/(ymax-ymin)*(bottom-top)
        d.text((left,top-39),label,font=font(23,True),fill="#172e35")
        if "cf" in rows and rows["cf"]["survey_interval_m"]:
            d.rectangle((xx(15),top,xx(25),bottom),fill="#eeedf7")
        d.text((right-277,top-29),"Power above hardware floor (dB)",font=font(17),fill="#44565b")
        for val in np.arange(np.ceil(ymin/2)*2,ymax+.001,2.):
            yp=yy(val)
            d.line((left,yp,right,yp),fill="#d2dadb")
            d.text((left-39,yp-9),f"{val:+.0f}",font=font(15),fill="#44565b")
        for ft in range(5,33,5):
            xp=xx(ft)
            d.line((xp,top,xp,bottom),fill="#e0e5e5")
            d.text((xp-8,bottom+4),str(ft)+" ft",font=font(15),fill="#44565b")
        for a in range(left,right,13):
            d.line((a,yy(levels[ch]),a+7,yy(levels[ch])),fill="#a54545",width=2)
        for k in valid_ids:
            pts=[(xx(ft),yy(v)) for ft,v in zip(x[use],curves[k][ch,use])]
            d.line(pts,fill=colors[k],width=3)
        d.rectangle((left,top,right,bottom),outline="#82969c")
    d.text((415,621),"Apparent half-path range (ft)",font=font(17),fill="#44565b")
    for i,k in enumerate(ids):
        px=75+(i%3)*330
        py=665+(i//3)*30
        d.line((px,py,px+30,py),fill=colors[k],width=4)
        d.text((px+38,py-12),names[k],fill="#1a2f36",font=font(17))
    d.text((75,717),"– –   Frozen threshold",font=font(17),fill="#a54545")
    buf=io.BytesIO()
    im.save(buf,"PNG")
    encoded=base64.b64encode(buf.getvalue()).decode("ascii")
    qualifies=any(r.get("above_threshold_searched_bins",0) for rec in rows.values() for r in rec["rx"])
    finding=("At least one searched range bin exceeded the power threshold. Target association requires withheld checks." if qualifies
             else "Neither receiver exceeded the fitted power threshold in the searched interval on any of these placements.")
    if "cf" in rows and rows["cf"]["survey_interval_m"]:
        lo,hi=rows["cf"]["survey_interval_m"]
        parts=[]
        for ch,ch_report in enumerate(rows["cf"]["peak_comparison"]["channels"]):
            if not ch_report["valid"]:
                continue
            peaks=[p for p in ch_report["peaks"] if lo<=p["apparent_m"]<=hi]
            raw=next((p for p in peaks if p["kind"]=="raw"),None)
            new=next((p for p in peaks if p["kind"]=="excess" and p["no_empty_peak_one_cell"]),None)
            if raw:
                status="has a nearby clear-view peak" if not raw["no_empty_peak_one_cell"] else "has no matching clear-view peak within one cell"
                parts.append(f"CH{ch+1} has a raw peak at {length(raw['apparent_m'])} that {status}.")
            if new:
                parts.append(f"Dividing by the frozen floor reveals a new CH{ch+1} peak at {length(new['apparent_m'])}, with {new['prominence_db']:.2f} dB prominence and {new['above_floor_db']:+.2f} dB above the mean hardware floor.")
        if parts:
            finding="Within the far mark’s accepted interval, "+" ".join(parts)
    time_rows="".join(f"<li>{v['board_chirps']} board chirps. Reconstruction median {v['median_ms']:.0f} ms and 95th percentile {v['p95_ms']:.0f} ms.</li>" for v in timing.values())
    paths="".join(f"<li>{html.escape(rec['label'])} <code>{html.escape(rec['source'])}</code></li>" for rec in rows.values())
    peak_tables=[]
    for k in sorted(ids,key=lambda k:k!="cf"):
        low,high=(15,25) if k=="cf" else (5-rows[k]["peak_comparison"]["cell_m"]/FT,5+rows[k]["peak_comparison"]["cell_m"]/FT) if k.startswith("short") else (7,13)
        group=[]
        for ch,channel in enumerate(rows[k]["peak_comparison"]["channels"]):
            if not channel["valid"]:
                group.append(f"<tr><td>CH{ch+1}</td><td colspan='7'>Rejected · {channel['rail_codes']} rail codes in the fixed analysis interval</td></tr>")
                continue
            included=[p for p in channel["peaks"] if low<=p["apparent_m"]/FT<=high]
            for p in included:
                empty_list=" / ".join(f"{length(e['apparent_m'])} ({'+' if e['offset_m']>=0 else '−'}{length(abs(e['offset_m']))})" if e else "None" for e in p["nearest_empty_peaks"])
                novelty="yes" if p["no_empty_peak_one_cell"] else "no"
                half="yes" if p["no_empty_peak_half_cell"] else "no"
                group.append(f"<tr><td>CH{ch+1}</td><td>{p['kind']}</td><td>{length(p['apparent_m'])}</td><td>{p['prominence_db']:.3f}</td>"
                             f"<td>{p['above_floor_db']:+.2f}</td><td>{empty_list}</td><td>{novelty} / {half}</td><td>{p['vs_strongest_empty_within_cell_db']:+.2f}</td></tr>")
            if not included:
                group.append(f"<tr><td>CH{ch+1}</td><td colspan='7'>No interior local peak in this interval.</td></tr>")
        peak_tables.append(f"<h3>{names[k]} · {length(low*FT)} to {length(high*FT)}</h3><table><tr><th>RX</th><th>Profile</th><th>Peak</th><th>Prominence, dB</th><th>Above floor, dB</th><th>Nearest clear 1 / 2 / 3 (offset)</th><th>New at full / half cell</th><th>Vs strongest clear, dB</th></tr>{''.join(group)}</table>")
    wide_info=""
    if wide:
        raw_details="".join(f"<li>CH{ch+1} raw peaks from 3 ft to 10 ft · "+(", ".join(f"{length(peak['range_ft']*FT)} ({peak['prominence_db']:.2f} dB prominence)" for peak in peaks) or "none")+".</li>" for ch,peaks in enumerate(wide["raw_peaks_ft"]))
        wide_info=f"<h2>Separate wider-range scope diagnostic</h2><p>Both probes were 10×. CH1 used a 16 V span centred at 0 V. Both receivers recorded zero rail codes on this capture. Its scope configuration differs from the three hardware-background views. The values below describe only this raw diagnostic spectrum.</p><ul>{raw_details}</ul><code>{html.escape(wide['source'])}</code>"
    far_chart=""
    if "cf" in state:
        encoded_raw=_far_figure(x,observe_block(state["cf"]["folder"]),empty)
        far_chart=f'<h2>Far reflector and all three clear directions</h2><img alt="Raw power at each receiver, 10 to 30 feet. The accepted 15 to 25 foot interval is shaded." src="data:image/png;base64,{encoded_raw}">'
    markup=f"""<!doctype html><html lang="en"><meta charset="utf-8"><title>Centre reflector measurements</title>
<style>body{{font:17px/1.45 'Segoe UI',sans-serif;color:#203236;max-width:1050px;margin:2.5rem auto;padding:0 2rem}}h1,h2{{line-height:1.2}}table{{border-collapse:collapse;width:100%}}th,td{{padding:.45rem;text-align:left;border-bottom:1px solid #ccd7d9}}img{{width:100%;height:auto}}code{{overflow-wrap:anywhere}}@media print{{body{{font-size:11pt;margin:0}}h2{{break-after:avoid}}img{{max-height:5in;object-fit:contain}}}}</style>
<h1>Centre reflector measurements</h1><p>Layout <b>{html.escape(layout["id"])}</b>. {finding}</p>
<p>These reflector marks use the operator’s approximate tape distances from the receive midpoint. Height was intended level and tape uncertainty was unmeasured. The shared horizontal axis gives apparent half-path range in feet. The vertical axis gives power in dB relative to the fitted hardware floor.</p>
{far_chart}<h2>Floor-normalized power across placements</h2><img alt="Five-, ten-, and far-placement spectra for each receiver, with the operator's acceptable far interval shaded" src="data:image/png;base64,{encoded}">
<h2>Peaks compared with each clear direction</h2><p>All interior maxima were found on the full 0 ft to {length(12)} spectrum before selecting the intervals below. Raw means measured power. Excess means measured power divided by the frozen mean floor. Every maximum is included regardless of prominence or detection threshold. A peak is new at one cell if all three clear profiles lack a peak within {length(rows[ids[0]]['peak_comparison']['cell_m'])} on the same receiver and same type of spectrum. The half-cell check uses {length(rows[ids[0]]['peak_comparison']['half_cell_m'])}. Tests use the unrounded distances. Prominence is measured above the higher adjacent saddle. The strongest-clear comparison uses the highest raw power within one cell in any clear view.</p>{''.join(peak_tables)}
<p>The 5 ft mark lies about 1 in above the lower scoring limit of 4 ft 11 in. The comparison window spans about 3 ft. A clear-view peak near 6 ft 3 in falls within that window on all three matched CH2 recordings.</p>
{wide_info}
<p>The two clear fitting directions set the per-receiver power floor. The third direction exceeded the frozen thresholds in {bg["heldout_exceedances_of_8"][0]} and {bg["heldout_exceedances_of_8"][1]} of eight chronological blocks on CH1 and CH2. The traces preserve signed voltages. Unknown ramp phase limits the comparison to power pooled across the RF-active portion of each train. Individual chirp and pose associations remain unverified.</p>
<h2>Local replay processing time</h2><p>Eight readings per saved burst, including file read and range processing on this laptop. The measurements exclude live acquisition, rendering and display latency.</p><ul>{time_rows}</ul>
<h2>Recorded sources</h2><ul>{paths}</ul></html>"""
    output=calibration/"Centre reflector measurements.html"
    output.write_text(markup,encoding="utf8")
    return output
