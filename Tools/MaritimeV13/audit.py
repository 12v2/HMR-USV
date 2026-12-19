"""Snapshot all V1/V1.2 files, including unregistered or stopped missions, without modifying sources."""
from common import *
import argparse,os
from concurrent.futures import ThreadPoolExecutor

def tree(folder):
    for root,dirs,files in os.walk(folder):
        dirs.sort()
        for name in sorted(files):yield Path(root)/name

def verify_raw(root,index):
    if not index.is_file():return {},[]
    expected={}
    for line in load(index).splitlines():
        digest,path=line.split('  ',1)
        check(len(digest)==64 and path not in expected,index)
        expected[path]=digest
    return expected,[]

def scan(folder,base,by_id):
    label=folder.name
    old=folder.parent.parent.name=='MaritimeV1'
    review=base/('MaritimeReview' if old else 'MaritimeV12Reviews')/label
    entry=by_id.get(label) if not old else None
    quality=review/'quality.json'
    index=review/'raw.sha256'
    expected,problems=verify_raw(folder,index)
    approved=False
    group='legacy' if old else 'unregistered'
    scenario=folder.parent.name
    if entry:
        group=entry['group']
        if (folder.relative_to(base).as_posix()!=entry['path'] or quality.relative_to(base).as_posix()!=entry['review']
            or entry['scenario_id']!=scenario or not quality.is_file() or sha(quality)!=entry['review_sha256']):
            problems.append('manifest_identity')
        else:
            q=read(quality)
            if not (q['integrity']=='passed' and q['mission_id']==label and q['scenario_id']==scenario
                    and q['counts']==entry['counts'] and q['events']==entry['events'] and expected
                    and sha(index)==q['raw_manifest_sha256'] and sha(review/'role_chains.jsonl')==q['role_chains_sha256']
                    and (quality.parent/q['raw_ref']).resolve()==folder.resolve()):
                problems.append('quality_digest_or_identity')
            approved=group in ('survey','endurance') and q['completed'] and not q['halts'] and not q['flags']
    report=folder/'mission_report.json'
    meta=read(report) if report.exists() else {}
    if meta.get('missionId')!=label:problems.append('missing_or_mismatched_report')
    if approved and meta.get('status')!='Completed': problems.append('unfinished')
    lines=[]
    rgb=Counter()
    size=0
    for p in tree(folder):
        rel=p.relative_to(folder).as_posix()
        h=sha(p)
        if index.is_file() and h!=expected.get(rel):problems.append(rel)
        size+=p.stat().st_size
        if p.suffix.lower()=='.png' and p.parent.name=='RGB':rgb[p.parent.parent.name]+=1
        lines.append(h+'  '+p.relative_to(base).as_posix()+'\n')
    if len(expected)!=len(lines) and index.is_file():problems.append('inventory_size')
    if entry and sum(rgb[k] for k in BOATS)!=entry['counts']['rgb']:problems.append('rgb_total')
    log=dict(mission_id=label,scenario_id=scenario,source=folder.relative_to(base).as_posix(),group=group,
             sha_basis='previous_inventory' if index.is_file() else 'first_snapshot',
             included=approved and not problems,problems=problems,status=meta.get('status','missing'),
             seconds=meta.get('elapsedSeconds'),bytes=size,files=len(lines),rgb=rgb,
             batch_id=entry['assignment'] if entry else None,halts=entry['halts'] if entry else {},
             onboard=sum(rgb[k] for k in BOATS),registered=bool(entry),error=meta.get('error',''))
    return log,lines

def audit(base,out,previous=None):
    base=base.resolve(strict=True)
    protect(base,out)
    index=base/'MaritimeV12Reviews/collection_manifest.json'
    doc=read(index)
    ref={a['mission_id']:a for a in doc['missions']}
    check(doc['mission_count']==len(ref)==len(doc['missions']),'duplicate ID in collection')
    folders=sorted(r for s in ['MaritimeV1','MaritimeV12'] for r in (base/s).glob('*/Mission_*') if r.is_dir())
    check(len(set(p.name for p in folders))==len(folders),'Mission ID collision')
    missing=set(ref)-set(r.name for r in folders if r.parent.parent.name=='MaritimeV12')
    entries=[]
    with create(out/'sources.sha256') as handle, ThreadPoolExecutor(max_workers=4) as pool:
        for item,lines in pool.map(lambda r:scan(r,base,ref),folders):
            handle.writelines(lines);entries.append(item)
            print(item['group'],item['scenario_id'],item['onboard'],len(item['problems']),flush=True)
        for name in ['MaritimeReview','MaritimeV12Reviews']:
            for f in tree(base/name):
                handle.write(sha(f)+'  '+f.relative_to(base).as_posix()+'\n')
    result=dict(index_sha256=sha(index),snapshot_sha256=sha(out/'sources.sha256'),missing=sorted(missing),missions=entries)
    save(out/'sources.json',result)
    if previous:
        check(sha(previous/'sources.sha256')==result['snapshot_sha256'] and read(previous/'sources.json')==result,'source changed during curation')
    for item in entries:
        if item['problems']: print('CHECK',item['mission_id'],item['problems'][:4])
    print('snapshot',result['snapshot_sha256'],'files',sum(i['files'] for i in entries),'included',sum(i['included'] for i in entries))
    check(not missing and not any(i['problems'] for i in entries if i['registered']),'V1.2 integrity check failed')

if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('source',type=arg('raw'));p.add_argument('output',type=arg('experiments',True));p.add_argument('--compare',type=arg('experiments'))
    a=p.parse_args();audit(a.source,a.output,a.compare)

