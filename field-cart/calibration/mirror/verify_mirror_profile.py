"""Rebuild the short-arc extension from archived JSON using Python's standard library."""
import argparse
import copy
import hashlib
import json
import math
from pathlib import Path


def digest(o):
    return hashlib.sha256(json.dumps(o,sort_keys=True,separators=(",",":"),allow_nan=False).encode()).hexdigest()


def read(p):
    obj=json.loads(p.read_text(encoding="utf-8-sig"))
    if obj["id"]!=digest({k:v for k,v in obj.items() if k!="id"}):
        raise ValueError(f"Invalid ID in {p}")
    return obj


def rebuild(base,policy,source):
    if base["id"]!=policy["prior_mesh"]:
        raise ValueError("Policy refers to a different parent mesh")
    m=copy.deepcopy(base);m.pop("id")
    for side in ("left","right"):
        d=source[side]
        if d["kind"]!="live" or d["session"]!=policy["stages"][side] or d["range_profile_id"]!=m["range_profile_id"]:
            raise ValueError("Unexpected training source")
        forward,right=policy["outer_offsets_ft"][side];radius=math.hypot(forward,right);cell=m["gates"]["max_range_span_ft"]
        if len(d["rows"])!=4 or len({w for row in d["rows"] for w in row["windows"]})!=16:
            raise ValueError("Training requires four separate recorded groups")
        rows=[g for g in d["rows"] if g["feature"] is not None and min(g["min_power_over_empty_db"])>=6 and abs(g["range_ft"]-radius)<=cell/2]
        n=len(rows);rs=[g["range_ft"] for g in rows]
        if n<3 or max(rs)-min(rs)>cell:raise ValueError("Insufficient same-range training evidence")
        axes=list(zip(*(g["feature"] for g in rows)))
        name="short_outer_"+side
        m["anchors"].append(dict(name=name,bearing_deg=math.degrees(math.atan2(right,forward)),survey_radius_ft=radius,
            radar_radius_ft=sum(rs)/n,feature=[sum(x)/n for x in axes],group_range_ft=[min(rs),max(rs)],group_count=n,
            feature_min=[min(x) for x in axes],feature_max=[max(x) for x in axes],
            min_power_over_blank_db=min(min(g["min_power_over_empty_db"]) for g in rows),source_ids=[d["id"],policy["id"]],
            source_sessions=[d["session"]],quality="One measured outer visit; independent re-placement needed for angle accuracy",tentative_only=True))
        m["training_sessions"].append(d["session"])
        ix={a["name"]:j for j,a in enumerate(m["anchors"])}
        lower,inner,upper=ix["near_"+side],ix["short_"+side],ix["middle_left" if side=="left" else "mid_right"]
        m["triangles"].extend([[lower,inner,ix[name]],[inner,upper,ix[name]]])
    m.update(parent_mesh_id=policy["prior_mesh"],outer_training_policy_id=policy["id"],
             status="Experimental; two outer marks extend the short arc, with original uncertainty and family gates")
    m["training_sessions"].sort();m["id"]=digest(m)
    return m


def main():
    here=Path(__file__).resolve().parent
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--base",type=Path,default=here/"parent-mesh.json",help="13-anchor parent mesh JSON")
    p.add_argument("--receipts",type=Path,default=here)
    p.add_argument("--mesh",type=Path,default=here/"mesh.json")
    p.add_argument("--routed",type=Path,help="Optional final combined model JSON")
    args=p.parse_args();base=read(args.base);root=args.receipts;policy=read(root/"policy.json")
    sources={x:read(root/(x+"-live-features.json")) for x in ("left","right")}
    rebuilt=rebuild(base,policy,sources)
    if rebuilt!=read(args.mesh):raise ValueError("Candidate differs from archived measured inputs")
    if args.routed:
        final=read(args.routed)
        sub={k:v for k,v in final.items() if k not in ("id","mesh_id","routing","far_rule")}
        if digest(sub)!=rebuilt["id"] or final["mesh_id"]!=rebuilt["id"]:raise ValueError("Final profile uses a different mesh")
        far=final["far_rule"]
        if far["id"]!=digest({k:v for k,v in far.items() if k!="id"}):raise ValueError("Far calibration integrity failure")
        print("Verified routed profile",final["id"])
    print("Verified measured mesh",rebuilt["id"],len(rebuilt["anchors"]),"anchors",len(rebuilt["triangles"]),"triangles")

if __name__=="__main__":main()
