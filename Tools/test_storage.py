"""Read-only archive tests plus isolated path, annotation and output tests."""
import copy, json, os, sys, tempfile, unittest, hashlib
from pathlib import Path
from unittest.mock import patch
from hmr_storage import paths,Storage,PROJECT,AREAS
from storage_layout import initialize
from research_data import role_records,temporal_frames,image_path
sys.path.insert(0,str(PROJECT/'Tools/MaritimeV13'))
from manual import export_ui, archive
from common import records

class StorageTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base=Path(tmp.name)
        self.file=self.base/'config.json'
        self.cfg=paths().cfg.copy()
        self.cfg['root']=str(self.base/'更换位置 with spaces')
        self.put()
        change=patch.dict(os.environ,{'HMR_USV_STORAGE':str(self.file)})
        change.start();self.addCleanup(change.stop)
    def put(self):
        self.file.write_text(json.dumps(self.cfg),encoding='utf-8')
    def test_new_root_no_fallback(self):
        s=paths();initialize(s)
        for a in AREAS:self.assertTrue(s.resolve('@'+a).is_relative_to(s.root))
        self.assertEqual(s.resolve('@raw/MaritimeV1/S01'),s.raw/'MaritimeV1/S01')
        self.assertTrue((s.models/'Checkpoints').is_dir())
        self.cfg['root']=str(self.base/'next');self.put()
        self.assertEqual(paths().raw.parent,self.base/'next')
        self.assertFalse(paths().raw.exists())
        self.file.unlink()
        with self.assertRaises(FileNotFoundError):paths()
    def test_invalid_config(self):
        for key,val in [('root','relative'),('datasets','../bad'),('roles',self.cfg['raw']),('models','con'),('raw','/bad')]:
            old=self.cfg[key];self.cfg[key]=val;self.put()
            with self.assertRaises(ValueError):paths()
            self.cfg[key]=old
    def test_wrong_area_and_frozen(self):
        s=paths()
        for area,value in [('raw','@models'),('raw','@raw/../other'),('raw','@raw//abs'),('raw',self.base/'wrong'),
                            ('annotations','@annotations/x:other'),('roles','@roles/Phase2/a'),('datasets','@datasets/V1.2/overwrite')]:
            with self.assertRaises(ValueError):s.resolve(value,area,True)
        self.assertEqual(s.resolve('@experiments/Batch/4','experiments',True),s.experiments/'Batch/4')
        self.assertEqual(s.dataset('V1.4'),s.datasets/'V1.4')
        self.assertEqual(s.role('target_tracking','V1.4').parent,s.roles/'V1.4')
    def test_profiles(self):
        count=0
        for file in (PROJECT/'Configs').glob('*.json'):
            text=file.read_text(encoding='utf-8-sig')
            if '"collectionRoot"'not in text:continue
            doc=json.loads(text)
            for row in doc if isinstance(doc,list) else [doc]:
                opts=row.get('mission',row)
                if 'collectionRoot'in opts:
                    self.assertTrue(paths().resolve(opts['collectionRoot'],'raw',True).is_relative_to(paths().raw))
                    count+=1
                if row.get('derivedRoot'):paths().resolve(row['derivedRoot'],'roles',True)
        self.assertGreaterEqual(count,7)
    def test_sidecars(self):
        s=paths();initialize(s)
        fake=s.raw/'Mission_test';fake.mkdir()
        old=fake/'quality_review.json';old.write_text('old')
        self.assertEqual(s.qa_read(fake,old.name),old)
        folder=s.qa_folder(fake);folder.mkdir()
        (folder/old.name).write_text('new')
        self.assertEqual(s.qa_read(fake,old.name).read_text(),'new')
        self.assertEqual(old.read_text(),'old')
    def test_review_isolated(self):
        s=paths();initialize(s)
        ds=s.dataset('V1.3')
        task=ds/'ManualReview/tasks.jsonl'
        task.parent.mkdir(parents=True)
        task.write_text(json.dumps(dict(task_id='a',frame_uid='f',target_ids=[],event_ids=[]))+'\n')
        data=json.dumps(dict(task_id='a',frame_uid='f',reviewed_utc='2026-12-15T00:00:00Z',source='human',status='uncertain',
              reviewer='test-only',image_clarity='unknown',environment_class='unknown',lighting='unknown',
              weather='unknown',scene_risk='unknown',note='',targets=[])).encode()+b'\n'
        result=archive(s,ds,data)
        self.assertTrue(Path(result['archived']).is_relative_to(s.annotations))
        self.assertEqual(archive(s,ds,data),result)
        with self.assertRaises(ValueError):archive(s,ds,data+data)
        self.assertEqual(len(list((s.review/'Submissions').iterdir())),1)
        self.assertFalse(any(s.raw.iterdir()))

class ExistingArchives(unittest.TestCase):
    def test_archives_and_roles(self):
        s=paths()
        for v in ['V1','V1.2','V1.3']:
            self.assertTrue(s.dataset(v).is_dir())
            for role in s.role_folders:
                first=next(role_records(role,version=v,include_supervision=True))
                if v=='V1' and role=='target_tracking':first=first['frames'][0]
                self.assertTrue(image_path(first).is_relative_to(s.raw))
                if v=='V1.3':
                    clean=next(role_records(role))
                    self.assertFalse({'supervision','labels','target_id','event_ids'}&clean.keys())
                    self.assertEqual(image_path(first),image_path(clean))
    def test_sequence(self):
        obj=next(role_records('target_tracking',include_supervision=True,sequences=True))
        frames=list(temporal_frames(obj))
        self.assertEqual(len(frames),obj['frame_count'])
        self.assertTrue(all(int(x['frame_id'])==i+1 for i,x in enumerate(frames)))
    def test_legacy_images(self):
        s=paths()
        for folder in (s.roles/'Validation').glob('*/*RoleDatasets'):
            for file in folder.glob('Dataset-*/index.jsonl'):
                for r in records(file):self.assertTrue(image_path(r,folder).is_relative_to(s.raw))
    def test_legacy_raw_refs(self):
        s=paths()
        for ver,sub in [('V1','MaritimeReview'),('V1.2','MaritimeV12Reviews')]:
            for f in (s.dataset(ver)/sub).glob('Mission_*/quality.json'):
                ref=json.loads(f.read_text(encoding='utf-8-sig'))['raw_ref']
                p=(f.parent/ref).resolve(strict=True)
                self.assertTrue(p.is_relative_to(s.raw) and p.name==f.parent.name)
        ds=s.dataset('V1.3')
        self.assertEqual((ds/json.loads((ds/'manifest.json').read_text())['raw_root']).resolve(strict=True),s.raw)

if __name__=='__main__':unittest.main(verbosity=2)

