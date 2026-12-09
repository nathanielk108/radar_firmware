import unittest
from unittest.mock import patch
import numpy as np
from radar import parked_range as m
from radar import store

class ParkedRangeTests(unittest.TestCase):
    def test_experimental_offset_uses_only_training_and_flags_competition(self):
        def evidence(r):
            c=dict(apparent_ft=r,contrast_db=15.,split_repeat=True,alternate_repeat=True,inside_gate=r<=20,
                   primary_excess_v2_hz=4.,primary_prominence_v2_hz=3.,
                   blank_level_limit_v2_hz=1.,blank_prominence_limit_v2_hz=.1)
            return dict(candidates=[[dict(c)],[dict(c)]],range_cell_ft=3.)
        a=dict(evidence(12.),source={'session':'a'},tape_ft=10.)
        b=dict(evidence(22.),source={'session':'b'},tape_ft=20.)
        p=dict(training={'a':a,'b':b});p['id']=store.digest(p)
        r=dict(evidence(21.),profile_id=p['id'])
        q=m.experimental_readout(r,p)
        self.assertEqual(q['estimate_ft'],19.)
        self.assertTrue(q['raw_edge'])
        self.assertTrue(q['experimental'])
        r2=dict(evidence(23.),profile_id=p['id'])
        q=m.experimental_readout(r2,p)
        self.assertTrue(q['out_of_range'])
        self.assertIsNone(q['estimate_ft'])
        for j in (0,1):r['candidates'][j].append(dict(evidence(10.)['candidates'][j][0],contrast_db=13.))
        q=m.experimental_readout(r,p)
        self.assertTrue(q['ambiguous'])
        self.assertIsNone(q['estimate_ft'])
    def test_dual_receiver_diagnostic_and_tied_candidates(self):
        def c(r,db):return dict(apparent_ft=r,contrast_db=db,split_repeat=True,alternate_repeat=True,inside_gate=r<=20)
        result=dict(candidates=[[c(5,3),c(21,14)],[c(5.2,2),c(21.2,12)]],range_cell_ft=3.)
        out=m.diagnostic_readout(result)
        self.assertAlmostEqual(out['apparent_ft'],21.1)
        self.assertFalse(out['chosen']['inside_raw_gate'])
        self.assertFalse(out['calibrated'])
        result['candidates']=[[c(1,4),c(7,4)],[c(1,4),c(7,4)]]
        self.assertTrue(m.diagnostic_readout(result)['ambiguous'])
        self.assertIsNone(m.diagnostic_readout(result)['apparent_ft'])
        result['candidates'][0]=[]
        self.assertIsNone(m.diagnostic_readout(result)['apparent_ft'])

    def test_density_units_and_frozen_null_offset(self):
        fs=1e6
        t=np.arange(40000)/fs
        f,p=m._density(np.sin(2*np.pi*25000*t),fs,.00028)
        self.assertAlmostEqual(np.sum(p)*(f[1]-f[0]),.5,places=4)
        f=np.arange(0,50000,100.)
        rng=np.random.default_rng(95)
        empty=1e-8+rng.normal(0,1e-12,(2,4,len(f)))
        check=1e-8+rng.normal(0,1e-12,(2,4,len(f)))
        target=empty+4e-8*np.exp(-.5*((f-26000)/1100)**2)
        settings=dict(program=dict(slope_hz_s=6e11))
        s=dict(key=settings,if_hz=f,power=target,width_s=.00028,source={'session':'test'},clip_counts=[],valid_repeats=[[1,2,3,4]]*2)
        prof=dict(settings=settings,empty_power=empty.tolist(),check_power=check.tolist(),sources={
            'primary':{'session':'first'},'check':{'session':'second'},'training':{}},offset_ft={'strict':None,'amplitude':2.})
        prof['id']=store.digest(prof)
        with patch.object(m,'session_spectra',return_value=s):
            result=m.estimate_session('synthetic',prof)
        self.assertIsNone(result['choices']['strict']['in_gate_estimate_ft'])
        self.assertFalse(result['choices']['amplitude']['chosen']['inside_gate'])
        self.assertLess(result['choices']['amplitude']['in_gate_estimate_ft'],20.)
        self.assertTrue(result['independent_of_training'])
        self.assertEqual(len(result['spectra']['signed_excess_v2_hz']),2)
