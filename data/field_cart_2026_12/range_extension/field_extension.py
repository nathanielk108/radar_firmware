"""Package a completed field extension and verify that extraction is append-only."""
import argparse
import csv
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import zipfile

HERE=Path(__file__).resolve().parent
WORK=HERE.parent
ASSETS=HERE/"assets"
RAW=Path.home()/"Documents"/"radar-field-data"
LAYOUT=RAW/"cart-j14-right-left"
STUDY=LAYOUT/"field-supplements"/"range-extension-after-blind-02"
BASE=WORK/"publish-field"/"assets"
BASE_SHA="3cbdaced578755d6aa7386dbdaabcc5cf5b9faacb004e42255685dc215cf96bd"

def sha(source):
    if isinstance(source,bytes):return hashlib.sha256(source).hexdigest()
    with source.open("rb") as f:return hashlib.file_digest(f,"sha256").hexdigest()

def read(p):return json.loads(p.read_text(encoding="utf-8-sig"))

def serialized(obj):return (json.dumps(obj,indent=2,sort_keys=True,ensure_ascii=False,allow_nan=False)+"\n").encode()

def verify(index):
    manifest=read(index)
    if Path(manifest["archive"]).name!=manifest["archive"]:raise ValueError("Archive must be adjacent to its index")
    archive=index.parent/manifest["archive"]
    if manifest["archive_sha256"]!=sha(archive):raise ValueError("ZIP SHA-256 differs")
    expected={r["member"]:r for r in manifest["files"]}
    if len(expected)!=len(manifest["files"]):raise ValueError("Duplicate index paths")
    with zipfile.ZipFile(archive) as z:
        if len(z.namelist())!=len(expected) or set(z.namelist())!=set(expected):raise ValueError("Unexpected members")
        for name,row in expected.items():
            normalized=name.replace(chr(92),"/")
            if normalized.startswith("/") or ".." in normalized.split("/") or ":" in normalized:raise ValueError("Invalid extraction path")
            if z.getinfo(name).file_size!=row["bytes"]:raise ValueError("Size differs: "+name)
            with z.open(name) as f:
                if hashlib.file_digest(f,"sha256").hexdigest()!=row["sha256"]:raise ValueError("Member hash differs: "+name)
    return manifest

def stage_sources(stage):
    if not re.fullmatch(r"ext-\d{2}(?:-redo\d*)?",stage):raise ValueError("Invalid placement key")
    source=read(STUDY/"field-index.json")[stage]
    if source.get("stage")!=stage or not source.get("closed"):raise ValueError("Acquisition is still open")
    if any(not (STUDY/f"{stage}-{k}.json").exists() for k in ("locked","survey")):raise ValueError("Awaiting the locked score and survey")
    score=read(STUDY/f"{stage}-locked.json");survey=read(STUDY/f"{stage}-survey.json")
    digest=hashlib.sha256(json.dumps({k:v for k,v in score.items() if k!="id"},sort_keys=True,separators=(",",":")).encode()).hexdigest()
    source_keys=("stage","live","controls","finished_utc")
    if score["id"]!=digest or survey["score_id"]!=digest or any(score["source"].get(k)!=source.get(k) for k in source_keys):
        raise ValueError("Score, survey and acquisition identity disagree")
    if source.get("finished_utc","")>score["scored_utc"] or score["scored_utc"]>survey["surveyed_utc"]:
        raise ValueError("Score/survey timestamps are inconsistent")
    files={}
    def native(p):
        files["radar-field-data/"+p.relative_to(RAW).as_posix()]=p
    window_counts={}
    for kind in ("live","controls"):
        p=Path(source[kind]).resolve()
        if p.parent!=LAYOUT or p.name!=read(p/"manifest.json")["session"]:raise ValueError("Wrong session identity")
        m=read(p/"manifest.json")
        if m.get("state")!="closed" or m["settings"].get("opaque_mark")!=stage:raise ValueError("Wrong or incomplete placement")
        windows=sorted((p/"slope-windows").glob("window-*"))
        if len(windows)!=m["windows"] or any(read(w/"waveform.json").get("status")!="complete" for w in windows):
            raise ValueError("Incomplete saved scope windows")
        if read(p/"operator-supplement-survey.json")!=survey:raise ValueError("Session survey differs")
        for f in p.rglob("*"):
            if f.is_file():native(f)
        window_counts[kind]=len(windows)
    if read(Path(source["live"])/"locked-supplement-range.json")!=score:raise ValueError("Session score differs")
    for f in STUDY.rglob("*"):
        rel=f.relative_to(STUDY)
        if f.is_file() and any(k==stage or k.startswith(stage+"-") and not k.startswith(stage+"-redo") for k in rel.parts):
            native(f)
        elif f.is_file() and f.name in ("near-training.json","far-training.json","near-assessment.json","far-assessment.json") and (
                stage in f.read_text(encoding="utf8") or any(p in f.read_text(encoding="utf8") for p in (Path(source["live"]).name,Path(source["controls"]).name))):
            native(f)
    prefix=f"derived/range-extension-after-blind-02/{stage}/"
    files[prefix+"acquisition-entry.json"]=serialized(source)
    for label in ("capture","score"):
        p=WORK/f"range_supplement_{label}.py";files[prefix+p.name]=p
    angle_program=WORK/"range_extension_angles.py"
    angle_files=any("angle-features/" in name for name in files)
    if angle_files and angle_program.is_file():
        files[prefix+angle_program.name]=angle_program
    wave_program=WORK/"range_extension_waveforms.py"
    if any(name.endswith("-waveforms.json") for name in files) and wave_program.is_file():
        files[prefix+wave_program.name]=wave_program
    assessment_program=WORK/"range_extension_assessment.py"
    if any(name.endswith("-assessment.json") for name in files) and assessment_program.is_file():
        files[prefix+assessment_program.name]=assessment_program
    meta=dict(stage=stage,range_summary=score["range_summary"],survey=survey,locked_score_id=digest,
              windows=window_counts,sessions={k:Path(source[k]).name for k in ("live","controls")},
              base_checksum_manifest_sha256=BASE_SHA)
    return meta,files

