"""Cart motion on the MCU clock. Body +X right, +Y forward, +Z up.

The error state is [position, velocity, body orientation error, ba1, bg1,
ba2, bg2]. Biases are in aligned body axes. Nominal orientation maps body
vectors into the field. Every burst needs an independently known starting
frame because firmware stops recording motion between trains.
"""
from __future__ import annotations

import csv
import json
import math
from pathlib import Path
import numpy as np

G = 9.80665
U32 = 1 << 32
AXES = ("x+", "x-", "y+", "y-", "z+", "z-")
FIELDS = ("sensor_id", "sequence", "timestamp_us", "ax", "ay", "az", "gx", "gy", "gz")
IDENTITY = np.eye(3)
UP = IDENTITY[2]


def _skew(v):
    x, y, z = v
    return np.array([[0., -z, y], [z, 0., -x], [-y, x, 0.]])


def _exp(v):
    a = float(np.linalg.norm(v))
    k = _skew(v)
    if a < .0001:
        return IDENTITY + k + .5 * (k @ k)
    return IDENTITY + math.sin(a)/a*k + ((1-math.cos(a))/(a*a))*(k@k)


def _yaw(a):
    c, s = math.cos(a), math.sin(a)
    return np.array([[c,-s,0.], [s,c,0.], [0.,0.,1.]])


def _proper_rotation(matrix):
    u, _, vh = np.linalg.svd(matrix)
    u[:, -1] *= np.linalg.det(u @ vh)
    return u @ vh


def _read(directory):
    directory = Path(directory)
    report = json.loads((directory / "session.json").read_text(encoding="utf-8-sig"))
    with (directory / "imu.csv").open(newline="", encoding="utf-8-sig") as handle:
        return _rows(csv.DictReader(handle)), report


def _rows(rows):
    if isinstance(rows, np.ndarray):
        return np.asarray(rows, dtype=np.int64).reshape(-1, 9)
    return np.asarray([tuple(int(r[k]) for k in FIELDS) if isinstance(r, dict)
                       else tuple(map(int, r)) for r in rows], dtype=np.int64).reshape(-1, 9)


