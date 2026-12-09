import unittest
from pathlib import Path
from radar.paired_range import RULE_ID,aggregate,observation
from radar.recording_prediction import predict_recording


def group(seq,r,levels,*,ambiguous=False):
    apparent=None if r is None else r+1.64
    channel=None if r is None else [apparent-.1,apparent+.1]
    return observation(dict(capture_sequence=seq,estimate_ft=r,rx_valid=[True,True],reason='No paired range',
        experimental=dict(apparent_ft=apparent,rx_ft=channel,ambiguous=ambiguous),
        diagnostic=dict(chosen=dict(apparent_ft=apparent,rx_ft=channel,rx_contrast_db=levels))))


class RangeConsensusTests(unittest.TestCase):
    def test_only_strong_ranges_vote_and_all_raw_groups_are_retained(self):
        rows=[group(4,11.57,[14,19]),group(8,11.82,[13,18]),
              group(12,1.40,[3.42,3.67]),group(16,11.31,[13,18])]
        s=aggregate(rows,2.97,16,True)
        self.assertEqual(s['rule_id'],RULE_ID)
        self.assertEqual([g['used'] for g in s['groups']],[True,True,False,True])
        self.assertEqual(s['groups'][2]['range_ft'],1.4)
        self.assertAlmostEqual(s['range_ft'],(11.57+11.82+11.31)/3)
        self.assertTrue(s['ready'] and s['updated'])
        self.assertFalse(any(g['used'] for g in rows))
        self.assertTrue(all(k not in s for k in ('bearing_deg','right_ft','forward_ft')))
        self.assertEqual(aggregate(rows,2.97,18)['age_windows'],2)

    def test_four_repeatable_weak_peaks_never_supply_a_range(self):
        rows=[group(i,1.66,[5.99,18]) for i in (4,8,12,16)]
        s=aggregate(rows,2.97,16,True)
        self.assertIsNone(s['range_ft'])
        self.assertEqual(s['strong_count'],0)
        rows[0]=group(4,1.66,[6,6])
        self.assertTrue(rows[0]['strong'])

    def test_all_strong_ranges_must_agree_without_trimming_competing_target(self):
        rows=[group(4,11,[7,8]),group(8,11.2,[8,9]),group(12,11.3,[8,9]),group(16,1.5,[6,15])]
        self.assertIsNone(aggregate(rows,2.97,16,True)['range_ft'])
        self.assertFalse(aggregate(rows[:3],2.97,14)['ready'])
        rows[-1]=group(16,1.5,[9,9],ambiguous=True)
        self.assertFalse(rows[-1]['strong'])
        self.assertAlmostEqual(aggregate(rows,2.97,16,True)['range_ft'],sum([11,11.2,11.3])/3)

    def test_missing_full_pair_or_clipping_cannot_become_strong(self):
        for row in [group(4,None,None),group(4,10,[8]),group(4,21,[20,20]),
                    group(4,10,[float('nan'),8]),group(4,10,[8,8],ambiguous=True)]:
            self.assertFalse(row['strong'])

    def test_retrospective_physical_cli_range_remains_independent_of_bearing(self):
        layout=Path.home()/'Documents/radar-field-data/cart-j14-right-left'
        cases=[
            ('20261209T212336.670939Z-live-wall-range-613ec',None,[]),
            ('20261209T215842.585823Z-live-wall-range-98a4c',11.56910865,[4,8,16]),
            ('20261209T220017.797926Z-live-wall-range-20a59',12.07738885,[4,12,16])]
        if any(not (layout/s/'slope-windows').is_dir() for s,_,_ in cases):
            self.skipTest('Retrospective physical recordings are unavailable')
        for name,expected,used in cases:
            with self.subTest(recording=name):
                result=predict_recording(layout/name)
                self.assertEqual(result['status'],'unresolved')
                self.assertIsNone(result['bearing_deg'])
                self.assertIsNone(result['point'])
                self.assertEqual(len(result['groups']),4)
                self.assertEqual([g['end_sequence'] for g in result['groups'] if g['used']],used)
                if expected is None:self.assertIsNone(result['range_ft'])
                else:self.assertAlmostEqual(result['range_ft'],expected,places=6)
