import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import numpy as np

from radar import bearing, parked_range, store
from radar.parked_form import parked_location


class ParkedLocationTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base=Path(self.tmp.name)
        self.cal=self.base/"calibration"
        self.profile=dict(id="range-profile",settings=dict(program=dict(slope_hz_s=6e11)))
        f=np.arange(0,50001.,100)
        ref=np.stack([np.full((4,len(f)),.6),np.full((4,len(f)),.01)])
        self.profile.update(empty_power=ref,check_power=ref.copy(),if_hz=f)
        source=dict(session="synthetic-replay",windows=[dict(repeat=i,folder=f"window-{i}") for i in range(1,5)])
        data=dict(key=self.profile["settings"],source=source,power=ref*np.array([7.,5.])[:,None,None])
        self.reader=patch.object(parked_range,"session_spectra",return_value=data).start()
        self.addCleanup(patch.stopall)
        candidate=dict(apparent_ft=16.,contrast_db=8.,split_repeat=True,alternate_repeat=True,inside_gate=True,
                       primary_excess_v2_hz=2.,primary_prominence_v2_hz=1.,blank_level_limit_v2_hz=.2,blank_prominence_limit_v2_hz=.1)
        self.result=dict(profile_id=self.profile["id"],candidates=[[candidate],[candidate]],valid_repeats=[[1,2,3,4]]*2,
                         range_cell_ft=3.,experimental=dict(profile_id=self.profile["id"],estimate_ft=15.,apparent_ft=16.,rx_ft=[16.,16.],ambiguous=False),
                         choices=dict(amplitude=dict(in_gate_estimate_ft=None)),source=source)
        def row(angle,stage):
            v=angle/5.
            sig=dict(method=bearing.METHOD,session_id=stage,range_profile_id=self.profile["id"],valid=True,
                     source_windows=[f"{stage}.{i}" for i in range(4)],signatures_db=[v]*4,
                     interval_db=[v-.1,v+.1],signature_db=v,range_ft=15.,range_cell_ft=3.)
            return dict(angle_deg=angle,placement_id=stage,survey_range_ft=15.,signature=sig)
        model=bearing.fit_bearing([row(a,"fit"+str(a)) for a in (-20,0,20)],[row(a,"test"+str(a)) for a in (-10,10)])
        bearing.save_bearing(self.cal,model)
        store.write(self.cal/"parked-range.json",self.profile)
        files={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in self.cal.iterdir()}
        store.write(self.base/"manifest.json",dict(calibration_files=files))

    def test_qualified_signed_four_window_solution(self):
        rec=parked_location(self.base,self.profile,self.result)
        self.assertTrue(rec["bearing_supported"],rec["bearing_reason"])
        self.assertAlmostEqual(rec["target_bearing_deg"],50*np.log10(1.5))
        self.assertGreater(rec["target_right_ft"],0)
        self.assertEqual(len(rec["bearing_signature"]["source_windows"]),4)
        self.reader.assert_called_once_with(self.base,require_all=True)
        self.result["choices"]["amplitude"]=dict(in_gate_estimate_ft=15.,chosen=dict(rx_ft=[16.,16.]))
        self.assertTrue(parked_location(self.base,self.profile,self.result)["bearing_supported"])
        self.result["choices"]["amplitude"]["chosen"]["rx_ft"]=[15.5,16.5]
        self.assertFalse(parked_location(self.base,self.profile,self.result)["bearing_supported"])

    def test_radii_and_snapshots_must_match(self):
        self.result["choices"]["amplitude"]=dict(in_gate_estimate_ft=15.5,chosen=dict(rx_ft=[16.,16.]))
        self.assertFalse(parked_location(self.base,self.profile,self.result)["bearing_supported"])
        self.result["choices"]["amplitude"]["in_gate_estimate_ft"]=None
        store.write(self.base/"manifest.json",dict(calibration_files={}))
        self.assertFalse(parked_location(self.base,self.profile,self.result)["bearing_supported"])
        (self.cal/"live-bearing.json").unlink()
        self.assertIn("unavailable",parked_location(self.base,self.profile,self.result)["bearing_reason"])
        self.reader.assert_not_called()
