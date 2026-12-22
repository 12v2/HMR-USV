"""Run with -B. Optional E3A_AUDIT points at a completed output directory. Never runs Unity."""
import os
import unittest
from collections import Counter
from pathlib import Path
from role14_access import read,lines
from role14_e3a import digest
from role14_e3a_events import grade,intervals,multiview


class Rules(unittest.TestCase):
    def test_edges(self):
        x=dict(target_visible=True,bbox_xyxy=[0,0,4,125],visible_pixels=500,
               object_occlusion_ratio=.2,truncated=False,state='partial')
        self.assertEqual(grade(x)[0],'A')
        for delta,y in ((dict(truncated=True),'B'),(dict(visible_pixels=499),'B'),
                        (dict(object_occlusion_ratio=.20001),'B'),(dict(visible_pixels=31),'C'),
                        (dict(bbox_xyxy=[0,0,3,125]),'C'),(dict(object_occlusion_ratio=.81),'C'),
                        (dict(target_visible=False,state='full',bbox_xyxy=None),'N')):
            self.assertEqual(grade(dict(x,**delta))[0],y)

    @staticmethod
    def frames(u,states):
        return [dict(frame_uid=u+str(i),usv_id=u,mission_id='test',timestamp_utc=str(i),
                 role_id='test',simulation_tick=i*10,frame_id=i+1,
                 labels={'t':dict(state=s,instance_id='id',flags=[],target_visible=s=='visible',visible_pixels=100 if s=='visible' else 0)},
                 visible_ids=['t'] if s=='visible' else [],qualified_ids=[]) for i,s in enumerate(states)]

    def test_bounded(self):
        seq=self.frames('u',['no_projection','visible','full','visible','full','no_projection','visible','no_projection'])
        runs,missing=intervals({'u':seq},50)
        self.assertEqual([r['span_s'] for r in runs],[0,0,0])
        self.assertEqual([g['kind'] for g in missing],['initial_absence','reappearance','reappearance','open_at_end'])
        self.assertEqual([g['cause'] for g in missing[1:3]],['full_occlusion','mixed_or_unresolved'])

    def test_synchronous_only(self):
        seq={u:self.frames(u,['visible']) for u in 'abc'}
        seq['b'][0]['simulation_tick']=1
        self.assertEqual(multiview(seq)[0]['visible_usvs'],['a','c'])
        seq['c'][0]['simulation_tick']=2
        self.assertEqual(multiview(seq),[])

    @unittest.skipUnless(os.getenv('E3A_AUDIT'),'no report selected')
    def test_artifacts(self):
        root=Path(os.environ['E3A_AUDIT'])
        report=read(root/'audit.json')
        for line in (root/'SHA256SUMS').read_text(encoding='utf8').splitlines():
            value,path=line.split('  ',1)
            self.assertEqual(value,digest(root/path))
        links={(x['mission_id'],x['usv_id'],x['frame_id']):x for x in lines(root/'frame_links.jsonl')}
        self.assertEqual(len(links),sum(s['rgb'] for s in report['runs'].values()))
        for code,run in report['runs'].items():
            p=root/code
            fs={(x['usv_id'],x['frame_id']):x for x in lines(p/'frames.jsonl')}
            self.assertEqual(len(fs),run['rgb'])
            self.assertEqual(sum(len(x['visible_ids']) for x in fs.values()),run['stats']['visible'])
            self.assertEqual(sum(len(x['qualified_ids']) for x in fs.values()),run['stats']['grades'].get('A',0))
            for (u,i),f in fs.items():
                self.assertFalse(f['allowed_for_inference'])
                self.assertEqual(links[run['mission_id'],u,i]['e3a_frame_uid'],f['frame_uid'])
                self.assertTrue((root/report['relative_raw']/run['raw_ref']/f['image_ref']).is_file())
            for g in lines(p/'multiview.jsonl'):
                self.assertTrue(all(fs[u,i]['simulation_tick']==g['simulation_tick'] for u,i in g['frame_ids'].items()))
            for c in lines(p/'chains.jsonl'):
                if c['classification']=='moving_contact_type_unknown':
                    self.assertFalse(c['classification_confirmed'])
                for a in c['stages']:
                    f=fs[a['usv_id'],a['frame_id']]
                    self.assertEqual(a['rgb_tick'],f['simulation_tick'])
                    self.assertLessEqual(a['rgb_tick'],a['tick'])
                    if a['target_id']:
                        self.assertEqual(a['visible'],a['target_id'] in f['visible_ids'])
        for row in lines(root/'review_queue.jsonl'):
            self.assertFalse(row['human_verified'])
            self.assertEqual(row['image_ref'],links[row['mission_id'],row['usv_id'],row['frame_id']]['image_ref'])

if __name__=='__main__':unittest.main()
