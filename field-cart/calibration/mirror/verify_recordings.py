"""Recompute the signed covariance features from the two physical mirror training sessions."""
import argparse
import hashlib
from pathlib import Path
import sys
import numpy as np
from verify_mirror_profile import read

HERE = Path(__file__).resolve().parent


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("layout",type=Path)
    parser.add_argument("--app-source",type=Path,default=HERE.parent.parent)
    args=parser.parse_args()
    sys.path.insert(0,str(args.app_source.resolve()))
    from radar.experimental_bearing import ExperimentalBearing
    from radar.live_range import LiveRange
    from radar.parked_range import load_profile

    for side in ("left","right"):
        receipt=read(HERE/(side+"-live-features.json"))
        session=args.layout/receipt["session"]
        rp=load_profile(session/"calibration/parked-range.json")
        if receipt["range_profile_id"]!=rp["id"]:
            raise ValueError(f"{side} training range calibration differs")
        engine=LiveRange(rp)
        measurement=ExperimentalBearing(rp)
        max_difference=np.zeros(2)
        for group_index,row in enumerate(receipt["rows"]):
            group=[]
            for i,window in enumerate(row["windows"]):
                folder=session/"slope-windows"/window
                for name,expected in receipt["signed_window_sha256"][window].items():
                    if hashlib.sha256((folder/name).read_bytes()).hexdigest()!=expected:
                        raise ValueError(f"{side} input bytes differ at {window}/{name}")
                frame=engine.feed(folder)
                if frame["capture_sequence"]!=group_index*4+i+1 or not frame["new_measurement"]:
                    raise ValueError("Training sequence is incomplete or rejected")
                group.append(folder.resolve())
            measurement.paths.clear()
            measurement.paths.extend(group)
            actual=measurement._observation(frame)
            if abs(actual["range_ft"]-row["range_ft"])>1e-8:
                raise ValueError(f"Paired range differs at {side} group {group_index+1}")
            differences=abs(np.asarray(actual["feature"])-np.asarray(row["feature"]))
            max_difference=np.maximum(max_difference,differences)
            # Training used SciPy polyphase resampling, the portable runtime uses
            # the equivalent NumPy Kaiser filter. Check residual numerical noise.
            if max(differences)>5e-5 or not np.allclose(actual["min_power_over_empty_db"],row["min_power_over_empty_db"],rtol=0,atol=5e-5):
                raise ValueError(f"Signed receiver feature differs at {side} group {group_index+1}")
        print(f"{side}: 16 physical windows, 4 paired ranges. Largest feature differences "
              f"{max_difference[0]:.3g} dB, {max_difference[1]:.3g} Fisher coherence.")

if __name__=="__main__":
    main()