def campaign_sources():
    register=read(STUDY/"field-index.json")
    if not register or not all(e.get("closed") for e in register.values()):
        raise ValueError("Waiting for all started acquisitions to close")
    files={}
    placements=[]
    for stage in register:
        meta,stage_files=stage_sources(stage)
        files.update(stage_files)
        placements.append(meta)
    for f in STUDY.rglob("*"):
        if f.is_file():files["radar-field-data/"+f.relative_to(RAW).as_posix()]=f
    # Keep any locally generated campaign report alongside the source data.
    app=WORK.parent/"outputs/RadarMapper"
    for f in app.iterdir():
        name=f.stem.lower()
        if f.is_file() and f.suffix.lower() in (".md",".html",".csv",".json",".png") and (
                f.name=="Near and far reflector survey.md" or "extension" in name or "supplement" in name or
                "6 ft" in name and "18 ft" in name):
            files["derived/range-extension-after-blind-02/reports/"+f.name]=f
    report_program=WORK/"field_extension_summary.py"
    if report_program.is_file():files["derived/range-extension-after-blind-02/reports/"+report_program.name]=report_program
    for f in [WORK/"freeze_far_predictor.py",*sorted(WORK.glob("far-cli-test-*.json"))]:
        if f.is_file():files["derived/range-extension-after-blind-02/predictor-checks/"+f.name]=f
    packages=[]
    for index in sorted(ASSETS.glob("field-extension-ext-*.sha256.json")):
        item=read(index)
        packages.append(dict(stage=item["stage"],revision=item["revision"],radial_survey_ft=item["survey"]["nominal_range_ft"],
                             archive=item["archive"],archive_bytes=item["archive_bytes"],archive_sha256=item["archive_sha256"],
                             index=index.name,index_sha256=sha(index),members=len(item["files"])))
    files["derived/range-extension-after-blind-02/campaign/catalog.json"]=serialized(
        dict(base_checksum_manifest_sha256=BASE_SHA,placements=[m["stage"] for m in placements],packages=packages))
    return dict(stage="campaign",placements=placements,base_checksum_manifest_sha256=BASE_SHA),files

def base_paths():
    if sha(BASE/"FIELD-SHA256SUMS.txt")!=BASE_SHA:raise ValueError("Unexpected base release")
    checksum=next(line.split("  ")[0] for line in (BASE/"FIELD-SHA256SUMS.txt").read_text(encoding="utf8").splitlines()
                  if line.endswith("  FIELD-FILES.csv"))
    if sha(BASE/"FIELD-FILES.csv")!=checksum:raise ValueError("Base path inventory differs")
    with (BASE/"FIELD-FILES.csv").open(encoding="utf8",newline="") as f:return {r["path"] for r in csv.DictReader(f)}

