"""Only synthetic mission data; no access to the operator's releases."""
import json,copy,re
import pytest
from test_role14_step1 import _create_storage_config,_create_synthetic_mission
from role14_language import *
from role14_review import Review,create_app,FIELDS,REG,OUT
from role14_build import build
from role14_events import intervals,audit,classify
from role14_verify import verify
from jsonschema import ValidationError

def test_mission(tmp_path,monkeypatch):
    monkeypatch.setenv('HMR_USV_STORAGE',str(_create_storage_config(tmp_path)))
    mid='Mission_20000101T080000000Z_'+'a'*32
    p=_create_synthetic_mission(tmp_path/'store/02_Raw_Data',scenario='S02',mission_id=mid)
    db=tmp_path/'store/05_Annotations/Role14/reviews.sqlite'
    app=create_app([p],db=db)
    c=app.test_client();base='http://127.0.0.1'
    page=c.get('/',base_url=base)
    assert page.status_code==200
    token=re.search("'X-Review':'([^']+)'",page.text)[1]
    assert c.get('/media/asset/0',base_url=base).mimetype=='image/png'
    assert c.get('/media/image/0?mask=1&box=1',base_url=base).mimetype=='image/png'
    x=c.get('/list/asset',base_url=base).json['rows'][0]['meta']
    vote=dict({k:x[k] for k in FIELDS},reviewed_by='fixture',semantic_review_status='approved',
        eligible_for_training=True,eligible_for_evaluation=False,semantic_conflict=False,visible_attributes=['hull_color'],review_notes='')
    vote['hull_color']='fixture'
    def post(undo=False):
        return c.post('/edit/asset/0',base_url=base,headers={'X-Review':token},json=dict(undo=undo,data=vote))
    assert post().status_code==200
    rev=Review();key=rev.asset_key(x)
    assert rev.consensus(key)[0]['hull_color']=='fixture'
    assert post(True).status_code==200 and not Review().consensus(key)[0]
    assert post().status_code==200
    im=dict(mission_id=mid,usv_id='USV_02',frame_id=1,target_id='DYN_01',simulator_type=x['asset_id'],
        asset=x['mesh_id'],mesh_hash=x['mesh_hash'],bbox_xyxy=[0,0,40,30],visible_pixels=800,occlusion_ratio=0,truncated=False)
    rev=Review();assert not rev.observe(im)['approved_attributes']
    rev.change('image/'+rev.observe(im)['review_key'],dict(reviewed_by='image',semantic_review_status='approved',
        annotation_correct='yes',exception='',recognizability='clearly_recognizable',observed_class=x['semantic_class'],
        visible_attributes=['hull_color'],review_notes=''))
    assert rev.observe(im)['approved_attributes']=={'hull_color':'fixture'}
    assert not rev.observe(dict(im,mesh_hash='changed'))['approved_attributes']
    assert not rev.observe(im,split='test')['approved_attributes'] and rev.kappa('image','other') is None
    assert rev.observe(dict(im,frame_id=2,visible_pixels=3))['expected_response']=='abstain'
    assert rev.observe(dict(im,visible_pixels=0,projected_pixels=5))['expected_response']=='occluded'
    root=tmp_path/'store/04_Role_Datasets/Role14/Pilot'
    build([p],root,read(ROOT/'Configs/role_build.json'))
    assert 'oracle_gate' in verify(root)['negative_rejected']
    data=export(root,tmp_path/'out',preview=True)
    counts={k:v['sample_count'] for k,v in data['datasets'].items()}
    print('synthetic only',counts)
    assert all(counts.values())
    for path in (tmp_path/'out').glob('Dataset_*/*.jsonl'):
        for line in path.read_text(encoding='utf8').splitlines():
            sample=json.loads(line)
            assert sample['task_type'] not in ('vessel_subcategory','attribute_recognition','structure_recognition','hull_color_recognition')
    assert len(contracts)==38 and len(templates)==190
    assert not set(t['template_family_id'] for t in templates if t['template_split']=='heldout') & set(t['template_family_id'] for t in templates if t['template_split']=='standard')
    rel=Release(root)
    row,a=next((row,a) for row,a in rel.checked('S','train',True) if row['task_type']=='region_assessment')
    sample,b=list(derive(row,a,variants=2))[:2]
    assert sample['instruction']!=b['instruction'] and sample['supervision']==b['supervision']
    assert 'supervision' not in inference(sample,row,a)
    with pytest.raises(ValueError):list(derive(row,a,heldout=True))
    with pytest.raises(ValueError):inference(dict(sample,instruction=dict(sample['instruction'],text='answer')),row,a)
    with pytest.raises(ValidationError):contracts[sample['task_type']].validate({})
    tamper=copy.deepcopy(row);tamper['input']['images'][0]['available_time']+=1
    with pytest.raises(ValueError):list(derive(tamper,a))
    assert intervals([(10,20),(15,23),(28,50)],30)==15
    assert classify({'protocol_id':'sensor_based'},True)=='sensor_based_with_safety_shield'
    folder=p/'ShieldInterceptions';folder.mkdir(exist_ok=True)
    (folder/'records.jsonl').write_text(encode(dict(simulation_tick=20,usv_id='USV_01',data=dict(kind='Static'))))
    q=audit(p)
    assert q['oracle_intervention_count']==1 and q['oracle_intervention_ratio'] is None
    with pytest.raises(ValueError):Release(root).archive(mid)

def test_profiles_and_catalog():
    profiles=read(ROOT/'Configs/MaritimeV12/mission_duration_profiles.json')['profiles']
    assert len(profiles)==7 and all(x['minimum_duration_s']<=x['maximum_duration_s']<=1800 for x in profiles)
    assert next(x for x in profiles if x['name']=='Recognition')['maximum_duration_s']>32
    from role14_inventory import audit as inspect_assets
    rows=read(REG)
    assert all(a['semantic_review_status']=='unreviewed' for a in rows)
    assert any('shared_geometry' in x['flags'] for x in inspect_assets(rows))
    from role14_inventory import preview_bytes, preview_bundle
    from PIL import Image
    import io
    images = preview_bundle()
    for row in read(OUT/'asset_inventory.json').values():
        with Image.open(io.BytesIO(preview_bytes(row['preview'],images))) as im:
            assert im.format == 'PNG'
            im.load()
