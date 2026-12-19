"""Copy the legacy project layout into a NEW storage tree. No moves, source writes or clobber."""
from __future__ import annotations
import argparse, concurrent.futures, hashlib, json, os, shutil, sys, time, uuid
from collections import Counter
from pathlib import Path
from itertools import islice
from hmr_storage import Storage, PROJECT, AREAS, safe_join

def require(condition, msg):
    if not condition: raise ValueError(str(msg))

def digest(path):
    with path.open('rb') as f: return hashlib.file_digest(f,'sha256').hexdigest()

def load(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))

def write(path,obj):
    with path.open('x',encoding='utf-8',newline='\n')as f:
        json.dump(obj,f,ensure_ascii=False,sort_keys=True,indent=2);f.write('\n')

def inventory(folder):
    def fail(error):raise error
    for root,dirs,files in os.walk(folder,onerror=fail):
        dirs.sort()
        for name in dirs+files:
            f=Path(root)/name
            require(not (getattr(os.lstat(f),'st_file_attributes',0)&1024 or f.is_symlink()),'source link '+str(f))
        for name in sorted(files):
            f=Path(root)/name
            yield f,f.relative_to(folder)

def names(project,store,reports):
    """Only known sources of the archived HMR-USV project, never adjacent Unity projects."""
    main=project.parent/'CollectedData'
    legacy=project/'CollectedData'
    archive=project/'RoleDatasets'
    for d in (main,legacy,archive):
        require(d.is_dir() and d.resolve()==d,d)
        for f,rel in inventory(d):
            top=rel.parts[0]
            if d==legacy:targets=[store.raw/'ProjectLegacy'/rel]
            elif d==archive:
                if top=='MaritimeV13':
                    sub=rel.relative_to(top)
                    targets=[store.dataset('V1.3')/sub]
                    if sub.parts[0] in store.role_folders.values():targets.append(store.role_dir('V1.3')/sub)
                else:targets=[store.roles/store.cfg['legacyRoles']/rel]
            else:
                targets=[store.raw/rel]
                if top in ('MaritimeReview','MaritimeV12Reviews'):
                    version='V1' if top=='MaritimeReview' else 'V1.2'
                    targets.append(store.dataset(version)/rel)
                    if version=='V1' and rel.name in ('search.jsonl','recognition.jsonl','tracking.jsonl'):
                        role=dict(zip(('search','recognition','tracking'),store.role_folders.values()))[rel.stem]
                        targets.append(store.role_dir(version)/role/rel.parent.name/rel.name)
            yield f,targets
    for group in ('Stage2Validation','ResearchValidation','Phase2Validation'):
        folder=project.parent/group
        if not folder.is_dir():continue
        for f,rel in inventory(folder):
            top=rel.parts[0]
            if top=='Raw':target=store.raw/'Validation'/group/rel
            elif top in ('RoleDatasets','Stage2RoleDatasets'):target=store.roles/'Validation'/group/rel
            elif len(rel.parts)==1:target=store.experiments/'Legacy'/group/rel
            else:continue
            yield f,[target]
    for parent,label in [(project,'Project'),(reports,'Reports')]:
        if parent is None:continue
        for f in sorted(parent.iterdir()):
            if f.is_file() and f.name.startswith(('P2','HMR-USV-')) and f.suffix in ('.html','.sha256','.json') and 'Storage' not in f.name:
                yield f,[store.experiments/'Legacy'/label/f.name]

def previous(project):
    archive=project/'RoleDatasets'
    v=archive/'MaritimeV13'
    index=load(archive/'manifest.json')
    known={archive/key:h for key,h in index['files'].items()}
    for path,base in [(v/'SHA256SUMS',v),(v/'Quality/sources.sha256',project.parent/'CollectedData')]:
        if path.name=='sources.sha256':require(digest(path)==load(v/'manifest.json')['source_snapshot'],'v1.3 raw inventory')
        for line in path.read_text(encoding='utf-8-sig').splitlines():
            h,k=line.split('  ',1);f=base/k
            require(f not in known or known[f]==h,k)
            known[f]=h
    return known

def parallel(fn,rows,workers=5):
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers)as pool:
        it=iter(rows)
        while block:=list(islice(it,512)):
            yield from pool.map(fn,block)

