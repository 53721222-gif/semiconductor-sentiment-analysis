"""Shared relative paths, atomic IO and immutable pre-upgrade snapshot."""
from __future__ import annotations
import csv
import hashlib
import json
import os
import shutil
from pathlib import Path
from config import PROJECT_DIR, RAW_DIR, PROCESSED_DIR, DOCS_DIR

V2 = PROCESSED_DIR / "v2"
BACKUP = PROJECT_DIR / "data/backups/pre_step2"
RESTRICTED = PROJECT_DIR / "data/restricted"
SEED = 42
CUTOFF = "2024-07-01"

def sha256(path):
    h=hashlib.sha256()
    with Path(path).open('rb') as f:
        for b in iter(lambda:f.read(1024*1024),b''):h.update(b)
    return h.hexdigest()

def digest(obj):
    return hashlib.sha256(json.dumps(obj,ensure_ascii=False,sort_keys=True,default=str).encode()).hexdigest()

def json_write(path,obj):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    tmp=path.with_suffix(path.suffix+'.tmp')
    tmp.write_text(json.dumps(obj,ensure_ascii=False,indent=2,default=str),encoding='utf-8');tmp.replace(path)

def csv_write(path,rows,fields=None):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    rows=list(rows)
    fields=fields or list(dict.fromkeys(k for row in rows for k in row))
    tmp=path.with_suffix(path.suffix+'.tmp')
    with tmp.open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=fields,extrasaction='ignore');w.writeheader();w.writerows(rows)
    tmp.replace(path)

def csv_read(path):
    with Path(path).open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))

def snapshot():
    """Never chmod hardlinks: backup bytes are independent copies of live inputs."""
    marker=BACKUP/'snapshot_manifest.json'
    if marker.exists():return
    BACKUP.mkdir(parents=True,exist_ok=True)
    files=[p for p in (RAW_DIR/'pdfs').glob('*.pdf')]
    for folder,patterns in [(RAW_DIR,['*.csv']), (PROCESSED_DIR,['*.csv','*.json','*.zip']),
                            (DOCS_DIR,['*.md']), (PROJECT_DIR/'src',['*.py'])]:
        for pat in patterns:files.extend(folder.glob(pat))
    manifest=[]
    for p in sorted(set(files)):
        rel=p.relative_to(PROJECT_DIR);dest=BACKUP/rel;dest.parent.mkdir(parents=True,exist_ok=True)
        original_hash=sha256(p)
        if not dest.exists():shutil.copy2(p,dest)
        if sha256(dest)!=original_hash:raise RuntimeError('Snapshot conflict: '+str(rel))
        dest.chmod(0o444)
        manifest.append(dict(path=str(rel),sha256=original_hash,bytes=p.stat().st_size))
    json_write(marker,dict(files=manifest,n=len(manifest)))
    marker.chmod(0o444)
    for d in sorted([p for p in BACKUP.rglob('*') if p.is_dir()],key=lambda x:len(x.parts),reverse=True):d.chmod(0o555)
    BACKUP.chmod(0o555)

def restricted_dir():
    RESTRICTED.mkdir(parents=True,exist_ok=True);RESTRICTED.chmod(0o700)
    return RESTRICTED

def restrict(path):
    Path(path).chmod(0o600)
