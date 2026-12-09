"""Reproduce the mesh and verify both calibrations inside the shipped routing profile."""
import argparse
from pathlib import Path
import sys

from build_combined_profile import build, digest, read

HERE = Path(__file__).resolve().parent
APP = HERE.parent
sys.path.insert(0, str(APP))
from radar._combined_bearing_profile import PROFILE


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('layout', type=Path, help='Extracted cart-j14-right-left field-data directory')
    args = parser.parse_args()
    mesh, _ = build(args.layout, HERE, APP)
    far = read(args.layout / 'field-supplements/range-extension-after-blind-02/angle-features/far-predictor/far-rule.json')
    if (PROFILE['mesh_id'] != mesh['id'] or PROFILE['far_rule'] != far
            or any(PROFILE.get(k) != v for k, v in mesh.items() if k != 'id')
            or digest({k:v for k,v in PROFILE.items() if k != 'id'}) != PROFILE['id']):
        raise ValueError('The measured calibration inputs differ from the bundled profile.')
    print(f"Verified {len(mesh['anchors'])} calibration anchors, far rule and routed profile {PROFILE['id']}")


if __name__ == '__main__':
    main()
