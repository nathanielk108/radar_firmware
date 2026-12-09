"""Explicitly simulated RF fixture for deterministic tests and demonstration."""
import math

import numpy as np

from .imaging import (Analyzer, Waveform, check_calibration, fit_calibration, make_background,
                      mark_xyz, mount, synthetic_trace)


def demo_layout():
    return dict(id="simulation",tx_m=[0.,.16,.02],rx_m=[[-.0127,0.,0.],[.0127,0.,0.]],
                half_beam_deg=30.,plane_z_m=0.,tx_uncertainty_m=.002,
                provenance="Synthetic geometry for software replay")


def demo_pose(heading_rad,layout,anchor=(0,0),radius=.9):
    tx,rx=mount(layout)
    c,s=math.cos(heading_rad),math.sin(heading_rad)
    rot=np.array([[c,s,0.],[-s,c,0.],[0.,0.,1.]])
    mid=np.array([anchor[0]+radius*s,anchor[1]+radius*(c-1),0.])
    return dict(valid=True,midpoint_m=mid.tolist(),heading_rad=float(heading_rad),
                tx_m=(rot@tx+mid).tolist(),rx_m=(rx@rot.T+mid).tolist(),
                path_sigma_m=.0004,position_sigma_m=.0002,yaw_sigma_deg=.02)


def demo_profiles(layout=None,analyzer=None):
    layout=demo_layout() if layout is None else layout
    analyzer=analyzer or Analyzer(Waveform(5705000000.,767708.,254,800000.),-.000340,1/4e6,1600)
    rng=np.random.default_rng(20261209)
    pose=demo_pose(0,layout)
    def train(targets):
        return np.stack([synthetic_trace(analyzer,pose,targets,rng) for _ in range(64)])
    bg=make_background(analyzer,[train([]) for _ in range(3)],"SIMULATED-FIXTURE")
    def mark(angle,distance):
        m=dict(bearing_deg=angle,distance_m=distance,height_m=0.)
        return dict(m,volts=train([(*mark_xyz(m),.1)]))
    fit=[mark(a,r) for a in (-20,0,20) for r in (3.,6.)]
    frozen=fit_calibration(analyzer,bg,layout,fit,mark(0.,3.))
    cal=check_calibration(analyzer,bg,layout,frozen,[mark(-20,4.),mark(20,5.)])
    return analyzer,layout,bg,cal
