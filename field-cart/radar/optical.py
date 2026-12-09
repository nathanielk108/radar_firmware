"""Independent planar camera anchors for finite-train gaps.

Two coplanar printed markers define the field and cart. Dynamic anchors use
the observed rotation signature on the camera and the calibrated body gyros.
Constant angular speed cannot establish camera/MCU clock offset.
"""
from collections import deque
import csv
import math
import threading
import time

import numpy as np
from .units import length


class OpticalTrack:
    def __init__(self, side_m=.12, device=0):
        self.side = side_m
        self.device = device
        self.rows = deque(maxlen=9000)
        self.stop = threading.Event()
        self.lock = threading.Lock()
        self.status = "Starting camera"
        self.thread = threading.Thread(target=self._read, daemon=True)
        self.thread.start()

    def _read(self):
        import cv2
        cap = cv2.VideoCapture(self.device,cv2.CAP_DSHOW)
        try:
            if not cap.isOpened():
                self.status="Camera unavailable"
                return
            detector=cv2.aruco.ArucoDetector(cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_50))
            s=self.side/2
            field=np.array([[-s,s],[s,s],[s,-s],[-s,-s]],np.float32)
            while not self.stop.is_set():
                ok, frame=cap.read()
                now=time.perf_counter()
                if not ok:
                    self.status="No camera frame"
                    break
                corners,ids,_=detector.detectMarkers(frame)
                by_id={} if ids is None else dict(zip(ids.ravel(),corners))
                if 0 not in by_id or 1 not in by_id:
                    self.status="Camera needs both printed markers"
                    continue
                projected=by_id[0].reshape(4,2)
                px=np.min(np.linalg.norm(projected-np.roll(projected,1,axis=0),axis=1))
                h=cv2.getPerspectiveTransform(projected,field)
                cart=cv2.perspectiveTransform(by_id[1],h).reshape(4,2)
                lengths=np.linalg.norm(cart-np.roll(cart,1,axis=0),axis=1)
                err=np.max(abs(lengths-self.side))
                if px<38 or err>self.side*.08:
                    self.status="Camera geometry failed size/tilt check"
                    continue
                axis=(cart[0]+cart[1]-cart[2]-cart[3])/2
                center=cart.mean(axis=0)
                row=(now,float(center[0]),float(center[1]),math.atan2(axis[0],axis[1]),
                     float(max(.002,err,2*self.side/px)))
                with self.lock:
                    self.rows.append(row)
                self.status=f"Two tags · cart ({length(center[0])}, {length(center[1])})"
        except Exception as e:
            self.status=str(e)
        finally:
            cap.release()

    def window(self,start,end):
        with self.lock:
            return [r for r in self.rows if start<=r[0]<=end]


def match_anchor(video, imu_rel_s, imu_yaw_rad):
    """Align independently timestamped angle changes. Reject repeated/flat solutions."""
    rows=np.asarray(video,float)
    t=np.asarray(imu_rel_s,float)
    ang=np.unwrap(imu_yaw_rad)
    if len(rows)<8 or len(t)<4 or t[-1] < .12:
        raise ValueError("Insufficient observed motion for a camera anchor.")
    if np.any(np.diff(t)<=0) or np.any(np.diff(rows[:,0])<=0):
        raise ValueError("Camera and IMU clocks must increase monotonically.")
    rates=np.diff(ang)/np.diff(t)
    if np.ptp(rates)<max(math.radians(5.),.15*float(np.mean(abs(rates)))):
        raise ValueError("Steady angular speed leaves the optical clock offset unobservable.")
    vt=rows[:,0]
    va=np.unwrap(rows[:,3])
    origins=np.arange(vt[0],vt[-1]-t[-1],.005)
    if len(origins)<3 or np.ptp(ang)<np.deg2rad(1.5):
        raise ValueError("Camera alignment needs a measured change in turn rate.")
    errors=[]
    for origin in origins:
        window=vt[(vt>=origin-.03)&(vt<=origin+t[-1]+.03)]
        if len(window)<3 or np.diff(window).max()>.12:
            errors.append(np.inf)
            continue
        pred=np.interp(origin+t,vt,va)
        errors.append(float(np.sqrt(np.mean(((pred-pred[0])-(ang-ang[0]))**2))))
    e=np.asarray(errors)
    best=int(np.argmin(e))
    candidates=origins[e<e[best]+np.deg2rad(.35)]
    if e[best]>np.deg2rad(1.) or not len(candidates) or np.ptp(candidates)>.085:
        raise ValueError("Camera/IMU clock offset ambiguous. Reacquire a measured mark.")
    start=origins[best]
    x,y,heading,unc=[float(np.interp(start,vt,col)) for col in (rows[:,1],rows[:,2],va,rows[:,4])]
    lag=max(.035,float(np.ptp(candidates))+.02)
    velocity=[float((np.interp(start+.05,vt,col)-np.interp(start-.05,vt,col))/.10)
              for col in (rows[:,1],rows[:,2])]
    return dict(start_xy_m=[x,y], heading_deg=-math.degrees(heading), start_velocity_mps=velocity+[0.],
                anchor_sigma_m=unc+lag*np.linalg.norm(velocity),
                heading_sigma_deg=math.degrees(max(unc/.12,e[best]))+
                    lag*math.degrees(np.max(abs(np.gradient(ang,t)))),
                anchor_confirmed=True,stop_confirmed=False,camera_alignment_s=lag,
                camera_match_rms_deg=math.degrees(e[best]))
