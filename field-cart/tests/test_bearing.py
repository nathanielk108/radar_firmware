import json
from pathlib import Path
import tempfile
import unittest
import numpy as np
from radar import bearing as b

def row(angle,stage,sign=1):
    v=sign*angle/5
    return dict(angle_deg=angle,survey_range_ft=15.,placement_id=stage,signature=dict(
        valid=True,method=b.METHOD,session_id='session-'+stage,source_windows=[f'{stage}-{i}' for i in range(4)],
        range_profile_id='range-fit',range_cell_ft=3.,range_ft=15.,signatures_db=[v-.05,v+.03,v+.05,v-.03],
        signature_db=v,interval_db=[v-.08,v+.08]))

def trial(sign=1):
    train=[row(a,str(a),sign) for a in (-20,0,20)]
    check=[row(a,'held'+str(a),sign) for a in (-10,10)]
    return train,check

class BearingTests(unittest.TestCase):
    def test_unlearned_side_order_and_heldouts(self):
        for sign in (-1,1):
            train,check=trial(sign)
            fit=b.freeze_bearing(train)
            self.assertEqual(fit['status'],'frozen')
            self.assertFalse(b.estimate_bearing(check[0]['signature'],fit)['valid'])
            m=b.validate_bearing(fit,check)
            self.assertEqual(m['status'],'qualified')
            self.assertEqual(m['frozen']['id'],fit['id'])
            r=b.estimate_bearing(row(7,'novel',sign)['signature'],m)
            self.assertTrue(r['valid'])
            self.assertAlmostEqual(r['bearing_deg'],7)
            self.assertLessEqual(r['interval_deg'][0],7)
            self.assertGreaterEqual(r['interval_deg'][1],7)
            with tempfile.TemporaryDirectory() as d:
                b.save_bearing(d,m)
                self.assertEqual(b.load_bearing(d)['id'],m['id'])
                bad=dict(m,status='unqualified')
                with self.assertRaises(ValueError):b.save_bearing(d,bad)
                self.assertEqual(b.load_bearing(d)['id'],m['id'])

    def test_training_overlap_invalid_holdout_and_domain_gates(self):
        train,check=trial()
        train[0]['signature']['interval_db']=[-4.2,1.]
        self.assertEqual(b.freeze_bearing(train)['status'],'unqualified')
        train,check=trial()
        fit=b.freeze_bearing(train)
        bad=[dict(check[0],signature=dict(check[0]['signature'],session_id=train[0]['signature']['session_id'])),check[1]]
        self.assertEqual(b.validate_bearing(fit,bad)['status'],'unqualified')
        wrong=[dict(check[0],angle_deg=10),dict(check[1],angle_deg=-10)]
        self.assertEqual(b.validate_bearing(fit,wrong)['status'],'unqualified')
        m=b.validate_bearing(fit,check)
        for sig in (dict(check[1]['signature'],range_ft=10),dict(check[1]['signature'],range_profile_id='different'),
                    row(25,'outside')['signature'],row(0,'indistinguishable')['signature']):
            self.assertFalse(b.estimate_bearing(sig,m)['valid'])
        self.assertEqual(b.freeze_bearing(train+[train[0]])['status'],'unqualified')

    def test_four_repeat_empty_normalization_clipping_and_multiple_returns(self):
        f=np.arange(0,50000,100.)
        floor=np.stack([np.full((4,len(f)),.6),np.full((4,len(f)),.01)])
        p=dict(id='range-fit',empty_power=floor,check_power=floor*.999,if_hz=f,
               settings={'program':{'slope_hz_s':6.e11}})
        target=floor*np.array([16.,4.])[:,None,None]
        def candidate(ft):
            return dict(apparent_ft=ft,contrast_db=8.,split_repeat=True,alternate_repeat=True,
                inside_gate=True,primary_excess_v2_hz=2.,primary_prominence_v2_hz=1.,
                blank_level_limit_v2_hz=.2,blank_prominence_limit_v2_hz=.1)
        frame=dict(primary_profile_id='range-fit',range_cell_ft=3.,rx_valid=[True,True],
                   candidates=[[candidate(16.)],[candidate(16.)]],
                   experimental={'profile_id':'range-fit','estimate_ft':14.5,'apparent_ft':16.,'ambiguous':False})
        kw=dict(window_ids=['a','b','c','d'],session_id='test')
        sig=b.measure_signature(target,p,frame,**kw)
        self.assertTrue(sig['valid'])
        self.assertAlmostEqual(sig['signature_db'],10*np.log10(15/3))
        self.assertFalse(b.measure_signature(target,p,dict(frame,rx_valid=[False,True]),**kw)['valid'])
        self.assertFalse(b.measure_signature(floor*1.2,p,frame,**kw)['valid'])
        self.assertFalse(b.measure_signature(target,p,frame,window_ids=['a']*4,session_id='test')['valid'])
        frame['candidates']=[[candidate(16.),candidate(4.)],[candidate(16.),candidate(4.)]]
        self.assertFalse(b.measure_signature(target,p,frame,**kw)['valid'])