def scan(project,store,reports,output):
    require(not os.path.lexists(store.root),'destination must be absent')
    output=output.resolve()
    require(not output.is_relative_to(project.parent) and not output.is_relative_to(store.root),'separate audit location')
    output.mkdir(parents=True,exist_ok=False)
    old=previous(project)
    known_count=len(old)
    source_count=0;source_bytes=0;areas=Counter();sizes=Counter();seen=set()
    missions=set()
    def hashrow(item):
        f,targets=item
        stat=f.stat()
        h=digest(f)
        require(f.stat().st_size==stat.st_size and f.stat().st_mtime_ns==stat.st_mtime_ns,'changed '+str(f))
        return f,targets,h,stat.st_size
    with (output/'plan.jsonl').open('x',encoding='utf-8',newline='\n')as plan:
        for f,targets,h,n in parallel(hashrow,names(project,store,reports)):
            require(old.pop(f,h)==h,'historic digest mismatch '+str(f))
            dst=[]
            if f.name=='mission_report.json' and f.parent.name.startswith('Mission_'):missions.add(f.parent.name)
            for target in targets:
                path=target.relative_to(store.root)
                require('..' not in path.parts and str(path).casefold() not in seen,'collision '+str(path))
                seen.add(str(path).casefold());areas[path.parts[0]]+=1;sizes[path.parts[0]]+=n;dst.append(path.as_posix())
            source_count+=1;source_bytes+=n
            plan.write(json.dumps([str(f),n,h,dst],ensure_ascii=False,separators=(',',':'))+'\n')
            if source_count%20000==0:print('SHA-256',source_count,flush=True)
    require(not old,'missing: '+str(list(old)[:2]))
    free=shutil.disk_usage(store.root.parent).free
    required=sum(sizes.values())+len(seen)*8192
    require(free>required,'insufficient space')
    summary=dict(source_files=source_count,source_bytes=source_bytes,prior_hashes=known_count,missions=len(missions),
                 destination_files=len(seen),areas=areas,bytes_by_area=sizes,free_before=free,estimated=required,
                 plan_sha256=digest(output/'plan.jsonl'),config_sha256=digest(store.file),destination=str(store.root),
                 project=str(project),reports=str(reports)if reports else None)
    write(output/'preflight.json',summary)
    print(json.dumps(summary,ensure_ascii=False),flush=True)

def execute(store,output,copy):
    info=load(output/'preflight.json')
    require(digest(output/'plan.jsonl')==info['plan_sha256'] and digest(store.file)==info['config_sha256'] and
            info['destination']==str(store.root),'plan changed')
    if copy:
        require(not os.path.lexists(store.root) and shutil.disk_usage(store.root.parent).free>info['estimated'],'destination or capacity changed')
        store.root.mkdir(exist_ok=False)
        for key in AREAS:getattr(store,key).mkdir(parents=True,exist_ok=False)
    project=Path(info['project']);reports=Path(info['reports']) if info['reports'] else None
    def records():
        with (output/'plan.jsonl').open(encoding='utf-8')as fs:
            for (src,targets),line in zip(names(project,store,reports),fs,strict=True):
                name,size,h,dest=json.loads(line)
                require(name==str(src) and dest==[v.relative_to(store.root).as_posix()for v in targets] and src.stat().st_size==size,'source list changed '+name)
                yield src,size,h,targets
    def process(row):
        src,n,h,targets=row
        if not copy:require(digest(src)==h,'source changed '+str(src))
        for p in targets:
            if copy:
                p.parent.mkdir(exist_ok=True,parents=True)
                with src.open('rb')as a,p.open('xb')as b:shutil.copyfileobj(a,b,1024*1024)
            require(p.stat().st_size==n and digest(p)==h,'destination mismatch '+str(p))
        return targets,h
    count=0;start=time.monotonic()
    log=output/('copied.sha256'if copy else 'verified.sha256')
    with log.open('x',encoding='utf-8',newline='\n')as stream:
        for targets,h in parallel(process,records(),6):
            for f in targets:
                stream.write(h+'  '+f.relative_to(store.root).as_posix()+'\n')
                count+=1
                if count%20000==0:print(log.name,count,flush=True)
    require(count==info['destination_files'],'not complete')
    if not copy:require(digest(output/'copied.sha256')==digest(log),'mismatched inventories')
    result=dict(files=count,sha256=digest(log),seconds=round(time.monotonic()-start,3),free_after=shutil.disk_usage(store.root).free)
    write(output/('copy.json' if copy else 'verification.json'),result);print(result)
if __name__=='__main__':
    cli=argparse.ArgumentParser()
    cli.add_argument('mode',choices=('scan','copy','verify'));cli.add_argument('audit',type=Path)
    cli.add_argument('--project',type=Path,default=PROJECT);cli.add_argument('--reports',type=Path)
    cli.add_argument('--config',type=Path)
    opts=cli.parse_args();store=Storage(opts.config)
    if opts.mode=='scan':scan(opts.project.resolve(),store,opts.reports.resolve() if opts.reports else None,opts.audit)
    else:execute(store,opts.audit,opts.mode=='copy')

