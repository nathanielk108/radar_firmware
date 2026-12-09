"""Known-motion fixtures exercise only estimator math and gap handling."""
import math
import unittest
import numpy as np
from radar import pose


def fixture(seconds=.8, omega=.3, origin=4294954000, body_accel=(0.,0.,0.), rate=None, frames=None):
    streams=[]
    session={"imu":{"start_us":origin,"sensors":{}}}
    cal={"observable_yaw":True,"observable_rolling":True,"sensors":{}}
    for sid,hz in [(1,833),(2,800)]:
        scale={"odr_hz":hz,"accel_ng_per_lsb":61000,"gyro_udps_per_lsb":8750}
        t=np.arange(0,seconds,1/hz)
        seq=np.arange(len(t))+1100
        ac=np.tile(np.array(body_accel)+pose.UP*pose.G,(len(t),1))
        sign=1. if sid==1 else -1.
        # Distinct fixed offsets and different native mounting rotations.
        R=pose._yaw(.3*sign) if frames is None else frames[sid]
        gym=np.array([.004,-.008,.002])*sign
        am=np.array([.025,-.012,.018])*sign
        w=np.tile(np.asarray(rate) if rate is not None else np.array([0.,0.,omega]),(len(t),1))
        a_raw=np.rint(((ac+am)@R)/(scale["accel_ng_per_lsb"]*pose.G*1e-9))
        w_raw=np.rint(((w+gym)@R)/math.radians(scale["gyro_udps_per_lsb"]*1e-6))
        rows=np.column_stack((np.full(len(t),sid),seq,(origin+np.rint(t*1e6).astype("int64"))%pose.U32,a_raw,w_raw)).astype("int64")
        streams.append(rows)
        session["imu"]["sensors"][str(sid)]={"profile":scale}
        cal["sensors"][str(sid)]=dict(accel_matrix=R,mount=R,accel_bias=am,gyro_bias=gym,
                                     gyro_delay_us=0,accel_delay_us=0,lever_m=[0,0,0],lever_sigma_m=.01,
                                     accel_std=.02,gyro_std=.001,accel_bias_std=.01,gyro_bias_std=.001,
                                     firmware_profile=scale)
    return np.concatenate(streams),session,cal


MOTION=dict(mode="fixed",anchor_confirmed=True,heading_deg=0.,start_xy_m=[0.,1.],
            pivot_xy_m=[0.,0.],height_m=.7,stop_confirmed=False)


class PoseTests(unittest.TestCase):
    def test_signed_pivot_wrap_and_lever(self):
        rows,s,c=fixture()
        st=s["imu"]["start_us"]
        times=[(st+i)%pose.U32 for i in [20000,300000,700000]]
        pp=pose.estimate_train(rows,times,s,c,MOTION)
        self.assertTrue(all(p["valid"] for p in pp), pp)
        p=pp[-1]
        self.assertAlmostEqual(p["heading_rad"],-.21,places=3)
        np.testing.assert_allclose(p["midpoint_m"],[-math.sin(.21),math.cos(.21),.7],atol=.0002)
        self.assertGreater(p["rx_b_m"][0],p["rx_a_m"][0])
        self.assertGreater(p["path_sigma_m"],0.)

    def test_dead_stream_and_frame(self):
        rows,s,c=fixture()
        st=s["imu"]["start_us"]
        rel=(rows[:,2]-st)%pose.U32
        omitted=(rel>.2e6)&(rel<.4e6)
        times=[st+i for i in (100000,300000,500000,700000)]
        single=pose.estimate_train(rows[~(omitted & (rows[:,0]==2))],times,s,c,MOTION)
        self.assertEqual([p["valid"] for p in single],[True,False,False,True])
        both=pose.estimate_train(rows[~omitted],times,s,c,MOTION)
        self.assertEqual([p["valid"] for p in both],[True,False,False,False])
        self.assertEqual(both[0]["midpoint_m"],single[0]["midpoint_m"])
        no_anchor=pose.estimate_train(rows,times,s,c,dict(MOTION,anchor_confirmed=False))
        self.assertFalse(any(p["valid"] for p in no_anchor))

    def test_rolling_from_stop(self):
        rows,s,c=fixture(omega=0.,body_accel=(.4,0.,0.))
        t=s["imu"]["start_us"]+700000
        motion=dict(mode="rolling",anchor_confirmed=True,heading_deg=0.,start_xy_m=[0.,0.],
                    stop_confirmed=True)
        p=pose.estimate_train(rows,[t],s,c,motion)[0]
        self.assertTrue(p["valid"],p)
        self.assertAlmostEqual(p["x_m"],.4*.7**2/2,places=3)
        self.assertAlmostEqual(p["velocity_mps"][0],.28,places=3)
        self.assertFalse(pose.estimate_train(rows,[t],s,c,dict(motion,stop_confirmed=False))[0]["valid"])

    def test_measured_stops(self):
        rows,s,c=fixture()
        t=s["imu"]["start_us"]+100000
        motion=dict(MOTION,mode="stepped",heading_deg=-18.)
        self.assertFalse(pose.estimate_train(rows,[t],s,None,motion)[0]["valid"])
        p=pose.estimate_train(rows,[t],s,None,dict(motion,stop_confirmed=True))[0]
        self.assertTrue(p["valid"])
        self.assertAlmostEqual(p["heading_rad"],math.radians(18.))

    def test_six_face_calibration(self):
        rows,s,_=fixture(seconds=60.,omega=0)
        poses,turns={},{}
        for label in pose.AXES:
            direction=pose._direction(label)
            rr,ss,_=fixture(seconds=2.,body_accel=(direction-pose.UP)*pose.G,omega=0)
            poses[label]=(rr,ss)
            rr,ss,_=fixture(seconds=2.,rate=.4*direction)
            turns[label]=(rr,ss)
        profile=pose.fit_calibration(rows,s,poses,turns)
        self.assertTrue(profile["observable_rolling"])
        for sid,sign in [(1,1.),(2,-1.)]:
            np.testing.assert_allclose(profile["sensors"][str(sid)]["mount"],pose._yaw(sign*.3),atol=.003)
        turns["z-"]=turns["z+"]
        with self.assertRaisesRegex(ValueError,"disagree"):
            pose.fit_calibration(rows,s,poses,turns)

    def test_pivot_check(self):
        a=math.radians(25)
        self.assertIn("consistent",pose.check_pivot(MOTION,[-math.sin(a),math.cos(a)],25)["finding"])
        self.assertIn("contradicted",pose.check_pivot(MOTION,[.85,.9],25)["finding"])


if __name__=="__main__":
    unittest.main()
