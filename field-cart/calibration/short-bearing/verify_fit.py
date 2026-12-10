"""Recreate the frozen 6–16 ft fit and replay both held-out and fitted receiver windows."""
import argparse
from collections import defaultdict
from pathlib import Path
from statistics import mean, median
import math
import sys

HERE=Path(__file__).resolve().parent
PROFILE_ID="007c1bcc974dcf622b02cf93c9d8ba2f1af6da2b458e0b142f1e73a7fa44fc1e"
SHORT_ID="d0ec64a8fa73e4ab96e598bdc3517bb54d12612ad6be868b29405f90c53f87d6"
ARRAY_ID="b45a402b75a936dcf6955e7e102ab307e9a61c90022382490ffaefed6b7790cc"
DIGESTS={
    "training-observations.json": "13b0d8c2f418fb54268d99a8af48079441f91622b804160f6dc317cd351e1d8f",
    "held-out-observations.json": "56ea7e03714ded56f44a6dd9df348d818a88805a5ac5cccbe51c6fd1262134ef",
    "evaluation.json": "cf2428468df33a7fe8b0b283fe0ebbb95fe2337c4dfc710e059cdb9fe5be86bf",
    "short-profile.json": "ef279be2abee0c5f24a65924012a238dbfd4e56b9c5fa3860ce23f011d6edad0"
}

def check(condition,message):
    if not condition:
        raise ValueError(message)

def good(row):
    return [(g,p) for g,p in zip(row['groups'],row['phi']) if g and g.get('feature') is not None
            and p['phase_deg'] is not None and p['paired_strong'] and min(g['min_power_over_empty_db'])>=6
            and abs(g['range_ft']-p['range_ft'])<1e-5]


def fit(rows,store):
    coords=defaultdict(list)
    for row in rows:
        obs=good(row)
        if row['r'] is not None and len(obs)>=(1 if row['control'] else 3):
            coords[tuple(row['survey'])].append((row,obs))
    anchors=[]
    spread=[[],[]]
    for xy,observations in sorted(coords.items()):
        features=[[mean(g['feature'][k] for g,p in pairs) for k in range(2)] for row,pairs in observations]
        center=[mean(x[k] for x in features) for k in range(2)]
        phases=[median(p['phase_deg'] for g,p in pairs) for row,pairs in observations]
        for row,pairs in observations:
            for g,p in pairs:
                for k in range(2):spread[k].append((g['feature'][k]-center[k])**2)
        anchors.append(dict(r=mean(row['r'] for row,p in observations),angle=observations[0][0]['truth'],
            phase=median(phases),center_repeat_spread_deg=max(abs(ph-median(phases)) for ph in phases) if xy[1]==0 else 0.,
            feature=center,weight=.5 if all(row['control'] for row,p in observations) else 1.))
    # A within-mark scatter floor prevents treating a single quiet four-window group as a precise curve.
    scales=[max(floor,math.sqrt(mean(vals))) for floor,vals in zip([.75,.12],spread)]
    model=dict(schema='short-phase-array-v1',anchors=anchors,feature_scales=scales,range_ft=[6-1/24,16],
        cell_ft=2.9670655168254205,range_profile_id=PROFILE_ID,electrical_deadband_deg=8.,center_sigma=2.,
        center_angle_deg=5.,max_span_deg=15.,source_id=store.digest([(d['stage'],d['refs']) for d in rows]))
    model['id']=store.digest(model)
    return model



def matches(a,b):
    return a is None and b is None or a is not None and b is not None and math.isclose(a,b,abs_tol=1.e-8)

def metrics(values):
    emitted=[v for v in values if v["angle"] is not None]
    errors=[abs(v["angle"]-v["truth"]) for v in emitted]
    return dict(visits=len(values),positions=len(emitted),correct_side_or_center=sum(v["side"] for v in emitted),
                joint_passes=sum(v["joint"] for v in emitted),
                mean_absolute_error_deg=round(mean(errors),3) if errors else None)

