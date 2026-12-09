"""Rebuild the 1.6.3 angular fit from 26 distinct physical recordings and check every mark holdout."""
from collections import defaultdict
import math
from pathlib import Path
import statistics

import fit_response as fit
from verify_inputs import digest, fixture_matches, read, source_groups, verify


HERE = Path(__file__).resolve().parent
SIX = HERE / 'six-placement'
PREVIOUS = '32fef293df59e8c883f0c23b380c5aa7e7fb9e50e8576eec59d5877a02838ada'
RELEASE = 'b45a402b75a936dcf6955e7e102ab307e9a61c90022382490ffaefed6b7790cc'
EXTENSION = '7a77574682c9446adbad17bb03725649f46acbbd890c5897ccf12ada398d867d'
EVALUATION = 'bab4a434df4d3cb640600e704fed6cc991b687592212269701eac033f22faa2d'


def fingerprint(obj):
    return digest({k:v for k,v in obj.items() if k!='id'})


def inputs(layout):
    parent=verify(layout)
    extra=read(SIX/'extension-index.json')
    if fingerprint(extra)!=extra['id'] or extra['id']!=EXTENSION or extra['parent_index_id']!=parent['id']:
        raise ValueError('Extension index differs from the frozen four new fixtures')
    expected={f'cone-repeat-{i:02d}' for i in range(3,7)}
    if {r['key'] for r in extra['visits']}!=expected or {p.stem for p in (SIX/'visits').glob('*.json')}!=expected:
        raise ValueError('Expected precisely the four visits after the 1.6.2 cutoff')
    reports=parent['visits']+extra['visits']
    if any(len({r[k] for r in reports})!=26 for k in ('key','session','id')) or len(reports)!=26:
        raise ValueError('Repeated physical visit, key, or fixture ID')
    original_files=[HERE/'visits'/(r['key']+'.json') for r in parent['visits']]
    new_files=[]
    for r in extra['visits']:
        f=SIX/'visits'/(r['key']+'.json')
        data=read(f)
        if (not fixture_matches(f,r['file_sha256']) or fingerprint(data)!=data['id']
                or any(data[k]!=r[k] for k in ('key','id','session')) or data['model_id']!=PREVIOUS
                or len(data['groups'])!=4):
            raise ValueError('New physical feature receipt differs: '+r['key'])
        if layout and source_groups(layout/data['session'])!=r['native_group_sha256']:
            raise ValueError('Native two-channel waveforms or calibration metadata differ: '+r['key'])
        new_files.append(f)
    return original_files,new_files


def metrics(selected,n):
    by_mark=defaultdict(list)
    for mark,error in selected:
        by_mark[mark].append(error)
    return dict(visits=n,outputs=len(selected),distinct_marks=len(by_mark),
        visit_mae_deg=statistics.mean(v for values in by_mark.values() for v in values) if selected else None,
        mark_mae_deg=statistics.mean(statistics.mean(values) for values in by_mark.values()) if selected else None)


