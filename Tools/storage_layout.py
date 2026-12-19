"""Prepare an empty configured tree and optional compatibility links for immutable archives."""
import os,shutil,argparse,json,hashlib
from pathlib import Path
from hmr_storage import paths,AREAS,safe_join,ROLE_FOLDERS

def sha(path):
    with path.open('rb')as f:return hashlib.file_digest(f,'sha256').hexdigest()

def exact_copy(f,dest,expected):
    if sha(f)!=expected:raise ValueError('Unexpected source content: '+str(f))
    if not dest.exists():
        dest.parent.mkdir(parents=True,exist_ok=True)
        with f.open('rb')as a,dest.open('xb')as b:shutil.copyfileobj(a,b)
    if sha(dest)!=expected:raise ValueError('Destination mismatch: '+str(dest))

def initialize(s):
    for key in AREAS:getattr(s,key).mkdir(parents=True,exist_ok=True)
    for folder in [s.review/'Submissions',s.experiments/'Reports',s.experiments/'Batches',s.experiments/'Cache',
                   s.experiments/'Stage2QA',s.models/'Weights',s.models/'Checkpoints']:
        folder.mkdir(parents=True,exist_ok=True)

def aliases(s):
    # Only old unmodifiable packages need these names. Configured I/O never targets a link.
    pairs=[(s.root/'CollectedData',s.raw),(s.dataset('V1')/'MaritimeV1',s.raw/'MaritimeV1'),
           (s.dataset('V1.2')/'MaritimeV12',s.raw/'MaritimeV12')]
    for group in ('Stage2Validation','ResearchValidation'):
        pairs.append((s.roles/'Validation'/group/'Raw',s.raw/'Validation'/group/'Raw'))
    for alias,target in pairs:
        if not target.is_dir() or not alias.parent.is_dir() or alias==target:continue
        if not target.resolve().is_relative_to(s.root.resolve()) or not alias.parent.resolve().is_relative_to(s.root.resolve()):
            raise ValueError('Link outside configured root')
        if not os.path.lexists(alias):
            try:
                os.symlink(os.path.relpath(target,alias.parent),alias,target_is_directory=True)
            except OSError as e:
                if os.name!='nt' or getattr(e,'winerror',None)!=1314:raise
                import _winapi
                _winapi.CreateJunction(str(target),str(alias))
        if not alias.samefile(target):raise ValueError('Conflicting legacy path: '+str(alias))
        print('compatibility',alias,'->',target)

def role12(s,inventory):
    # Copy original role logs without synthesizing a split or promoting failed missions.
    refs={p:h for h,p in (l.split('  ',1)for l in inventory.read_text(encoding='utf-8').splitlines())}
    count=0
    for n,role in zip(('search','recognition','tracking'),ROLE_FOLDERS):
        for f in sorted((s.raw/'MaritimeV12').glob('*/Mission_*/RoleTasks/'+n+'.jsonl')):
            dest=s.role(role,'V1.2')/f.parents[1].name/f.name
            h=refs[f.relative_to(s.root).as_posix()]
            if not dest.resolve().is_relative_to(s.roles.resolve()):raise ValueError(dest)
            exact_copy(f,dest,h)
            count+=1
    print('V1.2 archived role logs',count)

def publish_roles(s,source,version):
    # Closed new releases only. Never overwrite existing role files.
    folder=s.resolve(s.role_dir(version),'roles',True)
    files=[]
    for name in ROLE_FOLDERS.values():
        for f in sorted((source/name).glob('*.jsonl')):
            files.append((f,folder/name/f.name,sha(f)))
    if len(files)!=4 or folder.exists():raise ValueError('Expected four role files and a new version')
    folder.mkdir(parents=True,exist_ok=False)
    for f,target,h in files:exact_copy(f,target,h)

if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('--legacy-links',action='store_true')
    p.add_argument('--v12-archive',type=Path)
    args=p.parse_args();s=paths();initialize(s)
    if args.legacy_links:aliases(s)
    if args.v12_archive:role12(s,args.v12_archive)
    print(json.dumps(s.describe(),ensure_ascii=False))

