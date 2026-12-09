"""Incremental motion telemetry for validated native DRDY streams.

Use the cart's dual-IMU error-state filter between native-time boundaries.
The worker has no scope clock, markers, IF samples, or target measurements.
"""
from collections import deque
import json
import math
from pathlib import Path
import queue
import threading
import time

import numpy as np
from . import pose


class HeadingFilter:
    """Propagate one persistent error state for this finite train."""
    def __init__(self, calibration, motion):
        self.cfg=calibration
        self.motion=dict(motion)
        self.anchored=bool(motion.get("anchor_confirmed") and "heading_deg" in motion)
        if not self.anchored:
            self.motion["heading_deg"]=0.
        self.profiles=[calibration.get("sensors",{}).get(str(s),{}) for s in (1,2)]
        self.disabled=not calibration.get("observable_yaw") or not all(self.profiles)
        self.streams=[deque(),deque()]
        self.counts=[0,0]
        self.last_seq=[None,None]
        self.last_w=[None,None]
        self.gaps=[0,0]
        self.origin=None
        self.at=None
        self.last_publish=-1.
        self.last_bias_update=-1.
        self.dead=False
        self.systematic_sigma=0.
        self.state=pose._Filter(self.motion,self.profiles)
        self.seen_degraded=False
        self.pending_flags=set()

    def _integral(self,i,start,end,axis,delay,max_interval):
        """Native trapezoids with interpolated interval endpoints."""
        t0,t1=start+delay,end+delay
        rows=self.streams[i]
        preceding=None
        total=np.zeros(3)
        for current in rows:
            if preceding is not None and current[0]>t0 and preceding[0]<t1:
                a,b=preceding,current
                width=b[0]-a[0]
                if width<=0 or width>max_interval or (b[1]-a[1])%pose.U32!=1 or a[4] or b[4]:
                    return None
                lo,hi=max(t0,a[0]),min(t1,b[0])
                # Linear interpolant at overlap midpoint equals its trapezoid mean.
                mid=(.5*(hi+lo)-a[0])/width
                total+=(a[axis]+mid*(b[axis]-a[axis]))*(hi-lo)
            if current[0]>=t1:
                break
            preceding=current
        if not rows or rows[0][0]>t0+1e-6 or rows[-1][0]<t1-1e-6:
            return None
        return total/(t1-t0)

    def ingest(self,rows,origin,wire_profiles,received_host_s):
        self.origin=int(origin)
        if self.disabled:
            if self.last_publish<0:
                self.last_publish=0.
                return [self._invalid("Signed IMU calibration required",received_host_s)]
            return []
        for i,p in enumerate(self.profiles):
            if wire_profiles.get(i+1)!=p.get("firmware_profile",wire_profiles.get(i+1)):
                self.disabled=True
                return [self._invalid(f"Sensor {i+1} scale profile changed",received_host_s)]
        for row in rows:
            sid,seq,tick,*raw=row
            i=sid-1
            p=self.profiles[i];fp=wire_profiles[sid]
            dtick=((tick-origin+pose.U32//2)%pose.U32)-pose.U32//2
            old=self.last_seq[i]
            if old is not None:
                self.gaps[i]+=(seq-old-1)%pose.U32
            self.last_seq[i]=seq
            a=np.asarray(p["accel_matrix"])@np.asarray(raw[:3])*(fp["accel_ng_per_lsb"]*pose.G*1e-9)-p["accel_bias"]
            w=np.asarray(p["mount"])@np.asarray(raw[3:])*math.radians(fp["gyro_udps_per_lsb"]*1e-6)-p["gyro_bias"]
            self.streams[i].append((dtick,seq,a,w,max(map(abs,raw))>=32760))
            self.counts[i]+=1
        if min(self.counts)<2:
            return []
        delays=[(float(p["accel_delay_us"]),float(p["gyro_delay_us"])) for p in self.profiles]
        frontier=[r[-1][0]-max(d) for r,d in zip(self.streams,delays)]
        # A delayed second stream must not force the healthy stream to stop.
        # Sequence and time brackets are checked separately for each interval.
        finish=min(frontier) if abs(frontier[0]-frontier[1])<=8000 else max(frontier)-3000
        if self.at is None:
            self.at=max(0.,max(r[0][0]-min(d) for r,d in zip(self.streams,delays)))
            self.dead=self.at>8000
        events=[]
        while self.at+5000<=finish:
            end=self.at+5000
            flags=self._predict(end,delays,wire_profiles)
            self.pending_flags.update(flags)
            self.at=end
            for i,stream in enumerate(self.streams):
                earliest=self.at+min(delays[i])
                while len(stream)>2 and stream[1][0]<earliest:
                    stream.popleft()
            if self.last_publish<0 or end-self.last_publish>=60000:
                self.last_publish=end
                data=self._snapshot(sorted(self.pending_flags),received_host_s)
                self.pending_flags.clear()
                events.append(data)
        return events

    def _predict(self,end,delays,wire_profiles):
        dt=(end-self.at)*1e-6
        accel=np.zeros((2,3));omega=np.zeros((2,3))
        active=np.zeros(2,dtype=bool)
        for i,(da,dg) in enumerate(delays):
            max_dt=2.5e6/wire_profiles[i+1]["odr_hz"]
            a=self._integral(i,self.at,end,2,da,max_dt)
            w=self._integral(i,self.at,end,3,dg,max_dt)
            if a is None or w is None:
                self.last_w[i]=None
                continue
            lever=np.asarray(self.profiles[i].get("lever_m",[0,0,0]))
            alpha=np.zeros(3) if self.last_w[i] is None else (w-self.last_w[i])/dt
            accel[i]=a-np.cross(alpha,lever)-np.cross(w,np.cross(w,lever))
            omega[i]=w
            self.last_w[i]=w
            active[i]=True
        if not active.any():
            self.dead=True
        if self.dead:
            return ["Both IMUs lacked overlapping time support; re-anchor heading"]
        av=np.array([max(1e-8,p.get("accel_std",.2)**2) for p in self.profiles])
        wv=np.array([max(1e-10,p.get("gyro_std",.005)**2) for p in self.profiles])
        wa=active/av;wa/=wa.sum()
        wg=active/wv;wg/=wg.sum()
        wc=omega-self.state.b[:,3:]
        ac=accel-self.state.b[:,:3]
        dw=float(np.linalg.norm(wc[1]-wc[0])) if active.all() else 0.
        da=float(np.linalg.norm(ac[1]-ac[0])) if active.all() else 0.
        flags=[]
        if active.all() and dw>5*math.sqrt(wv.sum()):
            flags.append("Gyros disagree")
            self.systematic_sigma+=.5*dw*dt
        if not active.all():
            flags.append(f"Sensor {int(np.flatnonzero(~active)[0])+1} outside native time support")
        if active.all() and not flags and end-self.last_bias_update>=40000:
            self.state.differential(np.r_[accel[0]-accel[1],omega[0]-omega[1]],
                                    np.r_[[av.sum()]*3,[wv.sum()]*3])
            self.last_bias_update=end
        w=wg@wc
        # The outdoor yaw calibration establishes the vertical axis. Until
        # six-face calibration exists, project onto that supported planar axis.
        if self.motion.get("mode")!="rolling" or not self.cfg.get("observable_rolling"):
            w[:2]=0.
        noise_w=math.sqrt(float(np.dot(wg**2,wv))*.0013+(.15*dw)**2)
        noise_a=math.sqrt(float(np.dot(wa**2,av))*.0013+(.15*da)**2)
        if flags:
            noise_w=math.hypot(noise_w,.015)
            self.seen_degraded=True
        self.state.propagate(dt,wa@ac,w,wa,wg,noise_a,noise_w)
        misfit=max(math.radians(self.profiles[i].get("axis_misfit_deg",1.)) for i in np.flatnonzero(active))
        self.systematic_sigma+=abs(float(w[2]))*abs(math.sin(misfit))*dt
        return flags

    def _invalid(self,reason,stamp):
        return dict(valid=False,field_anchored=False,if_registered=False,flags=[reason],
                    received_host_s=stamp,generated_host_s=time.perf_counter(),display=f"Live IMU · {reason}")

    def _snapshot(self,flags,stamp):
        yaw=math.degrees(math.atan2(self.state.R[1,0],self.state.R[0,0]))
        change=(-yaw+self.motion.get("heading_deg",0.)+180)%360-180
        sig=math.degrees(math.sqrt(max(0.,self.state.P[8,8]))+self.systematic_sigma)
        valid=not self.dead and "Gyros disagree" not in flags
        anchored=self.anchored and valid
        data=dict(valid=valid,flags=flags,source="live native DRDY dual-IMU ESKF",if_registered=False,
                  field_anchored=anchored,mcu_tick_us=self.origin+round(self.at),time_since_train_start_s=self.at*1e-6,
                  samples={str(i+1):v for i,v in enumerate(self.counts)},sequence_gaps=self.gaps.copy(),
                  received_host_s=stamp,generated_host_s=time.perf_counter(),degraded_earlier=self.seen_degraded)
        if self.dead:
            data["display"]="Live IMU · "+flags[0]
            return data
        data.update(turn_right_deg=change,yaw_sigma_deg=sig)
        if anchored:
            data["field_heading_right_deg"]=-yaw
        absolute=f" · heading {-yaw:+.1f}°" if anchored else ""
        status=" · "+", ".join(flags) if flags else ""
        data["display"]=f"Live IMU · {abs(change):.1f}° {'right' if change>=0 else 'left'}{absolute} · yaw σ {sig:.1f}°{status}"
        return data


class HeadingWorker:
    """A lightweight nonblocking tap on validated USB batches, independent of VISA."""
    def __init__(self,path,calibration,motion,callback):
        self.path=Path(path)/"live-heading.jsonl"
        self.callback=callback
        self.filter=HeadingFilter(calibration or {},motion or {})
        self.q=queue.SimpleQueue()
        self.thread=threading.Thread(target=self._run,name="native IMU heading",daemon=False)
        self.thread.start()

    def submit(self,rows,origin,profiles,stamp):
        self.q.put((rows,origin,profiles,stamp))

    def _run(self):
        with self.path.open("x",encoding="utf-8",buffering=1) as f:
            for batch in iter(self.q.get,None):
                try:
                    events=self.filter.ingest(*batch)
                except (ValueError,IndexError,KeyError,ArithmeticError) as exc:
                    events=[self.filter._invalid(str(exc),batch[-1])]
                    self.filter.disabled=True
                    self.filter.last_publish=0.
                for data in events:
                    f.write(json.dumps(data,ensure_ascii=False,allow_nan=False)+"\n")
                    if self.callback:
                        try:
                            self.callback(data)
                        except Exception as exc:
                            f.write(json.dumps(dict(display_error=str(exc)))+"\n")

    def close(self):
        self.q.put(None)
        self.thread.join()