def audit():
    paths=base_paths()
    register,inputs=campaign_sources()
    covered=set()
    total=0
    archives=sorted(ASSETS.glob("*.sha256.json"))
    for idx in archives:
        m=verify(idx)
        for row in m["files"]:
            name=row["member"]
            if name in paths:raise ValueError("Extraction path would be replaced: "+name)
            paths.add(name)
            covered.add((row["source_member"],row["sha256"]))
            total+=1
    missing=[p for p,f in inputs.items() if (p,sha(f)) not in covered]
    if missing:raise ValueError("New or changed campaign files remain: "+str(missing))
    print(json.dumps(dict(verified_archives=len(archives),verified_members=total,matched_source_paths=len(inputs),
             base_paths_replaced=0,missing_source_paths=0,stages=[p["stage"] for p in register["placements"]])))

def pack(stage):
    base=base_paths()
    ASSETS.mkdir(exist_ok=True)
    published={};prior=[]
    for index in sorted(ASSETS.glob("*.sha256.json")):
        m=read(index)
        for r in m["files"]:
            if r["member"] in published:raise ValueError("Previous supplements contain duplicate extraction paths")
            published[r["member"]]=r["sha256"]
        if m["stage"]==stage:prior.append(m)
    info,inputs=campaign_sources() if stage=="campaign" else stage_sources(stage)
    members={};rows=[]
    for member,p in sorted(inputs.items()):
        if member in base:raise ValueError("Refusing to replace base-release member: "+member)
        h=sha(p);original=member
        if member in published:
            if published[member]==h:continue
            # Preserve new bytes as a separate revision alongside the original released path.
            member=f"derived/range-extension-after-blind-02/{stage}/revisions/{h[:16]}/"+member
            if published.get(member)==h:continue
            if member in published:raise ValueError("Revision path collision")
        members[member]=p
        rows.append(dict(member=member,source_member=original,bytes=len(p) if isinstance(p,bytes) else p.stat().st_size,sha256=h))
    if not members:
        if not prior:raise ValueError("No new files for this placement")
        print(f"{stage}: already fully packaged, {len(prior)} archive(s)")
        return
    version=len(prior)+1
    title=f"field-extension-{stage}-r{version:02d}"
    prefix=f"derived/range-extension-after-blind-02/{stage}/release-r{version:02d}/"
    entry=dict(info,revision=version,files=rows,
               extraction="Extract into the same parent as the base release's radar-field-data directory. All member paths are new. A changed source is preserved under revisions/ without overwriting the released original.")
    payload=serialized(entry)
    internal=prefix+"placement.json"
    if internal in base or internal in published:raise ValueError("Published manifest collision")
    members[internal]=payload
    rows.append(dict(member=internal,source_member=internal,bytes=len(payload),sha256=sha(payload)))
    archive=ASSETS/(title+".zip");index=ASSETS/(title+".sha256.json")
    if index.exists():raise FileExistsError(index)
    with tempfile.TemporaryDirectory(dir=ASSETS) as staging:
        staged=Path(staging)/archive.name
        if archive.exists():
            # A stopped process may have committed only the ZIP. Verify and recover its index.
            os.link(archive,staged)
        else:
            with zipfile.ZipFile(staged,"w",compression=zipfile.ZIP_DEFLATED,compresslevel=1) as z:
                for name,p in members.items():
                    if isinstance(p,bytes):z.writestr(name,p)
                    else:z.write(p,name)
        info.update(archive=archive.name,revision=version,archive_bytes=staged.stat().st_size,archive_sha256=sha(staged),files=rows)
        staged_index=Path(staging)/index.name
        staged_index.write_bytes(serialized(info))
        verify(staged_index)
        for name,p in inputs.items():
            d=sha(p)
            if not any(r["source_member"]==name and r["sha256"]==d for r in rows) and d not in (published.get(name),published.get(f"derived/range-extension-after-blind-02/{stage}/revisions/{d[:16]}/"+name)):
                raise ValueError("Source changed during packaging: "+name)
        if not archive.exists():os.link(staged,archive)
        elif sha(archive)!=info["archive_sha256"]:raise FileExistsError("Conflicting concurrent package")
        os.link(staged_index,index)
    print(f"{title}: {len(rows)} files, {archive.stat().st_size} bytes, SHA-256 {info['archive_sha256']}")
    print(json.dumps({k:info[k] for k in ("stage","range_summary","survey","windows") if k in info},ensure_ascii=False))

if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    group=cli.add_mutually_exclusive_group(required=True)
    group.add_argument("--stage");group.add_argument("--campaign",action="store_true")
    group.add_argument("--verify",type=Path);group.add_argument("--audit",action="store_true")
    a=cli.parse_args()
    if a.verify:
        x=verify(a.verify);print(f"Verified {x['archive']}, {len(x['files'])} members")
    elif a.audit:audit()
    else:pack("campaign" if a.campaign else a.stage)