def _sensor_rows(rows, report, sid):
    arr = rows[rows[:, 0] == sid]
    # Subtract the SAME train origin for both IMUs and the markers, including
    # the samples before timer wrap and when events arrive out of USB order.
    origin = int(report["imu"]["start_us"])
    ticks = ((arr[:, 2] - origin + U32//2) % U32) - U32//2
    order = np.argsort(ticks, kind="stable")
    arr, ticks = arr[order], ticks[order]
    if len(ticks) > 1 and np.any(np.diff(ticks) <= 0):
        raise ValueError(f"Ambiguous duplicate sensor {sid} timestamp")
    detail = report["imu"]["sensors"][str(sid)]
    p = detail["profile"]
    accel = arr[:, 3:6] * (float(p["accel_ng_per_lsb"]) * G * 1e-9)
    gyro = arr[:, 6:9] * math.radians(float(p["gyro_udps_per_lsb"]) * 1e-6)
    return ticks * 1e-6, arr[:, 1], accel, gyro, (abs(arr[:, 3:]) >= 32760).any(axis=1)


def _direction(label):
    if label not in AXES:
        raise ValueError(f"Unknown axis {label}")
    return IDENTITY["xyz".index(label[0])] * (1 if label[1] == "+" else -1)


def _unit(v):
    n = np.linalg.norm(v)
    if n < 1e-6:
        raise ValueError("Calibration movement is too small to identify its direction")
    return v / n


def _stability(t, a, w, clipping, duration, sid, still=True):
    if len(t) < duration * 600 or t[-1]-t[0] < duration - .15:
        raise ValueError(f"Sensor {sid} has insufficient coverage for {duration:g} seconds")
    if np.any(clipping) or np.max(np.diff(t)) > .02:
        raise ValueError(f"Sensor {sid} saturated or has a long gap")
    if still and (np.max(np.std(a, axis=0)) > .15 or
                  np.max(np.std(w, axis=0)) > .02 or not 8.8 < np.linalg.norm(a.mean(0)) < 10.8):
        raise ValueError(f"Sensor {sid} moved during the stationary measurement")


def _prep_set(directory):
    rows, report = _read(directory)
    if report.get("status") != "complete" or report.get("mode") != "imu-usb":
        raise ValueError(f"Expected complete RF-idle capture at {directory}")
    return rows, report


def calibrate_directories(stationary_dir, gravity_dirs=None, rotation_dirs=None, geometry=None):
    """Build a JSON-serializable IMU profile from fresh RF-idle recordings.

    Gravity labels refer to the cart/assembly axis pointing UP. Rotation
    labels refer to right-hand turns about the indicated signed cart axis.
    Each rotation recording starts and ends still and includes one excursion
    in the labeled direction. Return the cart off-record.
    """
    return fit_calibration(*_prep_set(stationary_dir),
                           {k: _prep_set(v) for k, v in (gravity_dirs or {}).items()},
                           {k: _prep_set(v) for k, v in (rotation_dirs or {}).items()}, geometry)


def fit_calibration(stationary_rows, session, poses=None, rotations=None, geometry=None):
    geometry = geometry or {}
    poses = poses or {}
    rotations = rotations or {}
    rows = _rows(stationary_rows)
    prepared = {key: {lab: (_rows(r), s) for lab, (r, s) in collection.items()}
                for key, collection in (("faces", poses), ("turns", rotations))}
    out = {"schema": 1, "frame": "cart right, forward, up", "sensors": {},
           "gravity_faces": sorted(poses), "rotations": sorted(rotations),
           "timing_reference": "BMI323 typical filter delays; absolute delay remains uncertain"}
    turn_rates = {}
    for sid in (1, 2):
        t, _, a, w, clip = _sensor_rows(rows, session, sid)
        _stability(t, a, w, clip, 60., sid)
        w0 = w.mean(0)
        src, dst = [_unit(a.mean(0))], [UP]
        faces = {}
        for label, (r, s) in prepared["faces"].items():
            st, _, sa, sw, clip = _sensor_rows(r, s, sid)
            _stability(st, sa, sw, clip, 1.5, sid)
            faces[label] = sa.mean(0)
            src.append(_unit(sa.mean(0))); dst.append(_direction(label))
        for label, (r, s) in prepared["turns"].items():
            st, _, sa, sw, clip = _sensor_rows(r, s, sid)
            _stability(st, sa, sw, clip, .8, sid, still=False)
            change = np.trapezoid(sw-w0, st, axis=0)
            if np.linalg.norm(change) < math.radians(12):
                raise ValueError(f"Sensor {sid}, rotation {label} needs a signed turn of at least 12 degrees")
            src.append(_unit(change)); dst.append(_direction(label))
            turn_rates.setdefault(label, {})[sid] = (st, (sw-w0) @ _unit(change))

        src, dst = np.asarray(src), np.asarray(dst)
        mount = _proper_rotation(dst.T @ src)
        misfit = np.degrees(np.arccos(np.clip(np.sum((src @ mount.T)*dst, axis=1), -1, 1)))
        if max(misfit) > 12.:
            raise ValueError(f"Sensor {sid} labeled axes disagree by {max(misfit):.1f} degrees; check orientation and turn sign")
        full = all(k in faces for k in AXES)
        if full:
            raw_axis = np.array([(faces[c+"+"]-faces[c+"-"])/(2*G) for c in "xyz"]).T
            if np.linalg.cond(raw_axis) > 1.35 or np.linalg.det(raw_axis) <= 0:
                raise ValueError("Gravity faces give a reversed or poorly conditioned sensor frame")
            accel_matrix = np.linalg.inv(raw_axis)
            accel_bias = accel_matrix @ np.mean(list(faces.values()), axis=0)
        else:
            accel_matrix = mount
            # Only the vertical component is observable in one orientation.
            accel_bias = UP * (float((mount @ a.mean(0))[2])-G)
        block_n = max(1, int(len(w)/60))
        n = (len(w)//block_n)*block_n
        blocks_a = a[:n].reshape(-1,block_n,3).mean(1) @ accel_matrix.T
        blocks_w = w[:n].reshape(-1,block_n,3).mean(1) @ mount.T
        sd_a = max(.003, float(np.std(a @ accel_matrix.T, axis=0).max()))
        sd_w = max(.0001, float(np.std(w @ mount.T, axis=0).max()))
        out["sensors"][str(sid)] = {
            "mount": mount.tolist(), "accel_matrix": accel_matrix.tolist(),
            "accel_bias": accel_bias.tolist(), "gyro_bias": (mount @ w0).tolist(),
            "accel_std": sd_a, "gyro_std": sd_w,
            "accel_bias_std": max(.015 if full else .20, float(np.std(blocks_a, axis=0).max())),
            "gyro_bias_std": max(.0005, float(np.std(blocks_w, axis=0).max())),
            "accel_delay_us": 950. if sid==2 else 1500.,
            "gyro_delay_us": 1430. if sid==2 else 1500.,
            "delay_sigma_us": 2500. if sid==1 else 1500.,
            "lever_m": list(geometry.get("imu_body_m", {}).get(str(sid), [0.,0.,0.])),
            "lever_sigma_m": float(geometry.get("lever_sigma_m", .10)),
            "lever_reference":geometry.get("lever_reference","unspecified"),
            "axis_misfit_deg": float(max(misfit)),
            "native_median_dt_us": float(np.median(np.diff(t))*1e6),
            "firmware_profile": session["imu"]["sensors"][str(sid)]["profile"]
        }
    # Estimate relative gyro filter delays in a common MCU timebase using
    # signed non-steady motion. Accept only an interior, well-defined minimum.
    if turn_rates:
        grid = np.arange(-.009, .0091, .00025)
        errs = np.zeros_like(grid)
        nr = 0
        for pair in turn_rates.values():
            t1, w1 = pair[1]; t2, w2 = pair[2]
            t = np.arange(max(t1[0],t2[0])+.012, min(t1[-1],t2[-1])-.012, .002)
            if len(t) < 25 or np.ptp(w2) < .15:
                continue
            ref = np.interp(t,t2,w2)
            errs += [np.mean((np.interp(t+d,t1,w1)-ref)**2)/max(.01,np.var(ref)) for d in grid]
            nr += 1
        i = int(np.argmin(errs))
        if nr and 0 < i < len(grid)-1 and np.min(errs[[0,-1]]) > errs[i] * 1.15:
            out["sensors"]["1"]["gyro_delay_us"] = 1430. + float(grid[i]*1e6)
            out["timing_reference"] += "; relative gyro delay estimated from signed rotations"
    out["observable_yaw"] = all(k in rotations for k in ("z+", "z-"))
    out["observable_rolling"] = (len(poses)==6 and out["observable_yaw"] and
                                 all(k in rotations for k in AXES))
    return out


class _Filter:
    def __init__(self, motion, profiles):
        self.p = np.r_[motion.get("start_xy_m", [0., 0.]), motion.get("height_m", 0.)]
        self.v = np.array(motion.get("start_velocity_mps", [0., 0., 0.]), dtype=float)
        self.R = _yaw(math.radians(motion.get("heading_deg", 0.)))
        self.b = np.zeros((2,6))
        self.profiles = profiles
        anchor = max(.0001, float(motion.get("anchor_sigma_m", .025)))
        head = math.radians(max(.01, float(motion.get("heading_sigma_deg", 1.0))))
        vel = .01 if motion.get("stop_confirmed") else float(motion.get("velocity_sigma_mps", .15))
        sig = [anchor]*3 + [vel]*3 + [math.radians(1.)]*2 + [head]
        for profile in profiles:
            sig.extend([profile.get("accel_bias_std", .2)]*3)
            sig.extend([profile.get("gyro_bias_std", .003)]*3)
        self.P = np.diag(np.square(sig))

    def correct(self, z, H, V):
        S = H @ self.P @ H.T + V
        K = np.linalg.solve(S, H @ self.P).T
        dx = K @ z
        self.p += dx[:3]
        self.v += dx[3:6]
        self.R = self.R @ _exp(dx[6:9])
        self.b += dx[9:].reshape(2,6)
        A = np.eye(21) - K @ H
        posterior = A @ self.P @ A.T + K @ V @ K.T
        # Reset covariance into the new local attitude-error tangent space.
        reset = np.eye(21)
        reset[6:9,6:9] -= .5 * _skew(dx[6:9])
        self.P = reset @ posterior @ reset.T

    def propagate(self, dt, accel, omega, wa, wg, noise_a, noise_g):
        rhalf = self.R @ _exp(omega * (.5*dt))
        a_field = rhalf @ accel - UP*G
        self.p += self.v*dt + .5*a_field*dt*dt
        self.v += a_field*dt
        self.R = self.R @ _exp(omega*dt)

        F = np.eye(21)
        F[:3,3:6] = IDENTITY*dt
        F[3:6,6:9] = -rhalf @ _skew(accel) * dt
        F[6:9,6:9] -= _skew(omega)*dt
        for i in range(2):
            k = 9+6*i
            F[3:6,k:k+3] = -wa[i]*rhalf*dt
            F[6:9,k+3:k+6] = -wg[i]*IDENTITY*dt
        F[:3,6:] = .5*dt*F[3:6,6:]
        Q = np.zeros(21)
        # A union timeline may split a native sample into shorter intervals.
        # Use densities based on the native DRDY interval in the driving noise.
        Q[3:6] = noise_a**2 * dt
        Q[6:9] = noise_g**2 * dt
        for i, profile in enumerate(self.profiles):
            k = 9+6*i
            Q[k:k+3] = (.1*profile.get("accel_bias_std",.2))**2*dt
            Q[k+3:k+6] = (.1*profile.get("gyro_bias_std",.003))**2*dt
        self.P = F @ self.P @ F.T + np.diag(Q)

    def differential(self, delta, variances):
        # A co-located body acceleration estimate and angular rate from each
        # sensor share the same true input. Differences observe relative biases.
        H = np.zeros((6,21))
        H[:,9:15] = np.eye(6)
        H[:,15:21] = -np.eye(6)
        self.correct(delta-(self.b[0]-self.b[1]), H, np.diag(variances))


def _sample(t, seq, a, sat, u, delay_s, max_dt):
    t = t-delay_s
    j = np.searchsorted(t, u, side="left")
    j = np.clip(j,1,len(t)-1)
    i = j-1
    interval = t[j]-t[i]
    good = (u >= t[i]-1e-12) & (u <= t[j]+1e-12) & (interval <= max_dt)
    good &= (((seq[j]-seq[i]) % U32)==1) & ~(sat[i] | sat[j])
    f = np.clip((u-t[i])/interval, 0, 1)
    return a[i] + (a[j]-a[i])*f[:,None], good


def _body_geometry(motion):
    rx = np.asarray(motion.get("rx_body_m", [[-.0127,0.,0.],[.0127,0.,0.]]), dtype=float)
    tx = np.asarray(motion.get("tx_body_m", [0.,0.,0.]), dtype=float)
    if rx.shape!=(2,3) or tx.shape!=(3,) or not np.all(np.isfinite(np.r_[rx.ravel(),tx])):
        raise ValueError("Expected two finite receiver offsets and one transmitter offset in metres")
    return rx, tx


def _emit(marker, state, geometry, constraints, flags, valid, mode, pivot_arm=None, timing_sigma=0.):
    rx, tx = geometry
    yaw = math.atan2(state.R[1,0], state.R[0,0])
    rigid = _yaw(yaw) if mode in ("fixed","stepped","stationary") else state.R
    p = state.p.copy()
    velocity = state.v.copy()
    P = state.P
    psig = math.sqrt(max(0., np.linalg.eigvalsh(P[:3,:3]).max()))
    asig = math.sqrt(max(0., np.linalg.eigvalsh(P[6:9,6:9]).max()))
    yaw_sigma = math.sqrt(max(0.,P[8,8]))
    if pivot_arm is not None:
        origin, arm, start_sigma, pivot_sigma, omega_z = pivot_arm
        delta = rigid @ arm
        p[:2] = (origin+delta)[:2]
        p[2] = origin[2]
        velocity = np.cross(UP*omega_z, delta)
        # Our geometrical pivot constraint is exact only within the tape and
        # angular uncertainties. Never collapse these repeated observations.
        psig = math.hypot(start_sigma, pivot_sigma, np.linalg.norm(arm)*yaw_sigma)
    rx_field = rx @ rigid.T + p
    tx_field = rigid @ tx + p
    l = float(np.linalg.norm(tx) + np.max(np.linalg.norm(rx,axis=1)))
    path = 2*psig + l*asig + timing_sigma
    return {"marker_us":int(marker), "valid":bool(valid), "x_m":float(p[0]), "y_m":float(p[1]),
            "yaw_deg":math.degrees(yaw), "heading_rad":-yaw, "midpoint_m":p.tolist(),
            "rx_m":rx_field.tolist(), "rx_a_m":rx_field[0].tolist(), "rx_b_m":rx_field[1].tolist(),
            "tx_m":tx_field.tolist(), "rotation_body_to_field":rigid.tolist(),
            "velocity_mps":velocity.tolist(), "position_sigma_m":psig, "path_sigma_m":float(path),
            "yaw_sigma_deg":math.degrees(yaw_sigma), "constraints":list(constraints),
            "flags":sorted(set(flags)), "bias_corrections_body_si":state.b.tolist()}


def estimate_burst(directory, marker_us, calibration, motion, sensors=(1,2)):
    from .mount_survey import bundle,profile_geometry,motion_geometry,add_landmarks
    rows, report = _read(directory)
    survey,layout,model=bundle(directory)
    poses=estimate_train(rows,marker_us,report,profile_geometry(calibration,survey),
                         motion_geometry(motion,layout,survey,model),sensors)
    return add_landmarks(poses,layout,survey,model)


def estimate_train(imu_rows, marker_us, session, calibration, motion, sensors=(1,2)):
    """Estimate one anchored burst. Never extrapolate across a recording gap.

    Use heading_deg positive CCW from forward, output heading_rad clockwise.
    Stationary/stepped capture requires independent confirmation of surveyed
    pose and stillness. Fixed motion uses the lever arm from surveyed pivot
    to midpoint. Rolling uses 3-D strapdown translation from known velocity.
    """
    mode = motion.get("mode")
    if mode not in ("fixed","rolling","stationary","stepped"):
        raise ValueError("Select fixed, rolling, stationary or stepped motion")
    wanted = set(sensors)
    if not wanted or not wanted.issubset({1,2}):
        raise ValueError("Select either or both installed sensors")
    markers = list(map(int,marker_us))
    if not markers:
        return []
    cfg = calibration or {}
    profiles = [cfg.get("sensors",{}).get(str(sid),{}) for sid in (1,2)]
    state = _Filter(motion, profiles)
    geometry = _body_geometry(motion)
    constraints = [mode]
    flags = []
    if motion.get("anchor_confirmed"):
        constraints.append("surveyed burst start")
    else:
        flags.append("no field anchor after recording gap")
    if mode in ("stationary","stepped"):
        if motion.get("stop_confirmed"):
            constraints.append("operator-confirmed stop")
            state.v[:] = 0.
        else:
            flags.append("stop unconfirmed")
        return [_emit(m,state,geometry,constraints,flags,not flags,mode) for m in markers]

    if not cfg.get("observable_yaw") or any(not profiles[i-1] for i in wanted):
        flags.append("signed turn calibration required")
    if mode=="fixed" and "pivot_xy_m" not in motion:
        flags.append("pivot missing")
    if mode=="rolling":
        if not cfg.get("observable_rolling"):
            flags.append("rolling calibration incomplete")
        if not (motion.get("stop_confirmed") or "start_velocity_mps" in motion):
            flags.append("initial velocity unobserved")
    if flags:
        return [_emit(m,state,geometry,constraints,flags,False,mode) for m in markers]
    if motion.get("stop_confirmed"):
        constraints.append("initial zero velocity at confirmed stop")
        state.v[:] = 0.
    pivot = None
    if mode=="fixed":
        pivot = np.r_[motion["pivot_xy_m"],state.p[2]]
        arm = state.R.T @ (state.p-pivot)
        constraints.append("no-slip planar pivot (verify witness marks)")
    rows = _rows(imu_rows)
    origin = int(session["imu"]["start_us"])
    marker_t = np.array([((m-origin+U32//2)%U32-U32//2)*1e-6 for m in markers])
    if np.any(np.diff(marker_t)<=0):
        raise ValueError("Expected strictly increasing MCU markers within a burst")
    data = {}
    timeline = [marker_t]
    report_warnings = []
    for sid in wanted:
        detail = session["imu"]["sensors"].get(str(sid),{})
        if not detail.get("profile"):
            continue
        t,seq,a,w,sat = _sensor_rows(rows,session,sid)
        if len(t)<2:
            continue
        profile = profiles[sid-1]
        if detail["profile"] != profile.get("firmware_profile",detail["profile"]):
            raise ValueError(f"Sensor {sid} scale profile changed; recalibrate layout")
        a = a @ np.asarray(profile["accel_matrix"]).T - profile["accel_bias"]
        w = w @ np.asarray(profile["mount"]).T - profile["gyro_bias"]
        da = float(profile["accel_delay_us"])*1e-6
        dg = float(profile["gyro_delay_us"])*1e-6
        data[sid] = (t,seq,a,w,sat,da,dg)
        timeline.extend([t-da,t-dg])
        if any(detail.get("stats",{}).get(k,0) for k in ("missed","overruns","errors")):
            report_warnings.append(f"sensor {sid} firmware loss")
    if not data:
        return [_emit(m,state,geometry,constraints,["no usable IMU samples"],False,mode) for m in markers]
    # Keep the two native streams intact. For efficient filter propagation,
    # trapezoidal integration below compresses native intervals into at most
    # 4 ms prediction windows, always splitting exactly at chirps/health changes.
    onsets = [max(rec[0][0]-rec[-2],rec[0][0]-rec[-1]) for rec in data.values()]
    # Both streams normally start within one DRDY period of the command.
    # A delayed stream must not discard seconds of sound data from its peer.
    start = max(0., max(onsets) if max(onsets)-min(onsets) <= .003 else min(onsets))
    tgrid = np.unique(np.concatenate([*timeline, [start,marker_t[-1]]]))
    tgrid = tgrid[(tgrid >= start-1e-12) & (tgrid <= marker_t[-1]+1e-12)]
    results = {int(i):_emit(markers[i],state,geometry,constraints,["marker before IMU support"],False,mode)
               for i in np.flatnonzero(marker_t<start-1e-12)}
    if len(tgrid)<2:
        return [results.get(i, _emit(m,state,geometry,constraints,["no IMU interval"],False,mode)) for i,m in enumerate(markers)]
    centers = .5*(tgrid[:-1]+tgrid[1:])
    widths = np.diff(tgrid)
    n = len(centers)
    accels, gyros = np.zeros((n,2,3)), np.zeros((n,2,3))
    avail = np.zeros((n,2),dtype=bool)
    lever_noise = np.zeros((n,2))
    for sid, (t,seq,a,w,sat,da,dg) in data.items():
        profile = profiles[sid-1]
        max_gap = 2.5 / session["imu"]["sensors"][str(sid)]["profile"]["odr_hz"]
        aa, oka = _sample(t,seq,a,sat,centers,da,max_gap)
        ww, okw = _sample(t,seq,w,sat,centers,dg,max_gap)
        # Central difference over a short (~10 ms) local interval suppresses
        # gyro quantization. Avoid differentiating across any outage.
        halfspan = 4
        index = np.arange(len(t))
        lo = np.maximum(index-halfspan,0); hi=np.minimum(index+halfspan,len(t)-1)
        derivative_ok = (((seq[hi]-seq[lo])%U32)==hi-lo) & ((t[hi]-t[lo]) <= (hi-lo)*max_gap)
        dw = (w[hi]-w[lo])/(t[hi]-t[lo])[:,None]
        alpha, okd = _sample(t,seq,dw,sat | ~derivative_ok,centers,dg,max_gap)
        lever = np.asarray(profile["lever_m"])
        accels[:,sid-1] = aa - np.cross(alpha, lever) - np.cross(ww,np.cross(ww,lever))
        gyros[:,sid-1] = ww
        avail[:,sid-1] = oka & okw & (okd if np.linalg.norm(lever)>1e-5 else True)
        lever_noise[:,sid-1] = profile.get("lever_sigma_m",.1)*(np.linalg.norm(alpha,axis=1)+np.sum(ww*ww,axis=1))
    marker_at = {int(np.searchsorted(tgrid,mt)):i for i,mt in enumerate(marker_t) if mt >= start-1e-12}
    health = avail[:,0].astype(int)+2*avail[:,1]
    must_split = set(marker_at) | set(np.flatnonzero(np.diff(health)!=0)+1) | {n}
    i = 0
    dead = start > .008
    last_diff = -1.
    inactive = []
    accumulated_yaw = 0.
    relative_yaw_variance = 0.
    relative_yaw_bias = 0.
    if 0 in marker_at:
        k = marker_at[0]
        results[k] = _emit(markers[k],state,geometry,constraints,["no preceding IMU interval"],False,mode)
    # Split on the first grid point at/after each desired boundary.
    split = np.array(sorted(must_split))
    while i<n:
        j = min(n,int(np.searchsorted(tgrid,tgrid[i]+.004)),int(split[np.searchsorted(split,i+1)]))
        j = max(i+1,j)
        dt = float(tgrid[j]-tgrid[i])
        mask = avail[i]
        active = np.flatnonzero(mask)
        local_flags = list(report_warnings)
        omega = np.zeros(3)
        timing_sigma = 0.
        if not len(active):
            dead = True
            local_flags.append("both IMU streams outside support")
        elif not dead:
            # Weight actual native intervals, including nonuniform DRDY timing.
            coeff = widths[i:j] / dt
            abar = np.einsum("n,njk->jk",coeff,accels[i:j])
            wbar = np.einsum("n,njk->jk",coeff,gyros[i:j])
            la = np.einsum("n,nj->j",coeff,lever_noise[i:j])
            avar = np.array([p.get("accel_std",.2)**2 for p in profiles]) + la*la
            wvar = np.array([p.get("gyro_std",.005)**2 for p in profiles])
            wa = mask.astype(float)/avar; wa /= wa.sum()
            wg = mask.astype(float)/wvar; wg /= wg.sum()
            wc = wbar - state.b[:,3:]
            ac = abar - state.b[:,:3]
            omega = wg @ wc
            accel = wa @ ac
            dis_a = np.linalg.norm(ac[1]-ac[0]) if len(active)==2 else 0.
            dis_g = np.linalg.norm(wc[1]-wc[0]) if len(active)==2 else 0.
            if dis_a > 5*math.sqrt(avar.sum()) or dis_g > 5*math.sqrt(wvar.sum()):
                local_flags.append("IMUs disagree")
            if len(active)==2 and tgrid[j]-last_diff >= .04 and not local_flags:
                state.differential(np.r_[abar[0]-abar[1],wbar[0]-wbar[1]],
                                   np.r_[[avar.sum()]*3,[wvar.sum()]*3])
                last_diff = tgrid[j]
            # Include unmodelled differential motion as process uncertainty.
            noise_a = math.sqrt(np.dot(wa*wa,avar)*.0013+(.15*dis_a)**2)
            noise_g = math.sqrt(np.dot(wg*wg,wvar)*.0013+(.15*dis_g)**2)
            if len(active)<len(wanted) or report_warnings:
                noise_a = math.hypot(noise_a,.15)
                noise_g = math.hypot(noise_g,.015)
            delay_sigma = max(profiles[k].get("delay_sigma_us",2500) for k in active)*1e-6
            speed = np.linalg.norm(state.v) if pivot is None else np.linalg.norm(arm)*abs(omega[2])
            timing_sigma = 2*delay_sigma*(speed+np.linalg.norm(omega)*max(np.linalg.norm(g) for g in geometry[0]))
            if mode=="fixed":
                omega[:2] = 0.   # cart is constrained to a level, surveyed pivot
                accumulated_yaw += abs(omega[2])*dt
                relative_yaw_variance += noise_g**2*dt
                bias_sigma = sum(wg[k]*profiles[k].get("gyro_bias_std",.003) for k in active)
                mount_error = max(math.radians(profiles[k].get("axis_misfit_deg",1.)) for k in active)
                relative_yaw_bias += (bias_sigma + abs(omega[2])*abs(math.sin(mount_error)))*dt
            state.propagate(dt,accel,omega,wa,wg,noise_a,noise_g)
        else:
            local_flags.append("re-anchor after unobserved motion")
        # Reject any chirp whose preceding integration interval lost a stream
        # in fused mode. One healthy stream can bridge the interval for later
        # poses, with increased covariance. Dual loss invalidates the frame.
        if len(active)<len(wanted):
            inactive.append("incomplete IMU coverage")
        if "IMUs disagree" in local_flags:
            inactive.append("IMUs disagree")
        if j in marker_at:
            k = marker_at[j]
            pivot_state = None
            if pivot is not None:
                pivot_state = (pivot,arm,motion.get("anchor_sigma_m",.025),
                               motion.get("pivot_sigma_m",.02),omega[2])
            valid = not dead and not inactive
            results[k] = _emit(markers[k],state,geometry,constraints,local_flags+inactive,valid,
                               mode,pivot_state,timing_sigma)
            if pivot is not None and valid:
                # A common survey anchor shifts the whole map. Its influence
                # on differential path is proportional to change in look angle.
                # 1 m is conservative for the mapper's >=1.25 m near gate.
                lever = np.linalg.norm(arm)+max(np.linalg.norm(p) for p in [*geometry[0],geometry[1]])
                travel = min(2.,accumulated_yaw)*lever
                angle_std = math.sqrt(relative_yaw_variance)+relative_yaw_bias
                start_std = float(motion.get("anchor_sigma_m",.025))
                pivot_std = float(motion.get("pivot_sigma_m",.02))
                position_change = lever*angle_std+min(2.,accumulated_yaw)*(start_std+pivot_std)
                common_shift = min(2.,travel/1.)*start_std
                heading_offset = travel*math.radians(motion.get("heading_sigma_deg",1.))
                results[k]["path_change_sigma_m"] = 2*(position_change+common_shift+heading_offset)+timing_sigma
            inactive.clear()
        i = j
    return [results[i] for i in range(len(markers))]


def compare_burst(directory, marker_us, calibration, motion, references):
    """Reprocess exactly the same inputs three ways and score untapped landmarks.

    references = list of {marker_us, x_m, y_m, yaw_deg(optional), sigma_m(optional)}
    in the field frame. Survey the RX midpoint independently at that chirp.
    Reference values are only consumed AFTER estimating every trajectory.
    """
    rows, report = _read(directory)
    from .mount_survey import bundle,profile_geometry,motion_geometry
    survey,layout,model=bundle(directory)
    calibration=profile_geometry(calibration,survey)
    motion=motion_geometry(motion,layout,survey,model)
    modes = {"ISM330IS":(1,), "BMI323":(2,), "fused":(1,2)}
    runs = {name: estimate_train(rows,marker_us,report,calibration,motion,sel)
            for name,sel in modes.items()}
    lookup = {name:{int(p["marker_us"]):p for p in run} for name,run in runs.items()}
    measurements = []
    for ref in references:
        tick = int(ref["marker_us"])
        entry = {"reference":dict(ref),"estimates":{}}
        pos = np.array([ref["x_m"],ref["y_m"]])
        for name in modes:
            pose = lookup[name].get(tick)
            if not pose or not pose["valid"]:
                entry["estimates"][name] = {"valid":False,"flags":(pose or {}).get("flags",["missing marker"])}
                continue
            error = float(np.linalg.norm(np.array(pose["midpoint_m"][:2])-pos))
            result = {"valid":True,"position_error_m":error,
                      "estimated_xy_m":pose["midpoint_m"][:2],"estimated_yaw_deg":pose["yaw_deg"]}
            if "yaw_deg" in ref:
                result["heading_error_deg"] = float((pose["yaw_deg"]-ref["yaw_deg"]+180)%360-180)
            entry["estimates"][name] = result
        if all(e["valid"] for e in entry["estimates"].values()):
            errs = [entry["estimates"][name]["position_error_m"] for name in modes]
            entry["fusion_minus_better_single_m"] = errs[2]-min(errs[:2])
            entry["fusion_worse_than_best_single"] = bool(errs[2]>min(errs[:2])+1e-9)
        measurements.append(entry)
    return {"sensors":list(modes),"motion_mode":motion["mode"],"references":measurements,
            "anchored_static":motion["mode"] in ("stationary","stepped"),
            "note":("Surveyed step positions directly constrain all estimators; drift between marks is unobserved."
                    if motion["mode"] in ("stationary","stepped") else
                    "Errors use independent midpoint observations after estimation. All runs use the same aiding.")}


def check_pivot(motion, surveyed_xy_m, surveyed_yaw_deg, survey_sigma_m=.025):
    """Validate the no-slip pivot hypothesis with an independent second pose."""
    pivot = np.asarray(motion["pivot_xy_m"],float)
    arm = np.asarray(motion["start_xy_m"],float)-pivot
    turn = math.radians(surveyed_yaw_deg-motion["heading_deg"])
    prediction = pivot + _yaw(turn)[:2,:2] @ arm
    error = float(np.linalg.norm(prediction-np.asarray(surveyed_xy_m)))
    sigma = math.hypot(survey_sigma_m,motion.get("anchor_sigma_m",.025),
                       2*math.sin(turn/2)*motion.get("pivot_sigma_m",.02),
                       np.linalg.norm(arm)*math.radians(motion.get("heading_sigma_deg",1.)))
    if abs(turn)<math.radians(5):
        finding = "insufficient turn to discriminate pivot and rolling"
    elif error>3*sigma:
        finding = "fixed pivot contradicted; check slip or use rolling motion"
    else:
        finding = "consistent with surveyed fixed pivot within uncertainty"
    return {"predicted_xy_m":prediction.tolist(),"discrepancy_m":error,"sigma_m":sigma,"finding":finding}


def summarize_comparisons(comparisons):
    all_refs = [(i,r) for i,c in enumerate(comparisons) if not c.get("anchored_static")
                for r in c["references"]]
    common = [(i,r) for i,r in all_refs if all(x["valid"] for x in r["estimates"].values())]
    metrics = {}
    for name in ("ISM330IS","BMI323","fused"):
        errors = [r["estimates"][name]["position_error_m"] for _,r in common]
        metrics[name] = {"common_checkpoints":len(errors),
                         "median_position_error_m":float(np.median(errors)) if errors else None,
                         "rms_position_error_m":float(np.sqrt(np.mean(np.square(errors)))) if errors else None}
    return {"comparisons":len(comparisons),"independent_moving_checkpoints":len(all_refs),
            "common_valid_checkpoints":len(common),"estimators":metrics,
            "fusion_worse_than_best_single":[{"comparison_index":i,"marker_us":r["reference"]["marker_us"],
                                             "additional_error_m":r["fusion_minus_better_single_m"]}
                                            for i,r in common if r.get("fusion_worse_than_best_single")],
            "static_comparisons_excluded":sum(bool(c.get("anchored_static")) for c in comparisons)}
