"""Marker-aligned stepped-frequency IF processing, calibration and field imaging.

Cartesian coordinates are metres (right, forward, up). Heading is positive
toward the right. Power is squared peak voltage of a window-normalized tone.
"""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import asdict, dataclass
import hashlib
import json
import math
import os
from pathlib import Path

import numpy as np

from .range_limit import OPERATING_RANGE_M, contains

C = 299792458.0
TINY = 1e-30


def db(power):
    return 10.0 * np.log10(np.maximum(power, TINY))


def fingerprint(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


@dataclass(frozen=True)
class Waveform:
    start_hz: float
    step_hz: float
    steps: int
    step_rate_hz: float

    @classmethod
    def from_meta(cls, scope):
        if "scope" in scope:
            scope = scope["scope"]
        if scope.get("marker") != "last_step_fall":
            raise ValueError("The end-of-ramp hardware marker is required.")
        return cls(float(scope["start_hz"]), float(scope["step_hz"]),
                   int(scope["steps"]), float(scope["step_rate_hz"]))

    @property
    def bandwidth_hz(self):
        return self.steps * self.step_hz


class Analyzer:
    """Sample each frequency dwell at its centre using its recorded time grid.

    The final dwell centre is the marker. A real mixer provides both signs of
    delay. Retain the positive-delay branch of each independent RX spectrum.
    """
    def __init__(self, wave, t0_s, dt_s, n_samples,guarded=False):
        self.wave = wave
        self.t0_s, self.dt_s, self.n_samples = float(t0_s), float(dt_s), int(n_samples)
        if (not all(np.isfinite([wave.start_hz, wave.step_hz, wave.step_rate_hz, t0_s, dt_s]))
                or wave.steps < 32 or min(wave.start_hz, wave.step_hz, wave.step_rate_hz, dt_s) <= 0
                or dt_s > 1/4e6 * 1.00001):
            raise ValueError("Invalid waveform or scope time grid (minimum 4 MSa/s).")
        # First external rising edge advances to programmed step 1.
        step = np.arange(1, wave.steps + 1, dtype=float)
        self.phase_timed=not bool(guarded)
        if guarded:
            # Coarse envelope joins supply an interior with bounded timing.
            # Use a fixed middle 60% and disable phase-sensitive registration.
            step=step[(step>=.20*wave.steps)&(step<=.80*wave.steps)]
        self.freq_hz = wave.start_hz + step * wave.step_hz
        self.step_time_s = (step - wave.steps) / wave.step_rate_hz
        pos = (self.step_time_s - t0_s) / dt_s
        self.i0 = np.floor(pos).astype(int)
        self.frac = pos - self.i0
        if self.i0.min() < 0 or self.i0.max() + 1 >= n_samples:
            raise ValueError("Scope window misses a programmed dwell; adjust pretrigger.")
        self.window = np.hanning(len(step))
        self.nfft = 1 << math.ceil(math.log2(8 * wave.steps))
        self.half_range_m = np.arange(self.nfft//2 + 1) * C/(2*wave.step_hz*self.nfft)
        self.center_hz = float(np.mean(self.freq_hz))
        self.resolution_m = C/(2*len(step)*wave.step_hz)
        self.effective_time_s = float(np.mean(self.step_time_s))
        # Reference every FFT bin to the physically sampled centre frequency.
        self.centering = np.exp(1j * 2*np.pi * np.arange(len(self.half_range_m))
                                * ((len(step)-1)/2) / self.nfft)
        # Epoch-relative scope times reconstructed from the raw preamble can
        # differ by floating-point roundoff. A femtosecond is far below one sample.
        settings=dict(wave=asdict(wave),t0_s=round(self.t0_s,15),
                      dt_s=round(self.dt_s,15),n=self.n_samples)
        if guarded:
            settings["guarded"]=True
        self.signature=fingerprint(settings)

    def dwell_samples(self, volts):
        volts = np.asarray(volts, float)
        if volts.shape[-2:] != (2, self.n_samples) or not np.all(np.isfinite(volts)):
            raise ValueError("Two complete finite signed IF traces are required.")
        samples = volts[..., self.i0]*(1-self.frac) + volts[...,self.i0+1]*self.frac
        # Suppress DC without removing a moving average of the radar scene.
        return samples - samples.mean(axis=-1, keepdims=True)

    def spectrum(self, volts):
        samples = self.dwell_samples(volts)
        return (np.fft.rfft(samples*self.window, n=self.nfft, axis=-1)
                * (2 / self.window.sum()) * self.centering)


@dataclass
class Background:
    fingerprint: str
    analyzer_id: str
    component: np.ndarray
    floor: np.ndarray
    threshold: np.ndarray
    raw_floor: np.ndarray
    raw_threshold: np.ndarray
    report: dict

    @property
    def profile_id(self):
        digest=hashlib.sha256((self.fingerprint+self.analyzer_id).encode())
        for arr in (self.component,self.floor,self.threshold):
            digest.update(np.ascontiguousarray(arr).tobytes())
        return digest.hexdigest()

    def save(self, path):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix(path.suffix + ".tmp")
        with temp.open("wb") as handle:
            np.savez_compressed(handle, **{k:v for k,v in vars(self).items() if k != "report"},
                                report=json.dumps(self.report, allow_nan=False), version=1)
        os.replace(temp, path)

    @classmethod
    def load(cls, path, fingerprint=None):
        with np.load(path, allow_pickle=False) as data:
            if int(data["version"]) != 1 or (fingerprint is not None and str(data["fingerprint"]) != fingerprint):
                raise ValueError("Hardware background does not match this setup.")
            return cls(str(data["fingerprint"]), str(data["analyzer_id"]),
                       *(data[k].copy() for k in ("component","floor","threshold","raw_floor","raw_threshold")),
                       json.loads(str(data["report"])))


def _train(analyzer, volts):
    result = analyzer.spectrum(volts)
    if result.shape[:2] != (64, 2) or result.ndim != 3:
        raise ValueError("Calibration requires one complete stationary 64-chirp train per view.")
    return result


def make_background(analyzer, views, fingerprint):
    if len(views) != 3:
        raise ValueError("Select two fitting views and one independent check view.")
    a, b, check = [_train(analyzer, v) for v in views]
    means = np.stack([v.mean(axis=0) for v in (a,b)])
    variance = np.maximum((a.var(axis=0)+b.var(axis=0))/2, TINY)
    common = means.mean(axis=0)
    # Restrict coherent subtraction to the near-instrument leakage gate.
    # A persistent distant reflector in different views is not hardware pickup.
    gate = analyzer.half_range_m < 1.5 * analyzer.resolution_m
    stable = (analyzer.phase_timed & (abs(means[0]-means[1])**2 < variance + 0.01*abs(common)**2)
              & (abs(common)**2 > 9*variance) & gate)
    component = np.where(stable, common, 0)
    fit = np.concatenate([a,b])
    corrected = abs(fit-component)**2
    floor = np.maximum(np.mean(corrected,axis=0), TINY)
    raw_power = abs(fit)**2
    raw_floor = np.maximum(np.mean(raw_power,axis=0), TINY)
    use = (analyzer.half_range_m >= 1.25) & (analyzer.half_range_m <= 12)
    def thresholds(power, center):
        # Maximum per scan on the predefined search interval. Fixed thereafter.
        return np.maximum(4.0, np.quantile(np.max((power/center)[...,use],axis=-1), .99, axis=0))
    threshold = thresholds(corrected, floor)
    held = abs(check-component)**2
    held_false = ((held/floor)[...,use].max(axis=-1)>threshold).sum(axis=0)
    raw_energy = (abs(check)**2).mean(axis=0)
    corrected_energy = held.mean(axis=0)
    suppression = []
    for ch in range(2):
        qualified = stable[ch]
        suppression.append(float(db(raw_energy[ch,qualified].sum()/max(corrected_energy[ch,qualified].sum(), TINY))) if qualified.any() else None)
    # The third view may disable unsafe subtraction, never adjust its fitted value.
    disabled = [s is not None and s < 3 for s in suppression]
    for ch,failed in enumerate(disabled):
        if failed:
            component[ch] = 0
            floor[ch] = raw_floor[ch]
            threshold[ch] = thresholds(raw_power, raw_floor)[ch]
    report = dict(heldout_suppression_db=suppression,subtraction_disabled=disabled,
                  stable_bins_by_rx=stable.sum(axis=1).tolist(), heldout_exceedances_of_64=held_false.tolist(),
                  noise_check_ok=(held_false<=6).tolist(), heldout_noise_ratio_db=[float(db(np.median((held/floor)[:,ch,use]))) for ch in range(2)])
    report["reference_residual_limit"]=[]
    for ch in range(2):
        cells=abs(component[ch])>0
        report["reference_residual_limit"].append(float(np.quantile(np.mean(abs(check[:,ch,cells]-component[ch,cells])**2 / floor[ch,cells],axis=1),.99))
                                                 if cells.any() else None)
    return Background(str(fingerprint), analyzer.signature, component, floor, threshold,raw_floor,
                      thresholds(raw_power,raw_floor),report)


def mark_xyz(mark):
    r, h, b = float(mark["distance_m"]), float(mark.get("height_m",0)), math.radians(float(mark["bearing_deg"]))
    if not all(np.isfinite([r,h,b])) or r <= abs(h):
        raise ValueError("Tape distance must exceed the absolute height difference.")
    horizontal = math.sqrt(r*r-h*h)
    return np.array([horizontal*math.sin(b), horizontal*math.cos(b), h])


def mount(layout):
    tx = np.asarray(layout.get("tx_m", [0,0,0]), float)
    rx = np.asarray(layout.get("rx_m", [[-.0127,0,0],[.0127,0,0]]),float)
    if tx.shape != (3,) or rx.shape != (2,3) or not np.all(np.isfinite([*tx,*rx.ravel()])):
        raise ValueError("Supply one TX offset and two RX offsets in metres.")
    return tx, rx


def _mark_observation(analyzer,bg,layout,mark,offsets):
    tx,rx = mount(layout)
    target = mark_xyz(mark)
    paths = np.linalg.norm(tx-target) + np.linalg.norm(rx-target, axis=1)
    raw = _train(analyzer, mark["volts"])
    sig = raw-bg.component
    rows = []
    axis = analyzer.half_range_m
    for ch,path in enumerate(paths):
        expected = (path+offsets[ch])/2
        use = np.flatnonzero(abs(axis-expected) <= 1.25*analyzer.resolution_m)
        if len(use)<3:
            raise ValueError("Surveyed placement is outside the measured unaliased range.")
        p = np.mean(abs(sig[:,ch])**2,axis=0)
        i = int(use[np.argmax(p[use])])
        # Peak of a windowed tone with parabolic interpolation in log power.
        if i == use[0] or i == use[-1]:
            raise ValueError("Target peak reached the search boundary. Check cable delay or placement.")
        l,m,r = db(p[i-1:i+2])
        shift = float(np.clip(.5*(l-r)/min(l-2*m+r,-1e-9),-.5,.5))
        distance = float(axis[i] + shift*(axis[1]-axis[0]))
        z = np.mean(sig[:,ch,i]/np.maximum(abs(sig[:,ch,i]),TINY))
        left = right = i
        while left>0 and p[left-1]>=p[i]/2:
            left-=1
        while right<len(p)-1 and p[right+1]>=p[i]/2:
            right+=1
        rows.append(dict(measured_path_m=2*distance,phase_rad=float(np.angle(z)),
                         phase_rms_rad=math.sqrt(max(0,-2*math.log(max(abs(z),TINY)))),
                         signal_v2=float(p[i]), detection=bool(p[i]>bg.threshold[ch]*bg.floor[ch,i]),
                         retention_db=float(db(p[i]/max(float(np.mean(abs(raw[:,ch,i])**2)),TINY))),
                         peak_width_m=float((right-left+1)*(axis[1]-axis[0]))))
    return rows


def _wrapped(angle):
    return np.angle(np.exp(1j*angle))


def fit_calibration(analyzer,background,layout,marks,repeat,geometry_prior=None):
    """Freeze the six-placement model and same-mark PLL restart observation."""
    if background is None or background.analyzer_id != analyzer.signature:
        raise ValueError("Load a compatible three-view outdoor background.")
    if len(marks)!=6 or len({(m["distance_m"],m["bearing_deg"],m.get("height_m",0)) for m in marks})!=6:
        raise ValueError("Six distinct fitting marks are required.")
    angles = [float(m["bearing_deg"]) for m in marks]
    if len(set(angles))!=3 or min(angles)>=0 or max(angles)<=0 or any(angles.count(a)!=2 for a in set(angles)):
        raise ValueError("Survey a near and far fitting mark on each of three rays.")
    geometry=dict(layout,**(geometry_prior or {}))
    tx, rx = mount(geometry)
    xyz = np.array([mark_xyz(m) for m in marks])
    readings = [_mark_observation(analyzer,background,geometry,m,[0,0]) for m in marks]
    observed = np.array([[r["measured_path_m"] for r in row] for row in readings])
    rx_dist = np.linalg.norm(xyz[:,None]-rx,axis=-1)
    # Profile over plausible electrical positions inside the operator's mechanical uncertainty.
    # Prefer the marked horn centre unless a shift reduces residuals beyond tape uncertainty.
    radius = float(geometry.get("tx_uncertainty_m",.12))
    tape_sigma = max(.005,float(layout.get("tape_sigma_m",.025)))
    candidates = []
    heights=np.linspace(-float(geometry.get("tx_height_uncertainty_m",radius)),
                         float(geometry.get("tx_height_uncertainty_m",radius)),3)
    for dx in np.linspace(-radius,radius,9):
        for dy in np.linspace(-radius,radius,9):
            for dz in heights:
                t = tx + [dx,dy,dz]
                residual = observed-rx_dist-np.linalg.norm(xyz-t,axis=1)[:,None]
                corrections = np.median(residual,axis=0)
                rms = float(np.sqrt(np.mean((residual-corrections)**2)))
                candidates.append((rms,t,corrections))
    best = min(q[0] for q in candidates)
    plausible = [q for q in candidates if q[0]<=best+2*tape_sigma]
    rms,t,corrections = min(plausible,key=lambda q:np.linalg.norm(q[1]-tx))
    near = min(range(6),key=lambda k:(abs(angles[k]),marks[k]["distance_m"]))
    if not np.allclose(mark_xyz(repeat),xyz[near],atol=1e-6):
        raise ValueError("Restart the PLL at the original near-centre mark.")
    restart = _mark_observation(analyzer,background,geometry,repeat,corrections)
    phases = np.array([[r["phase_rad"] for r in row] for row in readings])
    k = 2*np.pi*analyzer.center_hz/C
    diff = phases[:,1]-phases[:,0]-k*(rx_dist[:,1]-rx_dist[:,0])
    rel_phase = np.angle(np.mean(np.exp(1j*diff)))
    sigma = np.sqrt(np.mean(_wrapped(diff-rel_phase)**2))
    restart_phase = abs(_wrapped(np.array([r["phase_rad"] for r in restart])-phases[near]))
    stability = np.max([[r["phase_rms_rad"] for r in row] for row in [*readings,restart]],axis=0)
    gain = np.median([[r["signal_v2"] for r in row] for row in readings],axis=0)**.5
    model = dict(version=1,background_id=background.profile_id, analyzer_id=analyzer.signature,
                 layout_id=fingerprint(layout), tx_m=t.tolist(),rx_m=rx.tolist(),path_offset_m=corrections.tolist(),
                 phase_offset_rad=float(rel_phase),differential_rms_rad=float(sigma),
                 gain_ratio=(gain/gain[0]).tolist(),phase_rms_rad=stability.tolist(),restart_rad=restart_phase.tolist(),
                 fit_path_rms_m=rms,tx_uncertainty_m=max(float(np.linalg.norm(q[1]-t)) for q in plausible),
                 plausible_geometries=len(plausible),tape_sigma_m=tape_sigma,marks=readings,
                 fit_xyz_m=xyz.tolist(),
                 measured_width_m=np.median([[r["peak_width_m"] for r in row] for row in readings],axis=0).tolist(),
                 fit_bearings_deg=[min(angles),max(angles)],calibrated_ranges_m=[float(np.min(np.linalg.norm(xyz,axis=1))),float(np.max(np.linalg.norm(xyz,axis=1)))],
                 phase_valid=False,range_valid=[False,False],restart_valid=False,
                 additional_observation="Record the same reflector from a second, laterally surveyed cart station.")
    if geometry_prior:
        model["mechanical_prior"]=geometry_prior
    model["frozen_id"] = fingerprint(model)
    return model


def check_calibration(analyzer,background,layout,model,heldout):
    if len(heldout)!=2 or not min(m["bearing_deg"] for m in heldout)<0<max(m["bearing_deg"] for m in heldout):
        raise ValueError("Use one untouched mark on each side.")
    frozen = {k:v for k,v in model.items() if k!="frozen_id"}
    if (fingerprint(frozen)!=model["frozen_id"] or model["analyzer_id"]!=analyzer.signature
        or model["layout_id"]!=fingerprint(layout) or model["background_id"]!=background.profile_id):
        raise ValueError("Frozen calibration differs from the recorded fit.")
    t,rx = np.array(model["tx_m"]),np.array(model["rx_m"])
    k = 2*np.pi*analyzer.center_hz/C
    out = []
    for mark in heldout:
        geometry=dict(layout,tx_m=model["tx_m"],rx_m=model["rx_m"]) if model.get("mechanical_prior") else layout
        obs = _mark_observation(analyzer,background,geometry,mark,model["path_offset_m"])
        target = mark_xyz(mark)
        if np.min(np.linalg.norm(np.asarray(model["fit_xyz_m"])-target,axis=1))<model["tape_sigma_m"]:
            raise ValueError("A held-out mark overlaps a fitting placement.")
        mirror = target * [-1,1,1]
        def predictions(p):
            return np.linalg.norm(t-p) + np.linalg.norm(rx-p,axis=1)+model["path_offset_m"]
        predicted = predictions(target)
        opposite = predictions(mirror)
        meas = np.array([r["measured_path_m"] for r in obs])
        actual_phase = obs[1]["phase_rad"]-obs[0]["phase_rad"]
        def phase_error(p):
            dr = np.linalg.norm(rx-p,axis=1)
            return float(abs(_wrapped(actual_phase-model["phase_offset_rad"]-k*(dr[1]-dr[0]))))
        error = abs(meas-predicted)
        mirror_error = abs(meas-opposite)
        uncertainty = max(2*model["tape_sigma_m"],model["fit_path_rms_m"])
        out.append(dict(half_range_error_m=(.5*error).tolist(),observations=obs,
                        signed_rx=[("unresolved" if abs(a-b)<2*uncertainty else "correct" if a<b else "wrong") for a,b in zip(error,mirror_error)],
                        phase_error_rad=phase_error(target),mirror_phase_error_rad=phase_error(mirror)))
    valid = [bool(background.report["noise_check_ok"][ch] and all(
        row["half_range_error_m"][ch]<=min(.5,analyzer.resolution_m/2) and
        row["observations"][ch]["detection"] and row["observations"][ch]["retention_db"]>=-3 for row in out)
        and all(row[ch]["detection"] for row in model["marks"])) for ch in range(2)]
    phase_ok = (analyzer.phase_timed and all(valid) and max(model["phase_rms_rad"])<np.deg2rad(20)
                and model["differential_rms_rad"]<np.deg2rad(20)
                and all(q["phase_error_rad"]<np.deg2rad(30) and q["mirror_phase_error_rad"]-q["phase_error_rad"]>np.deg2rad(20) for q in out))
    checked = dict(model,checks=out,range_valid=valid,phase_valid=bool(phase_ok),
                   restart_valid=bool(phase_ok and max(model["restart_rad"])<np.deg2rad(15)))
    checked["calibration_id"] = fingerprint(checked)
    return checked


class FieldMapper:
    """Online normalized backprojection with replaceable in-progress passes.

    A sampled range profile is always available. Two-dimensional registration
    additionally requires an anchored pose and qualified angular information.
    """
    def __init__(self,analyzer,layout,background=None,calibration=None,channels=(0,1)):
        self.analyzer, self.layout = analyzer, dict(layout)
        self.bg, self.cal = background, calibration or {}
        if self.bg and self.bg.analyzer_id!=analyzer.signature:
            raise ValueError("Background and scope time grid differ.")
        if self.cal and (not self.bg or self.cal.get("background_id")!=self.bg.profile_id
                or self.cal.get("analyzer_id")!=analyzer.signature or self.cal.get("layout_id")!=fingerprint(layout)):
            raise ValueError("Mapping calibration and current layout or acquisition settings differ.")
        self.channels=tuple(channels)
        if not self.channels or not set(self.channels)<= {0,1}:
            raise ValueError("Select receiver 0, 1 or both.")
        self.k=2*np.pi*analyzer.center_hz/C
        dx=float(layout.get("pixel_m",.08))
        if not .025<=dx<=.5:
            raise ValueError("Supported map pixel spacing is 0.025–0.5 m.")
        self.x_m=np.arange(-6,6+.5*dx,dx)
        self.y_m=np.arange(-1,10+.5*dx,dx)
        self.x,self.y=np.meshgrid(self.x_m,self.y_m)
        self.z=float(layout.get("plane_z_m",0))
        self.dx=dx
        # Shared physical half-path axis. A qualified receiver's delay offset
        # translates the mixer frequency sampled at each physical coordinate.
        # Evaluate the endpoint directly from the signed IF dwell samples.
        # Trimming an FFT then extrapolating its last bin can fabricate an edge.
        axis=analyzer.half_range_m
        end=min(OPERATING_RANGE_M,axis[-1])
        self.ranges=np.append(axis[axis<end],end)
        valid_rx=self.cal.get("range_valid",[False,False])
        offsets=np.where(valid_rx,self.cal.get("path_offset_m",[0.,0.]),0.)/2
        measured=self.ranges[None,:]+offsets[:,None]
        self.sampled=(measured>=0)&(measured<=axis[-1])
        center_index=np.arange(len(analyzer.window))-(len(analyzer.window)-1)/2
        cycles=measured*2*analyzer.wave.step_hz/C
        self.tone_weights=(2*analyzer.window/analyzer.window.sum())*np.exp(-2j*np.pi*cycles[:,:,None]*center_index)
        if self.bg:
            self.sampled_reference=np.array([np.interp(measured[ch],axis,self.bg.component[ch]) for ch in (0,1)])
            self.sampled_floor=np.array([np.interp(measured[ch],axis,self.bg.floor[ch]) for ch in (0,1)])
        self.bearings=np.arange(-60,61,1.)
        self.range_power=np.full((2,len(self.ranges)),np.nan)
        self.raw_range_power=self.range_power.copy()
        self.passes=OrderedDict()
        self.pass_id=None
        self.group=None
        self.pose=None
        self.time=0.
        self.track=[]
        self.n=0
        self.mode="Awaiting IF"
        self.reference_mismatches=np.zeros(2,dtype=int)
        self._sum=self._weight=self._raw=self._limit=self._stamp=None

    def _new_group(self,burst,heading,tx,rx,pair):
        grid=self.x.shape
        self.group=dict(burst=burst,heading=heading,first_tx=tx.copy(),prev_tx=tx.copy(),
                        prev_rx=rx.copy(), span=0.,n=0,pair=pair,
                        z=np.zeros(grid,complex),zr=np.zeros(grid,complex),w=np.zeros(grid),
                        threshold=np.zeros(grid),stamp=np.full(grid,-np.inf))
        if not pair:
            self.group.update(looks=np.zeros(grid,int),min_transverse=np.full(grid,np.inf),
                              max_transverse=np.full(grid,-np.inf))

    def _contribution(self):
        g=self.group
        if g is None or not g["n"]:
            return None
        w=g["w"]
        den=np.maximum(w,TINY)
        s,r=abs(g["z"])**2/den,abs(g["zr"])**2/den
        if g["pair"]:
            return s,r,w,g["threshold"],g["stamp"]
        # A cell must see the aperture itself. Looks outside the cell's working
        # range or beam cannot qualify single-RX bearing elsewhere in the group.
        span=g["max_transverse"]-g["min_transverse"]
        visible=(g["looks"]>=4)&(span>=2*C/self.analyzer.center_hz)
        if not visible.any():
            return None
        return np.where(visible,s,0),np.where(visible,r,0),np.where(visible,w,0),np.where(
            visible,g["threshold"],0),np.where(visible,g["stamp"],-np.inf)

    def _end_group(self):
        result=self._contribution()
        if result is not None:
            s,r,w,limit,stamp=result
            self._sum+=s
            self._raw+=r
            self._weight+=w
            self._limit+=limit
            self._stamp=np.maximum(self._stamp,stamp)
        self.group=None

    def _pass_image(self):
        s,r,w,limits,stamp=self._sum,self._raw,self._weight,self._limit,self._stamp
        active=self._contribution()
        if active is not None:
            a,b,c,d,e=active
            s,r,w,limits,stamp=s+a,r+b,w+c,limits+d,np.maximum(stamp,e)
        observed=w>0
        den=np.where(observed,w,1.)
        return dict(power=np.where(observed,s/den,np.nan),raw=np.where(observed,r/den,np.nan),
                    threshold=np.where(observed,limits/den,np.nan),weight=w,stamp=stamp)

    def _begin_pass(self,pass_id):
        if pass_id==self.pass_id:
            return
        if self.pass_id is not None:
            self.passes[self.pass_id]=self._pass_image()
            if len(self.passes)>7:
                self.passes.popitem(last=False)
        if pass_id in self.passes:
            raise ValueError("Begin a new pass with a unique ID.")
        self.pass_id=pass_id
        self._sum=np.zeros_like(self.x)
        self._raw=np.zeros_like(self.x)
        self._weight=np.zeros_like(self.x)
        self._limit=np.zeros_like(self.x)
        self._stamp=np.full_like(self.x,-np.inf)
        self.group=None

    def add(self,volts,pose,pass_id,burst_id,time_s):
        samples=self.analyzer.dwell_samples(volts)
        if samples.ndim!=2:
            raise ValueError("Add one paired IF chirp at a time.")
        raw=np.einsum("cs,crs->cr",samples,self.tone_weights)
        corrected=raw-self.sampled_reference if self.bg else raw
        if self.bg:
            # Reference-drift checks use the original frozen instrument bins.
            # They do not supply field power, peak candidates, or coverage.
            native=None
            for ch,limit in enumerate(self.bg.report.get("reference_residual_limit",[])):
                if limit is None:
                    continue
                if native is None:
                    native=self.analyzer.spectrum(volts)-self.bg.component
                qualified=abs(self.bg.component[ch])>0
                residual=float(np.mean(abs(native[ch,qualified])**2/self.bg.floor[ch,qualified]))
                self.reference_mismatches[ch]=self.reference_mismatches[ch]+1 if residual>4*limit else 0
        self.raw_range_power=np.where(self.sampled,abs(raw)**2,np.nan)
        self.range_power=np.where(self.sampled,abs(corrected)**2,np.nan)
        self._begin_pass(pass_id)
        self.time=float(time_s)
        self.n+=1
        self.mode="Range only"
        if not pose or not pose.get("valid",False):
            self._end_group()
            self.pose=None
            return
        midpoint=np.asarray(pose["midpoint_m"],float)
        heading=float(pose["heading_rad"])
        tx=np.asarray(pose["tx_m"],float)
        rx=np.asarray(pose["rx_m"],float)
        if (midpoint.shape!=(3,) or tx.shape!=(3,) or rx.shape!=(2,3)
                or not np.all(np.isfinite([*midpoint,heading,*tx,*rx.ravel()]))):
            self._end_group()
            self.pose=None
            return
        self.pose=(midpoint.copy(),heading)
        self.track.append([self.time,*midpoint,heading,*tx,*rx.ravel()])
        if len(self.track)>8192:
            del self.track[:1024]
        valid_channels=[ch for ch in self.channels if self.cal.get("range_valid",[False,False])[ch]]
        if (not self.analyzer.phase_timed or not valid_channels or not self.bg or pose.get("position_sigma_m",0.)>.25
                or pose.get("yaw_sigma_deg",0.)>5):
            self._end_group()
            return
        pair=len(valid_channels)==2 and self.cal.get("phase_valid",False)
        # Until the RX pair passes its differential checks, image the better
        # single RX. Never add two uncalibrated complex mixer outputs.
        use=valid_channels if pair else [min(valid_channels,key=lambda ch:self.cal["phase_rms_rad"][ch])]
        g=self.group
        path_sigma=float(pose.get("path_sigma_m",np.inf))
        rf_sigma=max(self.cal["phase_rms_rad"][ch] for ch in use)
        if g is not None:
            turn=abs(float(_wrapped(heading-g["heading"])))
            mount_change=2*math.sin(turn/2)*self.cal.get("tx_uncertainty_m",.25)
            relative_sigma=float(pose.get("path_change_sigma_m",path_sigma)) if burst_id==g["burst"] else path_sigma
            phase_error=math.hypot(self.k*math.hypot(relative_sigma,mount_change),rf_sigma)
            new_epoch=(burst_id!=g["burst"] and not self.cal.get("restart_valid",False))
            spacing=max(np.linalg.norm(tx-g["prev_tx"]),np.max(np.linalg.norm(rx-g["prev_rx"],axis=1)))
            if new_epoch or spacing>.0105 or phase_error>np.deg2rad(30):
                self._end_group()
                g=None
        if g is None:
            self._new_group(burst_id,heading,tx,rx,pair)
            g=self.group
        g["burst"]=burst_id
        displacement=tx-g["first_tx"]
        transverse=np.array([math.cos(heading),-math.sin(heading)])
        g["span"]=max(g["span"],abs(float(np.dot(displacement[:2],transverse))))
        g["prev_tx"],g["prev_rx"]=tx.copy(),rx.copy()
        g["n"]+=1
        # Coordinates include all three dimensions although the output is a single plane.
        # Correct the body-relative effective TX offset if the constrained fit moved it.
        mounted_tx,_=mount(self.layout)
        offset=np.asarray(self.cal["tx_m"])-mounted_tx
        co,si=math.cos(heading),math.sin(heading)
        rigid=np.asarray(pose.get("rotation_body_to_field",[[co,si,0],[-si,co,0],[0,0,1]]),float)
        if rigid.shape!=(3,3) or not np.all(np.isfinite(rigid)):
            self._end_group()
            return
        tx=tx+rigid@offset
        dx,dy=self.x-midpoint[0],self.y-midpoint[1]
        dmid=np.sqrt(dx*dx+dy*dy+(self.z-midpoint[2])**2)
        turn_bearing=np.rad2deg(_wrapped(np.arctan2(dx,dy)-heading))
        lo,hi=self.cal.get("fit_bearings_deg",[-20,20])
        rlo,rhi=self.cal.get("calibrated_ranges_m",[2,8])
        near,far=max(1.25,rlo-self.analyzer.resolution_m),rhi+self.analyzer.resolution_m
        common=contains(dmid)&(dmid>=near)&(dmid<=far)&(turn_bearing>=lo)&(turn_bearing<=hi)
        def sector(antenna,half,offset):
            theta=np.arctan2(self.x-antenna[0],self.y-antenna[1])-heading-np.deg2rad(offset)
            return abs(_wrapped(theta))<=np.deg2rad(half)
        beam=float(self.layout.get("half_beam_deg",30))
        common &= sector(tx,beam,float(self.layout.get("horn_bearing_deg",self.layout.get("horn_deg",0))))
        if "vertical_half_beam_deg" in self.layout:
            bore=rigid@np.array([0.,1.,0.])
            elevation=np.arctan2(self.z-tx[2],np.hypot(self.x-tx[0],self.y-tx[1]))
            pitch=math.atan2(bore[2],np.linalg.norm(bore[:2]))+np.deg2rad(self.layout.get("horn_elevation_deg",0))
            common &= abs(elevation-pitch)<=np.deg2rad(self.layout["vertical_half_beam_deg"])
        for ch in use:
            common &= sector(rx[ch],float(self.layout.get("rx_half_beam_deg",beam)),0)
        iy,ix=np.nonzero(common)
        if not len(ix):
            return
        points=np.stack([self.x[iy,ix],self.y[iy,ix],np.full(len(ix),self.z)],axis=1)
        tx_dist=np.linalg.norm(points-tx,axis=1)
        paths={ch:tx_dist+np.linalg.norm(points-rx[ch],axis=1) for ch in use}
        # A two-RX phase look requires supported paths on BOTH receivers.
        # Reject unsupported cells before stamping the group. Independent looks
        # from other cart positions retain their own coverage and timestamps.
        supported=np.ones(len(ix),bool)
        for ch,path in paths.items():
            valid_axis=self.ranges[self.sampled[ch]]
            if not len(valid_axis):
                return
            supported &= contains(path/2)&(path/2>=valid_axis[0])&(path/2<=valid_axis[-1])
        iy,ix=iy[supported],ix[supported]
        if not len(ix):
            return
        if not pair:
            # Project all positions in this group's original transverse basis.
            direction=np.array([math.cos(g["heading"]),-math.sin(g["heading"])])
            transverse_pos=float(displacement[:2]@direction)
            g["looks"][iy,ix]+=1
            g["min_transverse"][iy,ix]=np.minimum(g["min_transverse"][iy,ix],transverse_pos)
            g["max_transverse"][iy,ix]=np.maximum(g["max_transverse"][iy,ix],transverse_pos)
        for ch in use:
            path=paths[ch][supported]
            half_path=path/2
            phase=self.k*path+(self.cal["phase_offset_rad"] if ch==1 and pair else 0.)
            gain=self.cal["gain_ratio"][ch] if pair else 1.
            ref=np.exp(-1j*phase)/max(gain,1e-9)
            floor=np.interp(half_path,self.ranges,self.sampled_floor[ch])/gain**2
            weight=1/np.maximum(floor,TINY)
            # A surveyed rigid-pivot uncertainty may be correlated between chirps.
            # The pose estimator supplies uncertainty of change in total path.
            if math.isfinite(path_sigma):
                weight/=1+min((path_sigma/.05)**2,1e6)
            g["z"][iy,ix]+=weight*ref*np.interp(half_path,self.ranges,corrected[ch])
            g["zr"][iy,ix]+=weight*ref*np.interp(half_path,self.ranges,raw[ch])
            g["w"][iy,ix]+=weight
            g["threshold"][iy,ix]+=weight*floor*self.bg.threshold[ch]
        g["stamp"][iy,ix]=self.time
        aperture=g["span"]>=2*C/self.analyzer.center_hz and g["n"]>=4
        if aperture and not pair:
            local_span=g["max_transverse"][iy,ix]-g["min_transverse"][iy,ix]
            aperture=bool(np.any((g["looks"][iy,ix]>=4)&(local_span>=2*C/self.analyzer.center_hz)))
        if aperture:
            self.mode="Near-field aperture"
        elif pair:
            self.mode="Calibrated RX pair · broad bearing response"

    def snapshot(self,now_s=None):
        now=self.time if now_s is None else float(now_s)
        if self.pass_id is None:
            self._begin_pass("__empty__")
        latest=self._pass_image()
        stack=[*self.passes.values(),latest]
        age_limit=float(self.layout.get("max_age_s",180))
        powers=np.stack([p["power"] for p in stack])
        weights=np.stack([np.where((now-p["stamp"]<=age_limit)&(now>=p["stamp"]),p["weight"],0) for p in stack])
        thresholds=np.stack([p["threshold"] for p in stack])
        observable=weights>0
        counts=observable.sum(axis=0)
        # Changes above the noise envelope can be moving returns. Keep the latest
        # local value and expose an ambiguity mask instead of pooling that history.
        high=observable&(powers>4*thresholds)
        weak=observable&(powers<thresholds)
        variable=high.any(axis=0)&weak.any(axis=0)&observable[-1]
        weights[:-1,variable]=0
        den=weights.sum(axis=0)
        def average(values):
            return np.divide(np.nansum(values*weights,axis=0),den,out=np.full_like(den,np.nan),where=den>0)
        power=average(powers)
        raw=average(np.stack([p["raw"] for p in stack]))
        limit=average(thresholds)
        stamp=np.max(np.stack([p["stamp"] for p in stack]),axis=0)
        data_age=np.where(den>0,now-stamp,np.nan)
        bearing,rr=np.meshgrid(np.deg2rad(self.bearings),self.ranges)
        forward=np.full_like(rr,np.nan)
        if self.pose is not None:
            pos,heading=self.pose
            xi=np.rint((pos[0]+rr*np.sin(heading+bearing)-self.x_m[0])/self.dx).astype(int)
            yi=np.rint((pos[1]+rr*np.cos(heading+bearing)-self.y_m[0])/self.dx).astype(int)
            valid=(xi>=0)&(xi<len(self.x_m))&(yi>=0)&(yi<len(self.y_m))
            # The nearest Cartesian pixel can fall just beyond the polar ray's
            # nominal distance at the cutoff, especially on a coarse grid.
            cx=self.x_m[xi.clip(0,len(self.x_m)-1)]-pos[0]
            cy=self.y_m[yi.clip(0,len(self.y_m)-1)]-pos[1]
            valid &= contains(np.sqrt(cx*cx+cy*cy+(self.z-pos[2])**2))
            forward[valid]=power[yi[valid],xi[valid]]
        return dict(x_m=self.x_m,y_m=self.y_m,power=power,latest=latest["power"].copy(),raw=raw,
                    latest_raw=latest["raw"].copy(),latest_threshold=latest["threshold"].copy(),
                    latest_weight=latest["weight"].copy(),
                    coverage=counts,weight=den,age_s=data_age,detected=(power>limit),threshold=limit,ambiguous=variable,
                    mode=self.mode,bearing_deg=self.bearings,range_m=self.ranges,forward=forward,
                    operating_range_m=OPERATING_RANGE_M,calibrated_rx=list(self.cal.get("range_valid",[False,False])),
                    range_power=self.range_power.copy(),raw_range_power=self.raw_range_power.copy(),
                    track=np.asarray(self.track),time_s=self.time,chirps=self.n,pixel_m=self.dx,
                    nominal_resolution_m=self.analyzer.resolution_m,measured_width_m=self.cal.get("measured_width_m"),
                    reference_drift_suspected=(self.reference_mismatches>=16).tolist(),
                    calibration_id=self.cal.get("calibration_id"),pass_id=self.pass_id)


def synthetic_trace(analyzer,pose,targets,rng,leakage=True):
    """Signed step-dwell mixer voltages; use only for labelled simulation."""
    seconds=analyzer.t0_s+analyzer.dt_s*np.arange(analyzer.n_samples)
    n=np.floor(seconds*analyzer.wave.step_rate_hz+analyzer.wave.steps+.5).astype(int)
    active=(n>=1)&(n<=analyzer.wave.steps)
    freq=analyzer.wave.start_hz+np.clip(n,1,analyzer.wave.steps)*analyzer.wave.step_hz
    tx,rx=np.asarray(pose["tx_m"]),np.asarray(pose["rx_m"])
    volts=rng.normal(0,.001,(2,analyzer.n_samples))
    for ch in range(2):
        for x,y,z,amp in targets:
            target=np.array([x,y,z])
            path=np.linalg.norm(tx-target)+np.linalg.norm(rx[ch]-target)
            volts[ch]+=active*amp*np.cos(2*np.pi*freq*path/C + .32*ch)
        if leakage:
            volts[ch]+=active*.02*np.cos(2*np.pi*freq*.8/C + .6*ch)
    return volts
