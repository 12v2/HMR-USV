"""D5 standalone checks. All votes are local to a temporary directory."""
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from role14_d5 import Desk, clean, load


class ReviewTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.parts=load()
        cls.image=next(x for x in cls.parts[2].values() if x['kind']=='image')

    def test_revision_and_reviewer(self):
        with TemporaryDirectory() as tmp:
            desk=Desk((*self.parts[:4],Path(tmp)))
            gap=next(t for t in desk.tasks.values() if t['kind']=='gap')
            request=dict(user='test',digest=desk.cfg['digest'],key=gap['key'],revision=0,
                         decision=dict(status='ambiguous',judgment='uncertain',note='test only'))
            first=desk.request('save',request)
            with self.assertRaises(ValueError):
                desk.request('save',request)
            new=desk.request('save',dict(request,revision=first['revision']))
            self.assertGreater(new['revision'],first['revision'])
            self.assertEqual(desk.request('progress',dict(user='other')),{})
            self.assertEqual(desk.request('progress',request)[gap['key']],new)
            self.assertEqual(desk.request('export',request)['count'],1)

    def test_image_evidence(self):
        task=self.image
        fields=dict(status='ambiguous',judgment='uncertain',note='test only',
                    category='',occlusion='unknown',clarity='insufficient_evidence',
                    evidence='insufficient',attributes=[])
        self.assertEqual(clean(fields,task,self.parts[0],'test')['vote']['observed_class'],'')
        for patch in (dict(category='cargo_ship'),dict(attributes=['mast']),dict(occlusion='full'),
                      dict(judgment='not_a_judgment'),dict(note='')):
            with self.assertRaises(ValueError):
                clean(dict(fields,**patch),task,self.parts[0],'test')

    def test_no_blank_correction(self):
        task=next(t for t in self.parts[2].values() if t['kind']=='qa')
        with self.assertRaises(ValueError):
            clean(dict(status='needs_correction',note='test only',judgment='incorrect',
                       correction=''),task,self.parts[0],'test')


if __name__=='__main__':
    unittest.main()
