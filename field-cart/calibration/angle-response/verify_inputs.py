"""Verify the 22 portable visit fixtures and, optionally, their two-channel source files."""
import argparse
import hashlib
import json
from pathlib import Path


HERE = Path(__file__).resolve().parent
BASELINE_MODEL = "527a771520d4e2777b8bdd352244767787c3c5216555457ae2e2f322ad617761"
EXPECTED_INDEX = "e0c30acd93fccb05ef7f2254e1a52970491d2f1e29b7cf14910c2261f618c88a"
FILES = ("analog-ch1.bin", "analog-ch2.bin", "capture.json", "waveform.json")


def digest(value):
    text = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(text.encode()).hexdigest()


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def fixture_matches(path, expected):
    """Git may check out the published Windows JSON with LF line endings."""
    data=path.read_bytes()
    if hashlib.sha256(data).hexdigest()==expected:
        return True
    return b'\r' not in data and hashlib.sha256(data.replace(b'\n',b'\r\n')).hexdigest()==expected


def source_groups(session):
    """Four disjoint sets of four chronological signed waveforms, including their capture metadata."""
    groups = []
    windows = sorted((session / "slope-windows").glob("window-*"))
    if len(windows) != 16:
        raise ValueError(f"Expected 16 source windows for {session.name}")
    for i in range(0, 16, 4):
        hashes = {w.name: {name: sha(w/name) for name in FILES} for w in windows[i:i+4]}
        groups.append(digest(hashes))
    return groups


def verify(layout=None):
    catalog = read(HERE / "visit-index.json")
    if catalog["id"] != EXPECTED_INDEX or digest({k:v for k,v in catalog.items() if k != "id"}) != EXPECTED_INDEX:
        raise ValueError("Visit index ID mismatch")
    visits = catalog["visits"]
    expected = {v["key"] for v in visits}
    actual = {p.stem for p in (HERE / "visits").glob("*.json")}
    if len(visits) != 22 or expected != actual or len({v["session"] for v in visits}) != 22:
        raise ValueError("The declared cohort must contain exactly 22 unique visits")
    for v in visits:
        path = HERE / "visits" / (v["key"] + ".json")
        d = read(path)
        if (not fixture_matches(path,v["file_sha256"]) or d["id"] != v["id"]
                or digest({k:x for k,x in d.items() if k != "id"}) != d["id"]
                or d["key"] != v["key"] or d["session"] != v["session"]
                or d["model_id"] != BASELINE_MODEL or len(d["groups"]) != 4):
            raise ValueError("Fixture differs from the 1.6.1 replay: " + path.name)
        if layout is not None and source_groups(layout / d["session"]) != v["native_group_sha256"]:
            raise ValueError("Signed scope data or acquisition metadata differ: " + d["session"])
    return catalog


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--layout", type=Path, help="Also verify all 352 native two-channel windows")
    args = parser.parse_args()
    data = verify(args.layout)
    print(f"Verified {len(data['visits'])} visits and 88 disjoint groups. Index {data['id']}")
