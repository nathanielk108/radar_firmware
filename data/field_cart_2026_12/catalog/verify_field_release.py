"""Validate a downloaded field release and optionally reconstruct the original December 5 ZIP."""
import argparse
import csv
import hashlib
import json
import zipfile
from pathlib import Path

BLOCK=2**20

def hashed(stream, second=None):
    h=hashlib.sha256()
    while block:=stream.read(BLOCK):
        h.update(block)
        if second is not None:second.update(block)
    return h.hexdigest()

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory",nargs="?",type=Path,default=Path(__file__).resolve().parent)
    parser.add_argument("--join-historical",type=Path,metavar="ORIGINAL.zip",
                        help="write a new file from the historical parts after verification")
    args=parser.parse_args()
    root=args.directory.resolve()
    with (root/"FIELD-SHA256SUMS.txt").open(encoding="utf8") as f:
        for line in f:
            digest,name=line.rstrip().split("  ",1)
            with (root/name).open("rb") as stream:
                if hashed(stream)!=digest:raise ValueError("Asset hash differs: "+name)
    index=json.loads((root/"FIELD-RELEASE.json").read_text(encoding="utf8"))
    with (root/"FIELD-FILES.csv").open(encoding="utf8",newline="") as csvfile:
        sources=list(csv.DictReader(csvfile))
    current=[r for r in sources if r.get("current","1")=="1"]
    if len({r["path"] for r in current})!=len(current):raise ValueError("Duplicate current indexes")
    if len({(r["path"],r["asset"]) for r in sources})!=len(sources):raise ValueError("Duplicate archive member")
    if len(current)!=index["current_payload_files"]:raise ValueError("Current source census differs")
    restored={}
    for asset in index["current_archives"]:
        wanted={r["path"]:r for r in sources if r["asset"]==asset}
        restored.update({name:row["sha256"] for name,row in wanted.items()})
        with zipfile.ZipFile(root/asset) as z:
            if len(z.namelist())!=len(wanted) or set(z.namelist())!=set(wanted):
                raise ValueError("Archive membership differs: "+asset)
            for name,row in wanted.items():
                if z.getinfo(name).file_size!=int(row["bytes"]):raise ValueError("Size differs: "+name)
                with z.open(name) as f:
                    if hashed(f)!=row["sha256"]:raise ValueError("Member hash differs: "+name)
    if restored!={r["path"]:r["sha256"] for r in current}:
        raise ValueError("Extracting in catalog order does not reconstruct the final census")
    historical=index["historical"]
    h=hashlib.sha256()
    for part in historical["parts"]:
        with (root/part).open("rb") as f:hashed(f,h)
    if h.hexdigest()!=historical["original_sha256"]:raise ValueError("Reassembled historical bytes differ")
    if args.join_historical:
        with args.join_historical.open("xb") as out:
            for part in historical["parts"]:
                with (root/part).open("rb") as f:
                    while block:=f.read(BLOCK):out.write(block)
    print(f'Verified {len(current)} current files, {len(sources)-len(current)} previous versions and all {len(historical["parts"])} historical parts. Original historical ZIP SHA-256 {h.hexdigest()}.')

if __name__=="__main__":main()
