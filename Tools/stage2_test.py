"""Regression suite over independent Unity runs. Usage: python Tools/stage2_test.py <raw> <derived>."""
from collections import defaultdict
import json,sys,os,tempfile,shutil
from pathlib import Path
from stage2_qa import read,rows,validate,check
from stage2_index import publish
from research_data import ROLES,load
from stage2_report import derive
import numpy as np
from hmr_storage import paths

def test(raw,dst):
    selected={}
    for m in sorted(raw.glob('Mission_*')):
        if not (m/'mission_report.json').exists():continue
        c=read(m/'mission_config.json')
        trial=c['search'].get('trial') or {}
        selected[(trial.get('condition','static'),trial.get('roleGroup','A'))]=m
    def mission(name,g='A'):return selected[name,g]
    # True scene movement and modes are validated from the archived poses.
    m=mission('motion_test')
    tr=defaultdict(list)
    for r in rows(m/'TargetTrajectories/poses.csv'):tr[r['target_id']].append(r)
    assert len(tr)==8
    for i,key in enumerate(sorted(tr)):
        a,b=tr[key][0],tr[key][-1]
        assert (a['x'],a['z'])!=(b['x'],b['z'])
        speed=lambda r:np.hypot(float(r['vx']),float(r['vz']))
        if i==2:assert a['heading_deg']!=b['heading_deg']
        if i==3:assert speed(b)>speed(a)
        if i==4:assert speed(b)<speed(a)
    stats={}
    for key,m in selected.items():
        stats[key]=validate(m,False)
        assert read(paths().qa_read(m,'quality_review.json'))['status']=='label_validated'
    gated=publish(raw,dst,ROLES)
    assert not any(m.name in gated for m in selected.values())
    for key,m in selected.items():
        if key[0]!='static':stats[key]=validate(m,True)
    assert stats['temporary_occlusion','A']['reappearances_after_occlusion']>0
    m=mission('overlap_observation')
    by_tick=defaultdict(set)
    for r in rows(m/'GroundTruth/visibility.csv'):
        if r['target_visible']=='1':by_tick[r['simulation_tick'],r['target_id']].add(r['observer_usv_id'])
    assert max(map(len,by_tick.values()))==3
    m=mission('handoff_experiment')
    events=rows(m/'GroundTruth/lifecycle.csv')
    reports=[e for e in events if e['event']=='reported' and e['observer_usv_id']=='USV_01']
    first=reports[0]
    last=next(e for e in events if e['event']=='reacquired' and e['observer_usv_id']=='USV_02' and e['identity_correct']=='1')
    assert any(e['event']=='lost' and first['timestamp_utc']<e['timestamp_utc']<last['timestamp_utc'] for e in events if e['observer_usv_id']=='USV_01')
    messages=[json.loads(line) for p in m.glob('USV_*/Communication/messages.jsonl') for line in p.read_text().splitlines()]
    assert messages and all('Target_' not in msg['payload'] for msg in messages)
    for mid in {msg['message_id'] for msg in messages}:
        assert sorted(msg['direction'] for msg in messages if msg['message_id']==mid)==['receive','send']
    configs=[read(mission('handoff_experiment',g)/'mission_config.json')['usvs'] for g in 'ABC']
    for i in range(3):
        assert len({c[i]['role'] for c in configs})==3 and all(c[i]['camera']==configs[0][i]['camera'] for c in configs)
    pub=publish(raw,dst,ROLES)
    assert len({pub[mission('handoff_experiment',g).name]['split'] for g in 'ABC'})==1
    for ds in ROLES:
        for line in (dst/ds/'index.jsonl').read_text().splitlines():
            r=json.loads(line);assert not os.path.isabs(r['path']) and (dst/r['path']).is_file()
            assert all((dst/p).is_file() for p in r['evaluation'].values())
        for split in ('train','validation','test','ood_test'):
            assert all('evaluation' not in x for x in load(dst,ds,split))
    print('PASS mask geometry, trajectory modes, real occultation/reappearance, three-way overlap, handoff lifecycle, peer delivery, role/camera controls, QA and release references')
    return selected
if __name__=='__main__':test(paths().resolve(sys.argv[1],'raw'),paths().resolve(sys.argv[2],'roles',True))
