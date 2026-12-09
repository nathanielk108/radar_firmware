"""Offline electrical phase side check. No angle estimation or point creation."""
import json
import sys
from pathlib import Path
from verify_mirror_profile import digest,read

HERE=Path(__file__).resolve().parent

def valid(row):
    return row.get("feature") is not None and min(row["min_power_over_empty_db"])>=6 and row.get("phase_aligned",0)>=3 and row.get("phase_deg") is not None

def freeze(root):
    refs={k:read(root/(k+".json")) for k in ("left-live-features","right-live-features","old10-left-features","old10-center-features","old10-right-features")}
    left=[g for name in ("left-live-features","old10-left-features") for g in refs[name]["rows"] if valid(g)]
    right=[g for name in ("right-live-features","old10-right-features") for g in refs[name]["rows"] if valid(g)]
    center=refs["old10-center-features"]["rows"][0]
    radii=[g["range_ft"] for g in [*left,*right,center]]
    def bounds(xs):return [min(xs),max(xs)]
    r=dict(schema="training-only-empirical-electrical-phase-side-v1",calibration_ids={k:v["id"] for k,v in refs.items()},
       range_ft=bounds(radii),center_electrical_deg=bounds(center["phase_by_record_deg"]),left_electrical_deg=bounds([g["phase_deg"] for g in left]),
       right_electrical_deg=bounds([g["phase_deg"] for g in right]),range_cell_ft=read(root/"mesh.json")["gates"]["max_range_span_ft"],
       rule="Group requires >=6 dB on each RX, an independently selected paired range within observed calibration min/max, >=3 aligned windows, in measured phase envelope of one side and outside the centered/opposite envelope. To emit a visit side require 3 separate group votes, same sign, max one cell span among strong returns, no opposite votes; any fourth strong group must lie within the trained radial region and one cell. Never produces bearing or coordinates. Single-site preliminary check.",outputs_location=False)
    r["id"]=digest(r)
    with (root/"phase-side-rule.json").open("x",encoding="utf8") as f:json.dump(r,f,indent=2,allow_nan=False)
    print("Offline side rule",r["id"])

def score_phase(rows,r):
    def inside(q,b):return b[0]-1e-8<=q<=b[1]+1e-8
    votes=[]
    for g in rows:
        if not valid(g) or not inside(g["range_ft"],r["range_ft"]):votes.append(None);continue
        e=g["phase_deg"]
        left,right=(inside(e,r[side+"_electrical_deg"]) for side in ("left","right"))
        votes.append("left" if left and not right and not inside(e,r["center_electrical_deg"]) else
                     "right" if right and not left and not inside(e,r["center_electrical_deg"]) else None)
    strong=[g["range_ft"] for g in rows if g.get("min_power_over_empty_db") and min(g["min_power_over_empty_db"])>=6 and g["range_ft"] is not None]
    side=None
    if len(rows)==4 and strong and all(inside(x,r["range_ft"]) for x in strong) and max(strong)-min(strong)<=r["range_cell_ft"]:
        for k in ("left","right"):
            if votes.count(k)>=3 and all(x is None or x==k for x in votes):side=k
    return dict(group_votes=votes,visit_side=side,location=None)

if __name__=="__main__" and sys.argv[1:]==["freeze"]:freeze(HERE)
