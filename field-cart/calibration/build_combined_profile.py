"""Build the portable experimental single-reflector bearing mesh from closed calibration receipts."""
import argparse
import hashlib
import json
import math
from pathlib import Path, PureWindowsPath
import pprint
import sys

import numpy as np


WORK = Path(__file__).resolve().parent
DEFAULT_LAYOUT = Path.home() / "Documents/radar-field-data/cart-j14-right-left"
DEFAULT_APP = WORK.parent


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def read(path, verified=True):
    obj = json.loads(path.read_text(encoding="utf-8-sig"))
    if verified and obj.get("id") != digest({k: v for k, v in obj.items() if k != "id"}):
        raise ValueError(f"Source receipt integrity failure: {path}")
    return obj


def usable(group, receipt, survey):
    f = group.get("features")
    return bool(f and f.get("covariance_feature") is not None and group["range_agrees_with_control"] is not False
                and abs(group["range_ft"] - survey["nominal_range_ft"]) <= receipt["measured_cell_ft"] / 2
                and min(f["min_power_over_stronger_empty_db"]) >= 6)


def same_profile(obj, expected):
    if obj["range_profile_id"] != expected:
        raise ValueError("A source has an incompatible parked-range calibration")


def feature(row):
    return [row["cross_relation"][3], float(np.arctanh(np.clip(row["group"][3], 0., .9999)))]