def verify_model():
    original,new=inputs(fit.args.layout)
    result=read(SIX/'evaluation.json')
    if result['id']!=EVALUATION or fingerprint(result)!=EVALUATION:
        raise ValueError('The poststudy evaluation fingerprint differs')
    old_cal=read(HERE/'calibration.json')
    original_model=dict(fit.BASE,angle_response=old_cal)
    original_model['id']=fingerprint(original_model)
    if original_model['id']!=PREVIOUS:
        raise ValueError('Unable to reproduce the parent release')
    fit.load_profile(original_model)
    if fit.args.layout:
        from radar.live_range import LiveRange
        from radar import store
        for path in original+new:
            visit=read(path)
            session=fit.args.layout/visit['session']
            recorded_rule=original_model if path in new else fit.BASE
            engine=LiveRange(session/'calibration/parked-range.json',combined_profile=recorded_rule)
            for window in sorted((session/'slope-windows').glob('window-*')):
                frame=engine.feed(window)
            if (store.jsonable(list(engine.experimental_bearing.groups))!=visit['groups']
                    or frame.get('display_range_ft')!=visit['range_ft']):
                raise ValueError('Live native replay differs from physical group features or range: '+visit['key'])
    old=fit.rows(sorted(original))
    eligible=old+fit.rows(sorted(new))
    candidates={sample['key']:sample for sample in eligible}
    old_gains=fit.fit_sample(old)
    gains=fit.fit_sample(eligible)
    if old_gains!=result['original_gains'] or gains!=result['candidate_gains']:
        raise ValueError('The original or refitted coefficients differ')
    if (len(old),len(eligible))!=(11,12):raise ValueError('Numerical coverage differs')
    stored={r['key']:r for r in result['visits']}
    if set(stored)!={p.stem for p in original+new} or len(result['visits'])!=26:
        raise ValueError('The evaluation cohort differs')
    calibration=dict(old_cal,**gains)
    calibration.update(source_visit_ids=sorted(read(p)['id'] for p in original+new),
        previous_profile_id=PREVIOUS,previous_response_id=old_cal['id'],fit_sha256=EVALUATION,extension_index_id=EXTENSION)
    calibration['id']=fingerprint(calibration)
    rebuilt=dict(fit.BASE,angle_response=calibration)
    rebuilt['id']=fingerprint(rebuilt)
    if calibration!=read(SIX/'calibration.json') or rebuilt!=fit.PROFILE or rebuilt['id']!=RELEASE:
        raise ValueError('Bundled calibration differs from the rebuilt calibration')
    fit.load_profile(rebuilt)
    models={}
    for path in original+new:
        v=read(path)
        r=stored[v['key']]
        mark=tuple(v['survey_ft'])
        target=math.degrees(math.atan2(mark[1],mark[0]))
        if (r['source_visit_id']!=v['id'] or r['session']!=v['session'] or r['target_deg']!=target
                or r['mark_ft']!=list(mark) or r['measured_range_ft']!=v['range_ft']
                or r['cohort']!=('fresh' if path in new else 'archived')):
            raise ValueError('Evaluation fixture metadata differs: '+v['key'])
        info=fit.predict_groups(original_model,v['groups'])
        updated=fit.predict_groups(rebuilt,v['groups'])
        if info['status']!=updated['status'] or info['status']!=r['released_status'] or info['reason']!=r['reason']:
            raise ValueError('Eligibility or rejection reason changed: '+v['key'])
        if v['key'] not in candidates:
            if any(r[k] is not None for k in ('fit_role','frozen_162_deg','full_candidate_training_deg',
                    'original_holdout_deg','augmented_holdout_deg')) or updated['bearing_deg'] is not None:
                raise ValueError('Unresolved measurement supplied an angular fit: '+v['key'])
            continue
        sample=candidates[v['key']]
        if mark not in models:
            models[mark]=[fit.fit_sample([s for s in cohort if tuple(s['mark'])!=mark]) for cohort in (old,eligible)]
        baseline,refit=models[mark]
        role='bearing_deg' if sample['kind']=='point' else 'median_deg'
        expected=[fit.evaluate(sample,m) for m in (old_gains,gains,baseline,refit)]
        observed=[r[k] for k in ('frozen_162_deg','full_candidate_training_deg','original_holdout_deg','augmented_holdout_deg')]
        if (r['fit_role']!=sample['kind'] or r['raw_deg']!=sample['angle'] or expected!=observed or
                abs(info[role]-expected[0])>1e-8 or abs(updated[role]-expected[1])>1e-8):
            raise ValueError('Held-out or operational angular output differs: '+v['key'])
    for cohort,table in result['scores'].items():
        rows=[r for r in result['visits'] if cohort=='all' or r['cohort']==cohort]
        for column,roles in table.items():
            for role,value in roles.items():
                selected=[(tuple(r['mark_ft']),abs(r[column]-r['target_deg'])) for r in rows
                          if r['fit_role']==role and r[column] is not None]
                if metrics(selected,len(rows))!=value:
                    raise ValueError('Aggregate holdout metrics differ: '+cohort)
    print(f'Verified 26 distinct visits, all six placements once, 10 points, two diagnostics, 14 abstentions, '
          f'all mark holdouts and combined calibration {RELEASE}.')


if __name__=='__main__':verify_model()
