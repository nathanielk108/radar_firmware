from collections import deque
from math import atan2, degrees, hypot
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

from radar import bearing, bearing_form as form, store


class RecordedWindowFixture:
    """Substitute only for the raw PSD extractor; the real fit and validator run."""

    def __init__(self, profile):
        self.profile=profile
        self.windows=deque(maxlen=4)

    def feed(self, window):
        self.windows.append(str(window))
        if len(self.windows)<4:
            return {"windows_used":len(self.windows)}
        # First two signed bytes emulate a normalized dual-receiver contrast.
        contrast=int.from_bytes((window/"analog-ch1.bin").read_bytes()[:2],"little",signed=True)/100
        signature=dict(valid=True,method=bearing.METHOD,signature_db=contrast,
                       signatures_db=[contrast]*4,interval_db=[contrast-.05,contrast+.05],
                       range_ft=15.,range_cell_ft=3.,range_profile_id=self.profile["id"],
                       source_windows=list(self.windows),session_id=window.parent.parent.name)
        return dict(windows_used=4,group_folders=list(self.windows),bearing_signature=signature)


class BearingFormTests(TestCase):
    def setUp(self):
        folder=TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        mapping=mock.patch.object(store,"ROOT",Path(folder.name))
        mapping.start()
        self.addCleanup(mapping.stop)
        replay=mock.patch.object(form,"LiveRange",RecordedWindowFixture)
        replay.start()
        self.addCleanup(replay.stop)
        self.layout=store.defaults()
        profile={"settings":{"layout_hash":store.digest(self.layout)}}
        profile["id"]=store.digest(profile)
        self.profile=profile
        self.cal=store.profile_dir(self.layout)
        store.write(self.cal/"parked-range.json",profile)
        self.attempt=form.new_attempt(self.layout)
        self.index=0

    def recording(self,angle,*,count=9):
        self.index+=1
        session=store.new_session(self.layout,"live-wall-range",{})
        for n in range(1,count+1):
            p=session/"slope-windows"/f"window-{n:06}"
            store.write(p/"waveform.json",dict(status="complete",live_range=True))
            for ch in (1,2):
                prefix=round(angle*20).to_bytes(2,"little",signed=True)
                (p/f"analog-ch{ch}.bin").write_bytes(prefix+bytes([ch,self.index,n]))
        store.change_manifest(session,state="closed")
        return session

    def advance(self,index,contrast_angle=None,session=None):
        _,f,x=form.MARKS[index]
        if session is None:
            a=degrees(atan2(x,f)) if contrast_angle is None else contrast_angle
            session=self.recording(a)
        return form.attach(self.layout,self.attempt,session,f,x)

    def test_whole_foot_marks_and_measured_geometry(self):
        self.assertEqual(form.suggested_mark(1),("14 ft","-5 ft"))
        point=form.survey(1,"14 ft","−5 ft",angle="-20")
        self.assertAlmostEqual(point["angle_deg"],degrees(atan2(-5,14)))
        self.assertAlmostEqual(point["survey_range_ft"],hypot(5,14))
        self.assertEqual(point["independent_angle_deg"],-20.)
        with self.assertRaises(ValueError):
            form.survey(1,14,5)
        with self.assertRaises(ValueError):
            form.survey(0,15,.1)

    def test_uses_every_disjoint_group_preserves_sources_and_validates(self):
        for index in range(5):
            state=self.advance(index)
            groups=state["stages"][index]["groups"]
            self.assertEqual(len(groups),2)
            self.assertTrue(set(groups[0]["window_folders"]).isdisjoint(groups[1]["window_folders"]))
            if index==2:
                self.assertEqual(state["status"],"validation")
                frozen=(self.attempt/"training-frozen.json").read_bytes()
                self.assertFalse((self.cal/"live-bearing.json").exists())
        self.assertEqual(state["status"],"qualified")
        installed=bearing.load_bearing(self.cal)
        self.assertEqual(installed["frozen_id"],store.read(self.attempt/"training-frozen.json")["id"])
        self.assertEqual((self.attempt/"training-frozen.json").read_bytes(),frozen)
        self.assertEqual(len(installed["checks"]),4)
        self.assertEqual(form.active_attempt(self.layout),self.attempt)
        self.assertNotEqual(form.new_attempt(self.layout),self.attempt)
        self.assertTrue((self.attempt/"validation.json").exists())

    def test_preexisting_or_reused_recordings_cannot_provide_heldout(self):
        early=self.recording(-11)
        self.advance(0)
        training=self.recording(-20)
        self.advance(1,session=training)
        duplicate=self.recording(20)
        for path in (duplicate/"slope-windows"/"window-000001").glob("analog-ch*.bin"):
            path.write_bytes((training/"slope-windows"/"window-000001"/path.name).read_bytes())
        with self.assertRaisesRegex(ValueError,"already supplied"):
            self.advance(2,session=duplicate)
        self.advance(2)
        with self.assertRaisesRegex(ValueError,"after the three-mark"):
            self.advance(3,session=early)
        self.assertEqual(len(store.read(self.attempt/"progress.json")["stages"]),3)

    def test_failed_holdout_preserves_previous_installed_profile(self):
        for stage in range(5):
            self.advance(stage)
        previous=(self.cal/"live-bearing.json").read_bytes()
        self.attempt=form.new_attempt(self.layout)
        for stage in range(4):
            self.advance(stage)
        failed=self.advance(4,contrast_angle=-11)
        self.assertEqual(failed["status"],"unqualified")
        self.assertEqual((self.cal/"live-bearing.json").read_bytes(),previous)

    def test_duplicate_raw_partial_and_wrong_calibration_block_import(self):
        recording=self.recording(0)
        ch=recording/"slope-windows"
        for f in (ch/"window-000001").glob("analog-ch*.bin"):
            (ch/"window-000002"/f.name).write_bytes(f.read_bytes())
        with self.assertRaisesRegex(ValueError,"identical physical"):
            form.extract_groups(recording,self.profile["id"])
        with self.assertRaisesRegex(ValueError,"differs"):
            form.extract_groups(recording,"stale")
        store.change_manifest(recording,state="partial")
        with self.assertRaisesRegex(ValueError,"completed physical"):
            form.extract_groups(recording,self.profile["id"])