def build(layout, work, app):
    sys.path.insert(0, str(app.absolute()))
    from radar._bearing_field_profile import PROFILE as blank
    if blank["id"] != digest({k: v for k, v in blank.items() if k != "id"}):
        raise ValueError("Packaged empty covariance integrity failure")
    cal = layout / "calibration"
    middle = cal / "bearing-training-multirange"
    ext = layout / "field-supplements/range-extension-after-blind-02"
    feats = ext / "angle-features"
    saved = read(middle / "candidate-v1.json")
    same_profile(saved, blank["range_profile_id"])
    rp = saved["range_profile_id"]
    if saved["baseline_long_candidate_id"] != blank["model_id"]:
        raise ValueError("Middle mesh and empty covariance use different training baselines")
    anchors, group_samples, excluded, audits = {}, {}, {}, {}

    def add(tag, angle, true_r, rows, source_ids, sessions, quality, tentative):
        powers = [min(row[2]) for row in rows]
        if not rows or min(powers) < 6 or not np.isfinite([x[0] for x in rows]).all():
            raise ValueError("Unusable training measurement: " + tag)
        x = np.array([row[0] for row in rows])
        radii = [float(row[1]) for row in rows]
        anchors[tag] = dict(name=tag, bearing_deg=float(angle), survey_radius_ft=float(true_r),
                            radar_radius_ft=float(np.mean(radii)), feature=x.mean(axis=0).tolist(),
                            group_range_ft=[min(radii), max(radii)], group_count=len(rows),
                            feature_min=x.min(axis=0).tolist(), feature_max=x.max(axis=0).tolist(),
                            min_power_over_blank_db=float(min(powers)), source_ids=list(source_ids),
                            source_sessions=sorted(set(sessions)), quality=quality, tentative_only=tentative)
        group_samples[tag] = rows

    short_dir = cal / "bearing-training-10ft"
    short_files = {"left":"left-from-revealed-blind-01", "center":"raised-center", "right":"right"}
    for side, stem in short_files.items():
        data = read(short_dir / (stem + ".json"))
        same_profile(data, rp)
        old = saved["anchors"]["near_" + side]
        assert old["provenance_id"] == data["id"]
        groups = [(g["feature"], g["measured_range_ft"], g["weakest_dual_power_over_blank_db"]) for g in data["groups"]]
        name = "short_" + side
        add(name, data["nominal_angle_deg"], data["nominal_range_ft"], groups, [data["id"]],
            [PureWindowsPath(g["window_ids"][0]).parent.parent.name for g in data["groups"]],
            "Single four-window prior control visit" if side == "center" else "One surveyed four-group visit",
            side == "center")
        assert np.allclose(anchors[name]["feature"], old["feature"])

    measured_mid = read(middle / "observed-blind-02.json")
    same_profile(measured_mid, rp)
    assert saved["source_observation_id"] == measured_mid["id"]
    add("mid_right", measured_mid["nominal_survey_bearing_deg"], measured_mid["nominal_survey_radius_ft"],
        [(g["feature"], g["radar_range_ft"], g["min_receiver_power_over_both_empty_db"]) for g in measured_mid["group_features"]],
        [measured_mid["id"], measured_mid["input_feature_score_id"], measured_mid["survey"]["id"]],
        [PureWindowsPath(measured_mid["live_source"]).name], "Approximate survey revealed after the original blind prediction; right-side vertex only", False)

    observations = read(work / "bearing-live-complex.json", False)
    original = read(work / "bearing-field.json", False)
    long = read(work / "bearing-repeatability-frozen.json")
    same_profile(long, rp)
    for side in ("left", "center", "right"):
        stages = (side, "center-repeat") if side == "center" else (side,)
        old = saved["anchors"]["far_" + side]
        groups = [(feature(g), g["estimate_ft"], g["min_power_over_empty_db"]) for stage in stages for g in observations[stage]]
        name = "middle_" + side
        add(name, old["bearing_deg"], old["survey_radius_ft"], groups, [long["id"], digest(observations)],
            [PureWindowsPath(original[s]["live"]).name for s in stages],
            "Equal weight to the two independent center visits" if side == "center" else "One surveyed four-group visit", False)
        assert all(len(observations[s]) == 4 for s in stages)
        assert np.allclose(anchors[name]["feature"], old["feature"]) and math.isclose(anchors[name]["radar_radius_ft"], old["radar_radius_ft"])

    for series, entries in {"near":(("center",1),("left",2),("right",3)),
                            "far":(("center",4),("left",5),("right",6))}.items():
        training = read(feats / (series+"-training.json"))
        assessment = read(feats / (series+"-assessment.json"))
        assert assessment["training_id"] == training["id"]
        audits[series] = dict(training_id=training["id"], assessment_id=assessment["id"],
                               same_placement_checks=assessment["same_placement_other_session"],
                               independent_bearing_qualified=False)
        for side, number in entries:
            stage = f"ext-{number:02d}"
            survey = read(ext / (stage+"-survey.json"), False)
            merged = read(ext / (stage+"-locked.json"))
            assert survey["score_id"] == merged["id"] and not merged["tape_used_in_detector"]
            kind = training["curves"]["mixed"]["training_session_kinds"][stage]
            rec = read(feats / f"{stage}-{kind}.json")
            same_profile(rec, rp)
            assert rec["id"] == training["source_feature_ids"][f"{stage}-{kind}"] and rec["range_receipt_id"] == merged["id"]
            assert not rec["tape_used_in_detector"] and sorted(rec["matched_empty_sources"]) == sorted(PureWindowsPath(s).name for s in blank["empty_sessions"])
            groups = [(g["features"]["covariance_feature"], g["range_ft"], g["features"]["min_power_over_stronger_empty_db"])
                      for g in rec["groups"] if usable(g, rec, survey)]
            note = {"ext-01":"Separate same-placement center group disagreed on bearing",
                    "ext-02":"Separate single four-window control; all four live groups selected the wrong range",
                    "ext-03":"Three of four live groups; separate control lacked paired target"}.get(stage, "One surveyed four-group live visit; separate same-placement controls available")
            name = series+"_"+side
            add(name, survey["nominal_bearing_deg"], survey["nominal_range_ft"], groups,
                [rec["id"], merged["id"], digest(survey)], [rec["session"]], note, series == "near")
            assert np.allclose(anchors[name]["feature"], training["per_mark"][stage][kind]["feature_mean"])
            if stage == "ext-02":
                bad = read(feats / "ext-02-live.json")
                excluded[bad["session"]] = dict(source_id=bad["id"], reason=note, selected_ranges_ft=[g["range_ft"] for g in bad["groups"]])

    names = list(anchors)
    faces = [tuple(s.replace("near_", "short_").replace("far_", "middle_") for s in tri) for tri in saved["triangles"]]
    # Angular sectors stay bounded by the measured marks at adjacent ranges.
    for lower, upper in (("near","short"),("middle","far")):
        for left, right in (("left","center"),("center","right")):
            lo, hi, ul, ur = (lower+"_"+left,lower+"_"+right,upper+"_"+left,upper+"_"+right)
            faces.extend([(lo,hi,ur),(lo,ur,ul)])
    # The far center measured a shorter radius than both wings. Its outer cap
    # is entirely enclosed by these three measured positions.
    faces.append(("far_left","far_right","far_center"))
    cell = float(rec["measured_cell_ft"])
    profile = dict(schema="combined-measured-triangle-bearing-v1", status="experimental; no independent validation of combined fit",
                   range_profile_id=rp, empty_profile_id=blank["id"], layout_hash=blank["layout_hash"],
                   feature_names=["excess CH1/CH2 power ratio dB","Fisher transformed empty-corrected coherence magnitude"],
                   coordinate_system="Feet from RX midpoint, bearing in degrees positive to cart right",
                   anchors=list(anchors.values()), triangles=[[names.index(n) for n in tri] for tri in faces],
                   inverse_cov=saved["inverse_cov"], metric_source_id=long["id"], middle_mesh_id=saved["id"],
                   gates=dict(min_signal_over_blank_db=6.,max_range_span_ft=cell,max_off_curve=3.,
                              max_extrapolated_angle_deg=5.,competing_prediction_deg=5.,competing_distance_difference=1.,agreement_deg=5.,
                              min_groups_in_family=3,groups_per_visit=4,windows_per_group=4),
                   range_domain_ft=[min(a["radar_radius_ft"] for a in anchors.values()),max(a["radar_radius_ft"] for a in anchors.values())],
                   operating_conditions="One stationary receiver-height reflector; cart parked, unchanged RF rig and matched paired range; each group has four complete clipped-free windows",
                   interpolation="Piecewise linear in measured radar radius and surveyed bearing. Intersect each measured triangle at the observed radar radius. No radial or sector extrapolation.",
                   uncertainty="Within-placement repeatability and nearest-feature residual only; no calibrated accuracy interval. Near anchors are tentative. Interior right mark is an approximate survey; leftward interpolation there has no same-range mirror mark.",
                   excluded_training_sessions=excluded, local_assessments=audits,
                   training_sessions=sorted({s for a in anchors.values() for s in a["source_sessions"]}))
    profile["id"] = digest(profile)
    return profile, group_samples


