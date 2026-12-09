import hashlib
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch

import numpy as np
from radar import combined_bearing,session_calibration,store
from radar.live_range_workflow import run_stream
from radar.recording_prediction import lock_prediction


class SessionCalibrationTests(unittest.TestCase):
    def old(self):
        old=deepcopy(combined_bearing.load_profile())
        old.pop('angle_response',None)
        old['routing']['test_identity']='earlier snapshot'
        old['id']=store.digest({k:v for k,v in old.items() if k!='id'})
        return old

    def test_source_selection_integrity_and_legacy_fallback(self):
        with TemporaryDirectory() as directory:
            path=Path(directory)
            store.write(path/'manifest.json',dict(state='open',software='test',calibration_files={}))
            active,detail=session_calibration.select(path)
            self.assertEqual(detail['model_selection'],'bundled-fallback')
            self.assertIsNone(detail['recorded_bearing_profile_id'])
            old=self.old()
            with patch.object(combined_bearing,'load_profile',return_value=old):
                session_calibration.snapshot_bundled(path)
            archived,detail=session_calibration.select(path)
            self.assertEqual(archived['id'],old['id'])
            self.assertEqual(detail['model_selection'],'recorded')
            current,detail=session_calibration.select(path,current=True)
            self.assertEqual(detail['model_selection'],'current')
            self.assertEqual(detail['recorded_bearing_profile_id'],old['id'])
            self.assertEqual(detail['applied_bearing_profile_id'],active['id'])
            self.assertEqual(current['id'],active['id'])
            snapshot=path/'calibration'/session_calibration.NAME
            snapshot.write_bytes(snapshot.read_bytes()+b' ')
            with self.assertRaisesRegex(ValueError,'differs'):session_calibration.select(path)
            snapshot.unlink()
            with self.assertRaisesRegex(ValueError,'missing'):session_calibration.select(path)
            store.change_manifest(path,state='closed')
            with self.assertRaisesRegex(ValueError,'before recording'):session_calibration.snapshot_bundled(path)

    def test_normal_run_and_replay_freeze_without_touching_layout_rule(self):
        with TemporaryDirectory() as directory,patch.object(store,'ROOT',Path(directory)):
            layout=store.defaults()
            p=store.profile_dir(layout)
            cfg=dict(layout_hash=store.digest(layout),program=dict(duration_us=330.,slope_hz_s=6e11))
            profile=dict(training={},settings=cfg,if_hz=np.arange(51.).tolist(),empty_power=np.ones((2,4,51)).tolist(),
                         check_power=np.ones((2,4,51)).tolist(),offset_ft={'strict':None,'amplitude':None})
            profile['id']=store.digest(profile)
            store.write(p/'parked-range.json',profile)
            old=self.old()
            store.write(p/'combined-bearing.json',old)
            original=(p/'combined-bearing.json').read_bytes()
            def collector(path,stop,pause,callback):
                frozen=store.read(path/'calibration/combined-bearing.json')
                self.assertEqual(frozen['id'],combined_bearing.load_profile()['id'])
                # Presence by the time the collector opens is the guarantee under test.
                return {'stop_reason':'test complete'}
            session=run_stream(layout,Event(),Event(),lambda _:None,lambda _:None,collector=collector)
            rule,identity=session_calibration.select(session)
            self.assertEqual(identity['model_selection'],'recorded')
            self.assertNotEqual(rule['id'],old['id'])
            self.assertEqual(original,(p/'combined-bearing.json').read_bytes())

    def test_prediction_modes_keep_separate_locked_receipts(self):
        # Engine stub isolates routing and receipt persistence from receiver math.
        # Real-window inference is covered by the physical LiveRange regression suite.
        with TemporaryDirectory() as directory:
            session=Path(directory)/'recording'
            store.write(session/'manifest.json',dict(purpose='live-wall-range',session=session.name,state='open',
                         software='old',synthetic=False,layout_hash='layout'))
            old=self.old()
            with patch.object(combined_bearing,'load_profile',return_value=old):
                session_calibration.snapshot_bundled(session)
            store.change_manifest(session,state='closed')
            for seq in range(1,17):
                store.write(session/'slope-windows'/f'window-{seq:06d}'/'waveform.json',
                            dict(live_range=True,capture_sequence=seq,continuity_epoch=1,condition='triangle318',status='complete'))
            class Replay:
                def __init__(self,profile,*,combined_profile,cone_profile=None):
                    self.rule=combined_profile
                    self.profile={'settings':{'layout_hash':'layout'},'id':'range'}
                def feed(self,folder):
                    return dict(estimate_ft=None,rx_valid=[False,False],new_measurement=False,
                        range_consensus=dict(ready=True,updated=True,range_ft=None,groups=[]),
                        experimental_bearing_profile_id=self.rule['id'])
            original=session/'calibration'/'combined-bearing.json'
            original_sha=hashlib.sha256(original.read_bytes()).digest()
            with patch('radar.recording_prediction.LiveRange',Replay):
                seen=lock_prediction(session,session/'original.json')
                now=lock_prediction(session,session/'current.json',current=True)
                with self.assertRaises(FileExistsError):lock_prediction(session,session/'original.json',current=True)
            self.assertEqual(seen['model_selection'],'recorded')
            self.assertEqual(now['model_selection'],'current')
            self.assertEqual(seen['applied_bearing_profile_id'],now['recorded_bearing_profile_id'])
            self.assertNotEqual(seen['applied_bearing_profile_id'],now['applied_bearing_profile_id'])
            self.assertEqual(now['applied_bearing_profile_id'],now['bundled_bearing_profile_id'])
            self.assertEqual(now['bearing_evidence']['experimental_bearing_profile_id'],now['applied_bearing_profile_id'])
            self.assertEqual(hashlib.sha256(original.read_bytes()).digest(),original_sha)
