"""Local regression checks. Test submissions live only in a temporary directory."""
from common import *
from events import single,intersection
from selection import changes,select
from frames import state,deg,raw_time,tools_at
from manual import validate
import unittest, tempfile, argparse, sys, jsonschema

class Checks(unittest.TestCase):
    def test_frozen_and_protected(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);raw=root/'raw';raw.mkdir()
            for p in (raw,raw/'nested',root):
                with self.assertRaises(ValueError):protect(raw,p)
            output=root/'derived';protect(raw,output)
            with self.assertRaises(ValueError):protect(raw,output)
            path=output/'note';save(path,[1])
            with self.assertRaises(FileExistsError):save(path,[2])
            self.assertEqual(read(path),[1])
            with self.assertRaises(ValueError):within(output,'../raw')
    def test_angle_and_geometry(self):
        self.assertEqual(deg(359,1),2)
        a={'bbox_xyxy':[1,1,5,5],'visible_pixels':12,'heading_deg':1,'aspect_deg':30}
        b=dict(a,bbox_xyxy=[4,5,8,9],visible_pixels=6,heading_deg=359,aspect_deg=355)
        self.assertEqual(changes(a,b,read(HOME/'rules.json')),(5,2,2,35))
    def test_crossing(self):
        self.assertEqual(intersection((0,0),(2,0),(1,-1),(1,1)),(.5,.5))
        for pair in [((0,2),(1,2)),((4,0),(4,1)),((.5,0),(.5,0))]:
            self.assertIsNone(intersection((0,0),(2,0),*pair))
    def test_visibility(self):
        for projected,n,expected in [(0,0,'no_projection'),(15,0,'full'),(15,12,'partial'),(15,15,'visible')]:
            self.assertEqual(state(dict(projected_pixels=projected,visible_pixels=n,target_visible=n>0)),expected)
    def test_occ_return(self):
        frames=[]
        for i,s in enumerate(['visible','no_projection','visible','full','full','partial']):
            frames.append(dict(timestamp_utc=str(i),simulation_tick=i*10,frame_id=i+1,usv_id='USV_03',mission_id='m',
                               scenario_id='S09',group='survey',role_id=BOATS['USV_03'],image_ref=str(i),
                               labels={'a':dict(instance_id='x',state=s,target_visible=s in ('visible','partial'))},
                               event_ids=[],tags={},reasons={}))
        ev=[];single(frames,['a'],ev)
        self.assertEqual([e['event_type']for e in ev],['first_visible','return_after_no_projection','return_after_occlusion','full_occlusion'])
        self.assertEqual([e.get('missing_frames') for e in ev[1:3]],[1,2])
        self.assertEqual((ev[-1]['start_frame_id'],ev[-1]['end_frame_id']),(4,5))
        self.assertNotIn('K09',frames[2]['tags'])
        self.assertTrue({'K09','K15'}<=set(frames[5]['tags']))
        self.assertEqual(frames[3]['event_ids'],frames[4]['event_ids'])
    def test_temporal_sampling(self):
        import numpy as np
        seq=[dict(frame_id=i+1,simulation_tick=10*i,role_id=BOATS['USV_03'],attribute={},calibration={},
                  thumb=np.zeros(3,dtype='int16'),adjacent_mad=0,reasons={},visible=[],event_ids=[],tags={}) for i in range(20)]
        seq[3]['reasons']={'occlusion_start':{'a'}}
        select(seq,read(HOME/'rules.json'))
        self.assertEqual([f['frame_id'] for f in seq if f['keyframe']],[1,4,16,20])
        self.assertEqual(len(seq),20)
    def test_clock(self):
        ts,_,_=tools_at(TOOLS)
        r={'epochUtc':'2026-12-15T00:00:00.0000000Z'}
        self.assertTrue(raw_time(ts,r,'2026-12-15T00:00:00.0200000Z',1))
        self.assertFalse(raw_time(ts,r,'2026-12-15T00:00:00.0200000Z',2))
    def test_policy(self):
        _,field,check_inputs=tools_at(TOOLS)
        t='2026-12-15T00:00:00.0000000Z'
        item=field('rgb','USV_01',t,t,dict(role=BOATS['USV_01'],frame_id=1,path='root/m/USV_01/RGB/frame_000001.png'))
        check_local=lambda r:check_inputs([r],'USV_01',t,mission='m',legacy=True)
        check_local(item)
        for k in ['bbox','target_id','class_id','future_position','ground_truth']:
            with self.subTest(k=k),self.assertRaises(ValueError):check_local(dict(item,value=dict(item['value'],**{k:1})))
        for r in [dict(item,arrival_timestamp=t[:-2]+'1Z'),dict(item,source_usv='USV_03'),
                  dict(item,value=dict(item['value'],path='root/m/Overview/RGB/frame_000001.png'))]:
            with self.assertRaises(ValueError):check_local(r)
    def test_review_is_separate(self):
        task=dict(task_id='test',frame_uid='uid',target_ids=['a'],event_ids=['x'])
        obj=dict(target_id='a',vessel_class='unknown',fine_class='unknown',attributes='unknown',
                 visibility='unknown',occlusion_degree='unknown',truncation='unknown',behavior='unknown')
        response=dict(task_id='test',frame_uid='uid',reviewed_utc='2026-12-15T00:00:00Z',source='human',status='uncertain',
                      reviewer='unit-test',image_clarity='unknown',environment_class='unknown',lighting='unknown',
                      weather='unknown',scene_risk='unknown',note='',targets=[obj])
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            p=root/'ManualReview/tasks.jsonl'
            with create(p) as f:f.write(pack(task)+'\n')
            before=sha(p)
            def submit(*docs):
                s=root/'test.jsonl'
                s.write_text(''.join(pack(r)+'\n' for r in docs),encoding='utf-8')
                return validate(root,s)
            self.assertEqual(submit(response)['resolved'],0)
            self.assertEqual(submit(dict(response,status='corrected'))['resolved'],1)
            for r in [dict(response,source='offline_geometry'),dict(response,reviewer=' '),dict(response,status='pending'),
                      dict(response,frame_uid='other'),dict(response,targets=[dict(obj,target_id='b')]),dict(response,targets=[])]:
                with self.assertRaises((jsonschema.ValidationError,ValueError)):submit(r)
            with self.assertRaises(ValueError):submit(response,response)
            self.assertEqual(sha(p),before)

if __name__=='__main__':
    cli=argparse.ArgumentParser();cli.add_argument('--tools',type=Path,default=HOME.parent)
    TOOLS=cli.parse_args().tools
    unittest.main(argv=[sys.argv[0]],verbosity=2)

