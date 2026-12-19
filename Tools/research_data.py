"""Create derived RGB indexes and stream samples without modifying the mission archive."""
import csv
import hashlib
import json
from pathlib import Path
import sys
from hmr_storage import paths, safe_join

ROLES = dict(zip(("Dataset-S","Dataset-R","Dataset-T"),("environment_search","target_recognition","target_tracking")))
class ModelRegistry:
    def __init__(self):
        self.models = {}
    def register(self, role, name, version, adapter):
        if role not in ROLES.values() or (role,name,version) in self.models:
            raise ValueError("Invalid role or duplicate model")
        self.models[role,name,version] = adapter
    def resolve(self, role, name, version):
        return self.models[role,name,version]

def metadata(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))

def index(raw, destination):
    from stage2_index import publish
    return publish(paths().resolve(raw,'raw'),paths().resolve(destination,'roles',True),ROLES)
def load(root,dataset,split,*,include_supervision=False,history=False,messages=False):
    storage=paths()
    root=storage.resolve(root,'roles') if root is not None else storage.legacy_roles
    dataset = dataset.replace("_", "-")
    if split == "val":
        split = "validation"
    if dataset not in ROLES or split not in ("train","validation","test","ood_test"): raise ValueError("Invalid selection")
    formal = dataset.replace("-", "_")
    if (Path(root) / formal / "manifest.json").is_file():
        from benchmark_release import load_release
        yield from load_release(root, formal, split, include_supervision, history, messages)
        return
    directory=Path(root)/dataset
    receipt=directory/"release.json"
    if not receipt.exists():raise ValueError("Rebuild this dataset from approved stage-2 archives")
    seal=metadata(receipt);index_path=directory/"index.jsonl"
    if seal.get("protocol")!=3 or hashlib.sha256(index_path.read_bytes()).hexdigest()!=seal.get("index_sha256"):
        raise ValueError("Index does not match the approved release")
    with index_path.open() as stream:
        for line in stream:
            row=json.loads(line)
            if row["split"]==split:
                if include_supervision: yield row
                else:
                    from stage2_index import model_inputs
                    yield model_inputs(row,root,history,messages)
def role_records(role, *, version=None, sequences=False, include_supervision=False):
    """Stream original identities without duplicating images. No automatic data partition."""
    storage=paths()
    folder=storage.role(role,version)
    if version in ('V1','V1.2'):
        if not include_supervision:raise ValueError('Old role archives provide annotation-only records')
        if sequences and not (version=='V1' and role=='target_tracking'):raise ValueError('No sequence archive for this selection')
        for file in sorted(folder.glob('Mission_*/*.jsonl')):
            with file.open(encoding='utf-8-sig') as stream:
                for line in stream:yield json.loads(line)
        return
    if sequences and role!='target_tracking':raise ValueError('Only target_tracking has per-target sequences')
    if sequences and not include_supervision:raise ValueError('Use temporal_frames for the input-only view')
    name=('sequences' if sequences else 'keyframes') if role=='target_tracking' else 'samples'
    with (folder/(name+'.jsonl')).open(encoding='utf-8-sig') as stream:
        for line in stream:
            row=json.loads(line)
            if row['role_id']!=role:raise ValueError('Role or release mismatch')
            if include_supervision:yield row
            else:
                from input_policy import inference_view
                yield inference_view(row['inputs'],row['usv_id'],row['timestamp_utc'],row['mission_id'],legacy=True)

def temporal_frames(sample, *, version=None, include_supervision=False):
    storage=paths()
    dataset=storage.dataset(version or storage.cfg['roleVersion'])
    ref=sample.get('frames_ref') or sample['temporal_ref']
    with safe_join(dataset,ref).open(encoding='utf-8-sig') as stream:
        for frame_id,line in enumerate(stream,1):
            row=json.loads(line)
            if any(row[k]!=sample[k] for k in ('sequence_id','mission_id','usv_id','role_id','scenario_id','sensor_id')) or row['frame_id']!=frame_id:
                raise ValueError('Broken temporal reference')
            if include_supervision:yield row
            else:
                from input_policy import inference_view
                yield inference_view(row['inputs'],row['usv_id'],row['timestamp_utc'],row['mission_id'],legacy=True)

def image_path(sample, legacy_directory=None):
    storage=paths()
    if legacy_directory is not None:
        path=storage.archive_image(sample,storage.resolve(legacy_directory,'roles'))
    else:
        ref=sample.get('image_ref') or sample.get('path')
        if not ref and sample.get('scope')=='annotation_only' and sample.get('sensor_id')=='rgb':
            ref=f"{sample['usv_id']}/RGB/frame_{int(sample['frame_id']):06d}.png"
        if not ref:raise ValueError('Expected a single frame with an image reference')
        if ref.startswith(sample['usv_id']+'/'):
            if not sample['mission_id'].startswith('Mission_'):raise ValueError('Missing mission')
            matches=[storage.raw_ref('/'.join([v,sample['scenario_id'],sample['mission_id'],ref])) for v in ('MaritimeV1','MaritimeV12')]
            path,=[p for p in matches if p.is_file()]
        else:path=storage.raw_ref(ref)
    if not path.is_file():raise FileNotFoundError(path)
    return path

if __name__=="__main__": index(*sys.argv[1:])

