"""Rebuild the measured cart calibration for Field Cart 1.6.0 through 1.6.3."""
import argparse
from pathlib import Path
import runpy
import subprocess
import sys

from build_combined_profile import build, digest, read
from mirror.verify_mirror_profile import rebuild

HERE = Path(__file__).resolve().parent
APP = HERE.parent
MIRROR = HERE / 'mirror'
FROZEN = {
    '1.6.0': ('548a373b539aed6228d56a5b7a695a7366397d431f148a964dd94e2b5c7422e0',
              '5f3722b80d6b9e9eecd25c907c5e471455ca073f3bfdfcfe58c2343825d1af78'),
    '1.6.1': ('23e14974de031224570a5908fb67f7154b235588759cab01f963a811e190b59a',
              '527a771520d4e2777b8bdd352244767787c3c5216555457ae2e2f322ad617761'),
    '1.6.2': ('23e14974de031224570a5908fb67f7154b235588759cab01f963a811e190b59a',
              '32fef293df59e8c883f0c23b380c5aa7e7fb9e50e8576eec59d5877a02838ada'),
    '1.6.3': ('23e14974de031224570a5908fb67f7154b235588759cab01f963a811e190b59a',
              'b45a402b75a936dcf6955e7e102ab307e9a61c90022382490ffaefed6b7790cc'),
}
FAR = '1b61ecf64957c2b5ed85a5a611e36f5bb149652652434389826a022fd666b805'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('layout', type=Path, help='Extracted cart-j14-right-left field-data directory')
    parser.add_argument('--app-source', type=Path, default=APP, help='App source containing the radar package')
    parser.add_argument('--release', choices=FROZEN, default='1.6.3', help='Frozen release to verify')
    args = parser.parse_args()
    base, _ = build(args.layout, HERE, args.app_source)
    if base != read(MIRROR / 'parent-mesh.json') or base['id'] != FROZEN['1.6.0'][0]:
        raise ValueError('Field data did not reproduce the original 13-anchor mesh.')
    mesh = base
    if args.release!='1.6.0':
        training = {side:read(MIRROR / (side+'-live-features.json')) for side in ('left','right')}
        mesh = rebuild(base, read(MIRROR / 'policy.json'), training)
        if mesh != read(MIRROR / 'mesh.json'):
            raise ValueError('Mirror training receipts did not reproduce the 15-anchor mesh.')
    profile = runpy.run_path(str(args.app_source / 'radar/_combined_bearing_profile.py'))['PROFILE']
    far = read(args.layout / 'field-supplements/range-extension-after-blind-02/angle-features/far-predictor/far-rule.json')
    mesh_id, routed_id = FROZEN[args.release]
    if (mesh['id'] != mesh_id or profile['mesh_id'] != mesh_id or profile['id'] != routed_id
            or profile['far_rule'] != far or far['id'] != FAR or profile['routing']['version'] != 2
            or any(profile.get(k) != v for k, v in mesh.items() if k != 'id')
            or digest({k:v for k,v in profile.items() if k != 'id'}) != routed_id):
        raise ValueError('The measured calibration inputs differ from the bundled profile.')
    if args.release in ('1.6.2','1.6.3'):
        script='verify_six.py' if args.release=='1.6.3' else 'fit_response.py'
        command=[sys.executable, '-B', str(HERE/'angle-response'/script),'--app-source',str(args.app_source.resolve())]
        if args.release=='1.6.3':
            command.extend(['--layout',str(args.layout.resolve())])
        subprocess.run(command,check=True)
    print(f"Verified Field Cart {args.release}: {len(mesh['anchors'])} measured anchors, "
          f"{len(mesh['triangles'])} triangles, far rule and routed profile {routed_id}")


if __name__ == '__main__':
    main()
