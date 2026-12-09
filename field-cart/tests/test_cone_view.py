import math
import unittest

from PIL import ImageColor

from radar.cone_view import ASSUMED, cart_pixel, cone_display, current_return, polar_pixel, render_cone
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
    def test_unresolved_range_is_drawn_at_its_own_distance(self):
        for radius, status in ((6.,'provisional'), (18.5,'consensus')):
            h=RangeHistory()
            h.push(sample(16,display_range_ft=radius,range_display_status=status))
            self.assertEqual(cone_display(h),dict(kind='assumed-center',point=None,age=None,
                range_ft=radius,forward_ft=radius,right_ft=0.,bearing_deg=0.))
            for size, origin, scale in [((460,300),(230,193),6.15), ((1100,545),(398,495),21.25)]:
                im=render_cone(h,size)
                self.assertEqual(im.getpixel(polar_pixel(origin,scale,radius,0)),ImageColor.getrgb(ASSUMED))
            self.assertIsNone(h.frames[-1]['cone_point'])
            self.assertFalse(h.frames[-1]['coordinates']['bearing_supported'])
            self.assertEqual(current_return(h),(None,None))

    def test_center_fill_requires_a_current_usable_range(self):
        h=RangeHistory()
        self.assertEqual(cone_display(h)['kind'],'none')
        for fields in [dict(display_range_ft=None),dict(display_range_ft=float('nan')),dict(display_range_ft=21),
                       dict(range_display_status='weak'),dict(range_display_status='waiting'),
                       dict(range_display_status='unresolved'),dict(stale=True),dict(continuity_reset=True),
                       dict(sequence_gap=True),dict(rx_valid=[True,False]),dict(axis_kind='apparent range')]:
            with self.subTest(fields=fields):
                h.reset()
                h.push(sample(16,point=True))
                h.push(sample(17,experimental_bearing_updated=True,**fields))
                self.assertEqual(cone_display(h)['kind'],'none')
        h.push(sample(18))
        for state in ('Paused','Stopped','Awaiting fresh radar','Replay finished'):
            h.mode=state
            self.assertEqual(cone_display(h)['kind'],'none')
        h.push(sample(19,replay=True))
        h.mode='Replay finished'
        self.assertEqual(cone_display(h)['kind'],'assumed-center')

    def test_signed_or_centered_numerical_bearing_takes_precedence(self):
        for angle in (-12.,0.,12.):
            h=RangeHistory()
            f=sample(16,point=True)
            f['experimental_wall_point'].update(bearing_deg=angle,right_ft=10*math.sin(math.radians(angle)),
                                              forward_ft=10*math.cos(math.radians(angle)))
            h.push(f)
            self.assertEqual(cone_display(h)['kind'],'point')
            self.assertEqual(cone_display(h)['bearing_deg'],angle)
            h.push(sample(17))
            self.assertEqual(cone_display(h)['kind'],'point')
            h.push(sample(18,experimental_bearing_updated=True))
            self.assertEqual(cone_display(h)['kind'],'assumed-center')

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