def emit(path, text):
    if path.is_file():
        if path.read_text(encoding="utf8") != text:
            raise FileExistsError(f"Different frozen file already exists: {path}")
        return
    with path.open("x",encoding="utf8") as handle:
        handle.write(text)


def main():
    args=argparse.ArgumentParser(description=__doc__)
    args.add_argument("--layout",type=Path,default=DEFAULT_LAYOUT)
    args.add_argument("--work",type=Path,default=WORK)
    args.add_argument("--app-source",type=Path,default=DEFAULT_APP)
    args.add_argument("--out",type=Path,default=WORK/"combined-bearing")
    cfg=args.parse_args()
    profile,_=build(cfg.layout,cfg.work,cfg.app_source)
    cfg.out.mkdir(parents=True,exist_ok=True)
    emit(cfg.out/"combined-profile.json",json.dumps(profile,indent=2,allow_nan=False)+"\n")
    emit(cfg.out/"_combined_bearing_profile.py",'"""Measured multi-range bearing anchors and frozen interpolation rules."""\n\nPROFILE = '+pprint.pformat(profile,sort_dicts=False,width=110)+"\n")
    print(profile["id"],len(profile["anchors"]),"anchors",len(profile["triangles"]),"triangles",profile["range_domain_ft"])


if __name__=="__main__":
    main()
