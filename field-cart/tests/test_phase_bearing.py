import math
from pathlib import Path
import unittest
from unittest.mock import patch

import numpy as np

from radar import paired_range,phase_bearing as phase
from radar.parked_range import FT,C


class PhaseBearingTests(unittest.TestCase):
    def test_portable_snapshot_and_incompatible_range(self):
        snapshot=phase.bundled_profile()
        self.assertEqual(phase.load_profile(snapshot)['id'],snapshot['id'])
        snapshot['assets']['empty_leg_means'][0][0][0][0]+=1
        with self.assertRaises(ValueError):
            phase.load_profile(snapshot)
        model=phase.PhaseBearing({'id':'unmatched-range'})
        result=model.observe(Path('visit/slope-windows/a'),{})
        self.assertIsNone(result['phase_wall_point'])
        self.assertIn('No matched',result['phase_bearing_reason'])

    def test_unique_wrapped_angle_from_known_phase(self):
        for angle in [-19.,-6.,0.,5.,19.]:
            rule=phase.RULE
            phi=rule['offset_deg']+rule['sign']*rule['spatial_electrical_deg']*math.sin(math.radians(angle))
            self.assertAlmostEqual(phase._inverse(phi+360.,rule)[0],angle)
        self.assertEqual(phase._inverse(-140.,phase.RULE),[])

    def test_short_reference_authentication_and_archived_snapshot(self):
        self.assertEqual(phase.bundled_profile()['id'],'3dcf50079d1fd54b24dc7e86839c598cd6ff1348216b645900af74fda873273f')
        original=phase.PhaseBearing({})
        self.assertNotIn('short_phase_groups',original.blank())
        ref=phase.short_reference()
        self.assertEqual(len(ref['empty_sessions']),2)
        self.assertEqual(ref['legacy_assets_id'],phase.ASSETS['id'])
        self.assertEqual(phase.load_short_reference(ref),ref)
        ref['empty_leg_means'][0][1][0][0]+=.001
        with self.assertRaisesRegex(ValueError,'short-range phase reference'):
            phase.PhaseBearing({},short_reference=ref)

    def test_electrical_phase_has_independent_range_strength_and_alignment_gates(self):
        ref=phase.short_reference()
        model=phase.PhaseBearing({},short_reference=ref)
        model.slope=590544479103.5737
        legacy=phase.PhaseBearing({})
        legacy.slope=model.slope
        hz=30*ref['if_step_hz']
        apparent=hz*C/(model.slope*2*FT)
        baseline=np.array(ref['empty_leg_means'][30-ref['first_if_bin']]).mean(axis=0)
        legs=baseline[:,0]+1j*baseline[:,1]+np.exp(1j*np.deg2rad([37.,-37.]))
        f=dict(estimate_ft=5.978,rx_valid=[True,True],capture_sequence=4,
               experimental=dict(apparent_ft=apparent,rx_ft=[apparent]*2),
               diagnostic=dict(chosen=dict(apparent_ft=apparent,rx_ft=[apparent]*2,rx_contrast_db=[12.,10.])))
        for m in (model,legacy):
            m.windows.extend([(None,0)]*4)
        with patch.object(phase,'_legs',return_value=legs):
            row=model._group(f)
            self.assertAlmostEqual(row['phase_deg'],37.)
            self.assertAlmostEqual(row['if_hz'],hz)
            self.assertIsNone(row['angle_deg'])
            self.assertIsNone(legacy._group(f)['phase_deg'])
            model.groups.extend(dict(row,end=i) for i in (4,8,12,16))
            groups=[dict(end_sequence=i) for i in (4,8,12,16)]
            consensus=dict(rule_id=paired_range.RULE_ID,ready=True,updated=True,source_sequence=16,
                           range_ft=5.978,groups=groups)
            frame=dict(capture_sequence=16,range_consensus=consensus)
            result=model._score(frame)
            self.assertEqual(result['short_phase_source_sequence'],16)
            self.assertEqual(len(result['short_phase_groups']),4)
            self.assertIsNone(result['phase_wall_point'])
            for override in [dict(source_sequence=12),dict(ready=False),dict(updated=False),dict(rule_id='other'),
                             dict(range_ft=5.94),dict(range_ft=16.01),dict(groups=[dict(end_sequence=i) for i in (8,12,16,20)])]:
                missing=model._score(dict(frame,range_consensus=dict(consensus,**override)))
                self.assertEqual(missing['short_phase_groups'],[])
            self.assertIsNone(model._group(dict(f,estimate_ft=4.))['phase_deg'])
            model.windows.extend([(None,None)]*2)
            self.assertIsNone(model._group(f)['phase_deg'])
            model.windows.extend([(None,0)]*4)
            invalid=dict(f['experimental'],apparent_ft=apparent*1.001)
            diagnostic=dict(chosen=dict(f['diagnostic']['chosen'],apparent_ft=invalid['apparent_ft']))
            self.assertIsNone(model._group(dict(f,experimental=invalid,diagnostic=diagnostic))['phase_deg'])
            f['diagnostic']['chosen']['rx_contrast_db']=[30.,5.9]
            self.assertIsNone(model._group(f)['phase_deg'])

    def test_clipping_or_sequence_break_discards_new_and_archived_groups(self):
        model=phase.PhaseBearing({},short_reference=phase.short_reference())
        model.available=True
        model.key=(Path('visit'),1)
        model.last_sequence=15
        model.groups.extend([{'end':i} for i in (4,8,12)])
        frame=dict(primary_profile_id=phase.ASSETS['range_profile_id'],new_measurement=True,rx_valid=[True,True],
                   capture_sequence=16,continuity_epoch=1,range_consensus={})
        raw=np.broadcast_to(np.float32(1),(2,phase.ASSETS['record_samples']))
        codes=np.broadcast_to(np.uint8(255),raw.shape)
        with patch.object(phase.analog,'traces',return_value=(None,raw,codes)):
            result=model.observe(Path('visit/scope/window'),frame)
        self.assertEqual(result['short_phase_groups'],[])
        self.assertIn('clipped',result['phase_bearing_reason'])
        self.assertFalse(model.windows)
        self.assertFalse(model.groups)

    def test_live_continuity_group_cadence_and_strong_range(self):
        # Stub only waveform extraction and the range profile already checked by
        # LiveRange. The measured empty, angle inversion and four-group scoring run.
        model=phase.PhaseBearing({})
        model.available=True
        model.slope=590544479103.5737
        asset=phase.ASSETS
        i=len(asset['empty_leg_means'])//2
        hz=(asset['first_if_bin']+i)*asset['if_step_hz']
        apparent=hz*C/(model.slope*2*FT)
        refs=np.asarray(asset['empty_leg_means'][i]).mean(axis=0)
        phi=phase.RULE['offset_deg']+phase.RULE['sign']*phase.RULE['spatial_electrical_deg']*math.sin(math.radians(-8))
        leg_values=refs[:,0]+1j*refs[:,1]+np.exp(1j*np.deg2rad([phi,-phi]))
        shape=(2,asset['record_samples'])
        signed=np.broadcast_to(np.float32(1),shape)
        codes=np.broadcast_to(np.uint8(127),shape)
        gate=[15.,15.]
        frames=[]
        groups=[]
        def step(i,epoch,range_ft=14.0):
            p=Path('recording/slope-windows')/f'window-{i:06}'
            f=dict(primary_profile_id=asset['range_profile_id'],capture_sequence=i,continuity_epoch=epoch,
                rx_valid=[True,True],new_measurement=True,estimate_ft=range_ft,
                diagnostic={'chosen':dict(rx_contrast_db=gate,rx_ft=[apparent,apparent],apparent_ft=apparent)},
                experimental=dict(apparent_ft=apparent,rx_ft=[apparent,apparent],ambiguous=False))
            if i%4==0:groups.append(paired_range.observation(f))
            f['range_consensus']=paired_range.aggregate(groups[-4:],2.967,i,updated=i%4==0)
            return model.observe(p,f)
        with patch.object(phase.analog,'traces',return_value=(None,signed,codes)),patch.object(phase,'_shift',return_value=0),patch.object(phase,'_legs',return_value=leg_values):
            frames=[step(i,1) for i in range(1,21)]
            self.assertEqual([i for i,r in enumerate(frames,1) if r['phase_bearing_updated']],[16,20])
            pt=frames[-1]['phase_wall_point']
            self.assertAlmostEqual(pt['bearing_deg'],-8.)
            self.assertAlmostEqual(pt['right_ft'],14*math.sin(math.radians(-8.)))
            self.assertIsNone(step(20,1)['phase_wall_point'])
            self.assertIsNone(step(23,2)['phase_wall_point'])
            for i in range(24,40):result=step(i,2,range_ft=18.)
            self.assertIsNone(result['phase_wall_point'])
            # Closing the next disjoint group outside the calibrated band withholds a point.
            self.assertIn('outside',step(40,2,range_ft=18.)['phase_bearing_reason'])
            gate[1]=1.
            for i in range(41,57):result=step(i,2)
            self.assertIsNone(result['phase_wall_point'])
            self.assertIsNone(result['phase_bearing_deg'])
