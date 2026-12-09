"""Two-wire acquisition. The software trigger locates the record, never a chirp.

Recognize individual ramp-duration changes in IF energy, then compare this
independent scope timeline to firmware marker times. Absence or ambiguity
leaves a full unregistered trace available for inspection.
"""
import json
from pathlib import Path
import numpy as np


def traces(directory, meta=None):
    path = Path(directory)
    if meta is None:
        meta = json.loads((path/"capture.json").read_text(encoding="utf-8"))
    volts, counts, axis = [], [], None
    for ch, info in enumerate(meta["analog_channels"],1):
        name = f"analog-ch{ch}.bin"
        if info["file"] != name:
            raise ValueError("Channel identity mismatch")
        pre = np.asarray(info["preamble"],dtype=float)
        raw = np.fromfile(path/name,dtype=np.uint8)
        if len(pre)!=10 or not np.all(np.isfinite(pre)) or pre[0]!=0 or pre[1]!=0 or pre[2]!=len(raw) or pre[4]<=0 or pre[7]<=0:
            raise ValueError("Malformed continuous IF preamble or truncated raw channel")
        t = pre[5]+(np.arange(len(raw))-pre[6])*pre[4]
        if axis is None:
            axis=t
        elif len(axis)!=len(t) or not np.allclose(t,axis,atol=.25*pre[4],rtol=0):
            raise ValueError("Continuous IF channels have different time axes")
        counts.append(raw)
        volts.append(((raw.astype(np.float32)-pre[9])*pre[7]+pre[8]).astype(np.float32))
    if len(volts)!=2 or len(axis)<2:
        raise ValueError("Continuous IF pair incomplete")
    return axis, np.stack(volts), np.stack(counts)


def save_signed_trace(path,volts):
    """Store both continuous, calibrated voltage channels before timing tests."""
    path=Path(path)
    tmp=path/"analog-volts.tmp"
    with tmp.open("wb") as stream:
        np.save(stream,volts,allow_pickle=False)
    tmp.replace(path/"analog-volts.npy")


def _runs(mask):
    edges = np.diff(np.r_[False,mask,False].astype(np.int8))
    return np.where(edges==1)[0],np.where(edges==-1)[0]


def measured_activity(volts, dt, min_duration_s):
    """Describe a long on/off transition independently of chirp assignment."""
    size = max(8,round(.00025/dt))
    bins=volts.shape[1]//size
    result=[]
    if bins<12:
        return result
    for ch,wave in enumerate(volts,1):
        rms=wave[:bins*size].reshape(bins,size).std(axis=1)
        low,high=np.quantile(rms,[.08,.92])
        if low<=0 or high<3*low:
            continue
        starts,ends=_runs(rms>(high+low)*.5)
        for a,b in zip(starts,ends):
            if a and b<bins and (b-a)*size*dt >= min_duration_s:
                result.append(dict(channel=ch,start_from_record_s=float(a*size*dt),
                    end_from_record_s=float(b*size*dt),time_bin_s=float(size*dt),
                    quiet_rms_v=float(low),active_rms_v=float(high)))
    return result


def envelope_candidates(volts, dt, n, interval_s, ramp_s, quantization):
    """Require a full set of isolated, duration-matched events with quiet guards.

    Pick rising and falling edges independently of MCU marker timestamps.
    Several plausible alignments invalidate the train. Energy edges can shift
    with scene content, so accepted cuts support guarded intensity only.
    """
    # ~8 us bins give 40 independent time slices across a nominal ramp.
    size = max(8,round(8e-6/dt))
    bdt = size*dt
    bins = volts.shape[1]//size
    results = []
    summary = []
    for ch,wave in enumerate(volts,1):
        chunks = wave[:bins*size].reshape(bins,size)
        # Broadband amplitude and a local low-frequency variation proxy handle
        # switching products and reflector beats without a fitted template.
        mean = np.mean(chunks,axis=1)
        features = [("rms",np.std(chunks,axis=1)),
                    ("low-frequency variation",abs(np.convolve(mean,np.array([-.5,0,.5]),mode="same")))]
        for kind,feat in features:
            smooth = np.convolve(feat,np.ones(3)/3,mode="same")
            median = np.median(smooth)
            mad = np.median(abs(smooth-median))*1.4826
            high = np.quantile(smooth,max(.96,1-.25*n*ramp_s/(len(wave)*dt)))
            info = {"channel":ch,"feature":kind,"quiet_level_v":float(median),
                    "upper_level_v":float(high),"candidate_count":0}
            summary.append(info)
            if high-median < max(6*mad,2*quantization[ch-1]/np.sqrt(size)):
                continue
            candidates = []
            for fraction in (.35,.50,.65):
                starts,ends = _runs(smooth>median+fraction*(high-median))
                widths = (ends-starts)*bdt
                keep = (abs(widths-ramp_s) <= max(3*bdt,ramp_s*.10))
                starts,ends=starts[keep],ends[keep]
                if fraction==.5:
                    info["candidate_count"] = len(ends)
                if len(ends)!=n or starts[0] < 4 or ends[-1] > bins-4:
                    break
                if np.any(abs(np.diff(ends)*bdt-interval_s)>2.5*bdt+interval_s*100e-6):
                    break
                if np.any(abs(np.diff(starts)*bdt-interval_s)>2.5*bdt+interval_s*100e-6):
                    break
                candidates.append(ends*bdt)
            if len(candidates)==3:
                estimates = np.stack(candidates)
                if np.max(np.ptp(estimates,axis=0)) <= 4*bdt:
                    results.append((estimates,kind,ch))
    info = {"feature_audits":summary,"bin_s":bdt,"method":"independent IF activity onset, duration, end, full count and relative spacing",
            "supports_coherent_phase":False}
    if not results:
        info["reason"] = "No unique full train of independently visible ramp-duration events on either IF channel"
        return None, info
    endpoints = np.vstack([r[0] for r in results])
    centers = np.median(endpoints,axis=0)
    spread = float(np.max(np.abs(endpoints-centers)))
    if spread > max(5*bdt,ramp_s*.12):
        info["reason"] = "Multiple IF edge interpretations disagree in absolute timing"
        return None,info
    # Absolute bias between a physical return envelope and the electrical
    # marker is uncalibrated. Include a 10%-ramp guard plus measured scatter.
    info.update(edge_repeatability_rms_s=float(np.sqrt(np.mean((endpoints-centers)**2))),
                gate_uncertainty_s=spread+2*bdt+.10*ramp_s,
                candidate_features=[{"channel":r[2],"feature":r[1]} for r in results],
                observed_end_from_record_start_s=centers.tolist())
    return centers,info
