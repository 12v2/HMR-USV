"""Validate non-leakage, content fingerprints, portable references and fixed-seed replay."""
import json,shutil,sys,tempfile
from pathlib import Path
from stage2_index import publish,model_inputs
from stage2_qa import validate,read,rows
from stage2_report import derive
from research_data import ROLES
from hmr_storage import paths

def run(raw,dst):
    overlap=[m for m in sorted(raw.glob('Mission_*')) if ((read(m/'mission_config.json')['search'].get('trial') or {}).get('condition')=='overlap_observation')]
    for m in overlap:
        validate(m,True)
    published=publish(raw,dst,ROLES)
    assert len({read(m/'search_layout.json')['seed'] for m in overlap})>1
    assert len({published[m.name]['split'] for m in overlap})==1
    same=[m for m in overlap if read(m/'search_layout.json')['seed']==812]
    assert len(same)>=2 and read(same[0]/'search_layout.json')==read(same[-1]/'search_layout.json')
    observations=[rows(m/'GroundTruth/visibility.csv') for m in same]
    assert [[(r['target_id'],r['simulation_tick'],r['camera_id'],r['target_visible']) for r in records] for records in observations].count([(r['target_id'],r['simulation_tick'],r['camera_id'],r['target_visible']) for r in observations[0]])==len(observations)
    supervised=[json.loads(l) for l in (dst/'Dataset-R/index.jsonl').read_text().splitlines()]
    sample=next(s for s in supervised if s['peer_messages'] and (dst/s['peer_messages']).stat().st_size)
    local=model_inputs(sample,dst,True,True)
    assert not {'evaluation','target_id','trajectory','future'} & set(local)
    assert all(r['timestamp_utc']<=sample['timestamp_utc'] for r in local['history']+local['inbox'])
    assert all(r['direction']=='receive' and r['recipient']==sample['usv_id'] for r in local['inbox'])
    with tempfile.TemporaryDirectory() as temp:
        newroot=Path(temp)/dst.name;newroot.mkdir()
        for link in [sample['path'],*sample['evaluation'].values()]:
            source=dst/link;target=newroot/link;target.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(source,target);assert target.read_bytes()==source.read_bytes()
        # Corrupt an isolated copy of an approved mission. The index must reject it.
        archive=Path(temp)/'tampered';bad=archive/overlap[-1].name
        shutil.copytree(overlap[-1],bad)
        with (bad/'research.json').open('a') as f:f.write(' ')
        try:publish(archive,Path(temp)/'published',ROLES)
        except ValueError as e:assert 'changed' in str(e)
        else:raise AssertionError('Tampered mission admitted')
    print('PASS fixed-seed layout and visibility replay, shared-instance split across seeds, causally filtered inputs, portable references, hash rejection')
if __name__=='__main__':run(paths().resolve(sys.argv[1],'raw'),paths().resolve(sys.argv[2],'roles',True))