def main(app):
    sys.path.insert(0,str(app))
    import numpy as np
    from radar import short_bearing as sb,store
    from radar.combined_bearing import load_profile
    from radar.phase_side_array import array_on_side
    data={}
    for name,identity in DIGESTS.items():
        data[name]=store.read(HERE/name)
        check(store.digest(data[name])==identity,f"Changed fixture: {name}")
    train=data["training-observations.json"]
    reserved=data["held-out-observations.json"]
    evaluation=data["evaluation.json"]
    model=fit(train,store)
    check(model["id"]==SHORT_ID and model==data["short-profile.json"]==sb.bundled_profile(),"Fit differs from bundled model")
    array=load_profile()
    check(array["id"]==ARRAY_ID,"Unexpected base array")
    keyed={r["stage"]:r for r in train+reserved}
    check(len(train)==16 and len(reserved)==13 and len(keyed)==29,"Fitting and held-out sessions overlap or are incomplete")
    check(set(evaluation["training"])=={r["stage"] for r in train},"Wrong training partition")
    expected={r["stage"]:r for r in evaluation["scores"]}
    check(len(expected)==27 and set(expected)=={r["stage"] for r in keyed.values() if not r["control"]},
          "Incorrect surveyed visits in evaluation")
    results={}
    for stage,record in expected.items():
        raw=keyed[stage]
        r=raw["r"]
        # Match the actual receiver pipeline, which delivers NumPy gain/coherence and power-margin pairs.
        native=[dict(g,feature=np.asarray(g["feature"]),min_power_over_empty_db=np.asarray(g["min_power_over_empty_db"]))
                if isinstance(g,dict) and g.get("feature") is not None else g for g in raw["groups"]]
        variants=dict(fixed=model,coord_excluded=fit([x for x in train if x["survey"]!=raw["survey"]],store))
        for split,rule in variants.items():
            out=sb._estimate(raw["groups"],raw["phi"],r,PROFILE_ID,rule)
            native_out=sb._estimate(native,raw["phi"],r,PROFILE_ID,rule)
            check(store.jsonable(out)==store.jsonable(native_out),f"{stage} native and JSON receiver inputs differ")
            truth=raw["truth"]
            datum=record["routes"][split]
            side=out["supported_side"]
            check(datum["phase_side"]==side and datum["votes"]==out["phase_side_votes"],f"{stage} phase side differs")
            learned=out["bearing_deg"]
            original=array_on_side(array,native,r,side)["bearing_deg"] if side is not None else None
            check(matches(learned,datum["learned_array"]) and matches(original,datum["original_array"]),f"{stage} angular fit differs")
            old=record["old_cone"]   # Field Cart 1.7.0 archived primary output, locked in evaluation.json.
            angle=next((x for x in (old,original,learned) if x is not None),None)
            other=next((x for x in (old,learned,original) if x is not None),None)
            check(matches(angle,datum["original_first"]) and matches(other,datum["learned_first"]),f"{stage} route differs")
            correct=angle is not None and (abs(angle)<=7 if abs(truth)<=7 else angle*truth>0)
            joint=correct and abs(angle-truth)<=7 and abs(r-math.hypot(*raw["survey"]))<=1
            results.setdefault(split,[]).append(dict(stage=stage,angle=angle,truth=truth,side=correct,joint=joint))
    held={r["stage"] for r in reserved if r["stage"]!="ext-02"}  # Same physical hold as ext-02:control.
    independent=[row for row in results["fixed"] if row["stage"] in held]
    print(f"Rebuilt short bearing {model['id']}")
    for name,values in (("Full fit, surveyed visits",results["fixed"]),("Independent placements excluded from fit",independent),
                        ("Test coordinate stripped from new fit",results["coord_excluded"])):
        print(name,metrics(values))

if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app",type=Path,default=HERE.parents[1],help="Field Cart source directory containing radar/")
    main(parser.parse_args().app.resolve())
