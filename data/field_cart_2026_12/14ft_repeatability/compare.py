"""Recalculate the study's visit-level accuracy from the six archived readings."""
import json
import math
from pathlib import Path
from statistics import mean

rows=json.loads(Path(__file__).with_name('visits.json').read_text(encoding='utf8'))
if len(rows)!=6 or len({r['session'] for r in rows})!=6:
    raise ValueError('Exactly six distinct physical visits are required')
for method in ('app_deg','phase_deg','amplitude_deg'):
    errors=[]
    passes=0
    for visit in rows:
        theta=visit[method]
        if theta is None:continue
        x,y=visit['right_ft'],visit['forward_ft']
        error=abs(theta-math.degrees(math.atan2(x,y)))
        errors.append(error)
        correct_side=x==0 or theta*x>0
        if error<=7 and abs(visit['range_ft']-math.hypot(x,y))<=1 and correct_side:
            passes+=1
    print(f'{method}: {len(errors)}/6 angles, mean absolute error {mean(errors):.2f} deg, {passes}/6 within joint tolerance')
radial=[abs(v['range_ft']-math.hypot(v['forward_ft'],v['right_ft'])) for v in rows]
print(f'Mean absolute range error {12*mean(radial):.2f} in')
