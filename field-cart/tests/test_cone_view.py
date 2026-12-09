import math
import unittest

from radar.cone_view import cart_pixel, current_return, polar_pixel, render_cone
from radar.live_range_view import RangeHistory
from test_live_range_view import frame


def sample(sequence, point=False, **fields):
    data = dict(frame(sequence * .25, estimate=10.), capture_sequence=sequence,
                continuity_epoch=1, source_session='first', display_range_ft=10.)
    if point:
        angle = math.radians(20)
        data['experimental_wall_point'] = dict(status='tentative', range_ft=10., bearing_deg=20.,
            forward_ft=10*math.cos(angle), right_ft=10*math.sin(angle),
            range_domain_ft=[6,20], group_span_deg=[18,20])
        data['experimental_bearing_updated'] = True
    return dict(data, **fields)


class ConeTests(unittest.TestCase):
    def test_signed_polar_coordinates_use_equal_scales(self):
        self.assertEqual(cart_pixel((250,510),20,10,-4), (170,310))
        self.assertEqual(cart_pixel((250,510),20,10,4), (330,310))
        for lateral in (-4,0,4):
            angle=math.degrees(math.atan2(lateral,10))
            self.assertEqual(polar_pixel((250,510),20,math.hypot(10,lateral),angle),
                             cart_pixel((250,510),20,10,lateral))

    def test_carry_only_between_contiguous_updates(self):
        for fields in [dict(capture_sequence=18),dict(continuity_epoch=2),dict(source_session='second'),
                       dict(stale=True),dict(display_range_ft=None),dict(display_range_ft=15.),
                       dict(rx_valid=[False,True]),dict(elapsed_s=8.),dict(experimental_bearing_updated=True)]:
            with self.subTest(fields=fields):
                h=RangeHistory()
                h.push(sample(16,point=True))
                h.push(sample(17,**fields))
                self.assertEqual(current_return(h),(None,None))
        h=RangeHistory()
        h.push(sample(16,point=True))
        for i in (17,18,19):
            h.push(sample(i))
            point,age=current_return(h)
            self.assertEqual(point['bearing_deg'],20.)
            self.assertEqual(age,(i-16)*.25)
        h.push(sample(20))
        self.assertEqual(current_return(h),(None,None))

    def test_stopped_and_finished_replay_and_current_range(self):
        h=RangeHistory()
        h.push(sample(16,point=True))
        active=render_cone(h)
        for state in ('Paused','Stopped','Awaiting fresh radar','Replay finished'):
            h.mode=state
            self.assertEqual(current_return(h),(None,None))
        h.push(sample(16,point=True,replay=True))
        h.mode='Replay finished'
        self.assertIsNotNone(current_return(h)[0])
        h.reset()
        h.push(sample(16,estimate_ft=1.4,display_range_ft=12.))
        self.assertEqual(h.frames[-1]['estimate'],12.)
        self.assertEqual(current_return(h),(None,None))
        self.assertNotEqual(render_cone(h).tobytes(),active.tobytes())
        for size in ((500,320),(765,400),(1100,545)):
            self.assertEqual(render_cone(h,size).size,size)
