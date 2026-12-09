"""Fit separate monotone angular responses conditional on measured range; evaluate by physical visit."""
import argparse
import json
import math
from pathlib import Path
import statistics
import sys

import numpy as np
from verify_inputs import digest, read, verify

HERE = Path(__file__).resolve().parent
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--app-source", type=Path, default=HERE.parent.parent,
                    help="Application source containing the released radar package")
parser.add_argument("--layout", type=Path, help="Also verify signed native waveform and capture hashes")
args = parser.parse_args()
sys.path.insert(0, str(args.app_source.resolve()))
from radar import store
from radar.angle_response import corrected_angle, gains_at
from radar.combined_bearing import load_profile, predict_groups
from radar._combined_bearing_profile import PROFILE

def routed(mesh, expected):
    result = dict(mesh, mesh_id=mesh["id"], far_rule=PROFILE["far_rule"], routing=PROFILE["routing"])
    result["id"] = digest({k: v for k,v in result.items() if k != "id"})
    if result["id"] != expected:
        raise ValueError("Frozen pre-correction geometry or far model differs")
    return load_profile(result)

NEUTRAL = 2.5  # half of the frozen 5-degree group agreement tolerance
SHORT = 10.55
MIDDLE = 14.75
RESOLUTION = 2.9670655168254205
BASE = routed(read(HERE.parent/'mirror/mesh.json'), '527a771520d4e2777b8bdd352244767787c3c5216555457ae2e2f322ad617761')
PARENT = routed(read(HERE.parent/'mirror/parent-mesh.json'), '5f3722b80d6b9e9eecd25c907c5e471455ca073f3bfdfcfe58c2343825d1af78')
MAX_WING = max(a['radar_radius_ft'] for a in BASE['anchors'] if a['name'].startswith('short_outer')) + RESOLUTION/2


def rows(files=None):
    result=[]
    for f in sorted((HERE/'visits').glob('*.json')) if files is None else files:
        data=store.read(f)
        groups=data['groups']
        radii=[g['range_ft'] for g in groups if isinstance(g,dict) and g.get('range_ft') is not None]
        if not radii or data['range_ft'] is None:continue
        # Only choose the older middle response when EVERY contributing radius is beyond the short update.
        local=PARENT if min(radii)>MAX_WING and min(radii)<BASE['far_rule']['range_gate_ft'][0] else BASE
        s=predict_groups(local,groups)
        sector=s['sector_deg']
        angle=s['bearing_deg']
        kind='point'
        if angle is None and s['median_deg'] is not None and sector and sector[0] <= s['median_deg'] <= sector[1]:
            angle=s['median_deg']
            kind='diagnostic'
        if angle is None:continue
        target=math.degrees(math.atan2(data['survey_ft'][1],data['survey_ft'][0]))
        result.append(dict(key=data['key'],session=data['session'],radius=data['range_ft'],angle=angle,target=target,
            sector=sector,far=s['branch']=='far-local',kind=kind,mark=data['survey_ft'],group_median=s['median_deg'],
            centroid=s['centroid_deg'],range_profile=local['id']))
    return result


def fit_sample(samples, mode='distance-and-side',identity_weight=1.0):
    model=dict(neutral_deg=NEUTRAL,mesh=[],far=[])
    for region,centers in [('mesh',[6.25,SHORT,MIDDLE]),('far',[18.5])]:
        for center in centers:
            entry={'range_ft':center}
            for side in ('left','right'):
                # No angle-bearing repeat exists for either side of the six-foot calibration.
                if region=='mesh' and center==6.25 and mode=='distance-and-side':
                    entry[side]=1.
                    continue
                observations=[]
                for row in samples:
                    if row['far']!=(region=='far') or abs(row['angle'])<=NEUTRAL:continue
                    if mode!='pooled' and (row['angle']<0)!=(side=='left'):continue
                    w=1.
                    if mode=='distance-and-side':
                        # Adjacent ranges share side evidence, with the local visit carrying more weight.
                        w=.25+.75*math.exp(-.5*((center-row['radius'])/RESOLUTION)**2)
                    if row['kind']=='diagnostic':w*=.5
                    observations.append((row,w))
                # Shrink each small-sample fit towards the original response.
                def objective(gain):
                    prior=identity_weight*(BASE['gates']['agreement_deg']*math.log(gain))**2
                    return prior + sum(w*(corrected_angle(r['angle'],r['sector'],gain,gain,NEUTRAL)-r['target'])**2
                                       for r,w in observations)
                entry[side]=float(min(np.exp(np.linspace(-math.log(8),math.log(8),241)),key=objective))
            model[region].append(entry)
    return model


def evaluate(row,model):
    left,right=gains_at(model,row['radius'],row['far'])
    return corrected_angle(row['angle'],row['sector'],left,right,model['neutral_deg'])


def fit():
    samples=rows()
    fits={k:fit_sample(samples,k) for k in ('pooled','side','distance-and-side')}
    by_key={}
    for row in samples:
        other=[r for r in samples if r['mark']!=row['mark']]
        by_key[row['key']]=dict(row,corrected=evaluate(row,fits['distance-and-side']),
            heldout={mode:evaluate(row,fit_sample(other,mode)) for mode in fits})
    def mae(key,series):
        return statistics.mean(abs((s['angle'] if key=='base' else s['heldout'][key])-s['target']) for s in series)
    overview={k:mae(k,by_key.values()) for k in ['base',*fits]}
    return dict(model=fits['distance-and-side'],candidate_mae_deg=overview,rows=by_key,
        mesh_wing_max_ft=MAX_WING,source_model=BASE['id'],parent_mesh=PARENT['mesh_id'])


if __name__ == "__main__":
    catalog = verify(args.layout)
    result = fit()
    reference = read(HERE / "response-fit.json")
    if result != reference:
        raise ValueError("Replayed model, group outcomes or held-out comparisons differ from the release")
    calibration = dict(result["model"],schema="range-conditioned-side-response-v1",
        base_profile_id=BASE["id"],outer_support_max_ft=MAX_WING,parent_anchors=len(PARENT["anchors"]),
        source_visit_ids=sorted(v["id"] for v in catalog["visits"]),
        fit_sha256=digest(result),method="Sign-preserving bounded odds mapping at measured range; independent left and right gains")
    calibration["id"] = digest(calibration)
    if calibration != read(HERE / "calibration.json"):
        raise ValueError("Angular response differs")
    rebuilt = dict(BASE,angle_response=calibration)
    rebuilt["id"] = digest({k:v for k,v in rebuilt.items() if k!="id"})
    if rebuilt != PROFILE or rebuilt["id"] != "32fef293df59e8c883f0c23b380c5aa7e7fb9e50e8576eec59d5877a02838ada":
        raise ValueError("The measured response and geometry do not reproduce the installed 1.6.2 calibration")
    print(f"Verified {len(catalog['visits'])} inputs, {len(result['rows'])} numerical visits, and profile {rebuilt['id']}")
