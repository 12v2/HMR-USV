"""Shared, strict offline I/O. Paths in samples are POSIX and relative to the configured raw area."""
import csv
import hashlib
import json
from pathlib import Path
from collections import Counter, defaultdict

HOME = Path(__file__).resolve().parent
import sys
if str(HOME.parent) not in sys.path:sys.path.insert(0,str(HOME.parent))
from hmr_storage import paths, arg
BOATS = {'USV_01':'environment_search','USV_02':'target_recognition','USV_03':'target_tracking'}
DATASETS = dict(zip(BOATS,('EnvironmentSearchDataset','TargetRecognitionDataset','TargetTrackingDataset')))
EVENTS = ('TargetAppearanceEvents','TargetTurningEvents','TargetSpeedChangeEvents','OcclusionEvents',
          'ReappearanceEvents','MultiObjectInteractionEvents','MultiUSVObservationEvents','EnvironmentalEvents','SearchCoverageEvents')
KEYS = dict(zip(('K%02d'%i for i in range(1,16)), '首次发现 清晰识别 远距离小目标 近距离目标 目标转向 速度变化 部分遮挡 完全遮挡 遮挡后重现 多目标交叉 多艇共同观测 复杂环境 低能见度 强反光候选 目标身份关联'.split()))
def check(condition, message):
    if not condition: raise ValueError(str(message))
def sha(p):
    with Path(p).open('rb') as f: return hashlib.file_digest(f,'sha256').hexdigest()
def ident(*args):
    return hashlib.sha256(pack(args).encode()).hexdigest()[:24]
def load(p):
    return Path(p).read_text(encoding='utf-8-sig')
def read(p):
    return json.loads(load(p))
def pack(o):
    return json.dumps(o,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False)
def create(p):
    p=Path(p)
    p.parent.mkdir(parents=True,exist_ok=True)
    return p.open('x',encoding='utf-8',newline='\n')
def save(p,o):
    with create(p) as f: f.write(json.dumps(o,sort_keys=True,ensure_ascii=False,indent=2,allow_nan=False)+'\n')
def records(p):
    with Path(p).open(encoding='utf-8-sig') as f:
        for line in f: yield json.loads(line)
def rows(p):
    with Path(p).open(encoding='utf-8-sig',newline='') as f: yield from csv.DictReader(f)
def parts(p):
    for path in sorted(p.glob('part_*.jsonl')): yield from records(path)
def within(base,name):
    check(not Path(name).is_absolute() and '..' not in Path(name).parts, name)
    result=(base/name).resolve(strict=True)
    check(result.is_relative_to(base.resolve()),name)
    return result
def protect(raw,out):
    raw=Path(raw).resolve(strict=True)
    out=Path(out).resolve()
    check(not out.is_relative_to(raw) and not raw.is_relative_to(out),'output must be outside source')
    check(not out.exists(),f'Choose a new output: {out}')
    out.mkdir(parents=True,exist_ok=False)

