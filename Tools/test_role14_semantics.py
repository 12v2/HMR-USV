"""Focused D1/D2 checks. No Unity, network or archive writes."""
import unittest
from role14_keyframes import events, RULES
from role14_semantics import geometry, Taxonomy


def measure(w, v, cut=False):
    return geometry(dict(projected_pixels=2000, visible_pixels=v, target_visible=bool(v),
                         truncated=cut,bbox_xyxy=[0,0,50,40] if v else []),
                    dict(method='target_water_scene', water_reference_pixels=w, disagreement_pixels=0,
                         edge_test='confirmed_outside' if cut else 'no_edge',water_loss_fraction=(2000-w)/2000,
                         additional_occlusion=(w-v)/w if w else -1), RULES,.2)


def returns(states, legacy=False):
    seq=[]
    for i,status in enumerate(['visible',*states,'visible']):
        l=dict(state=status,instance_id='a',target_visible=status=='visible')
        if not legacy:l['annotation_confidence']={}
        seq.append(dict(mission_id='m',scenario_id='s',usv_id='u',role_id='r',timestamp_utc=str(i),group='Role14',
                        frame_id=i,simulation_tick=i,image_ref=str(i),tags={},reasons={},labels={'x':l},event_ids=[]))
    ev=[]
    events.single(seq,['x'],ev)
    return 'K09' in seq[-1]['tags'],[e['event_type'] for e in ev if e['event_type'].startswith('return_after')][0]


class Semantics(unittest.TestCase):
    def test_water(self):
        r=measure(1200,1200)
        self.assertEqual((r['water_occlusion_ratio'],r['object_occlusion_ratio'],r['clear']),(.4,0,True))
        self.assertEqual(measure(0,0)['state'],'water_only')

    def test_scene_loss(self):
        self.assertEqual(measure(1000,800)['state'],'partial')
        self.assertFalse(measure(1000,800)['clear'])
        self.assertEqual(measure(1000,0)['state'],'full')
        self.assertRaises(ValueError,measure,800,801)

    def test_unavailable(self):
        a=geometry(dict(projected_pixels=10, visible_pixels=0,target_visible=False,truncated=False,bbox_xyxy=[]),None,RULES,.2)
        self.assertIsNone(a['object_occlusion_ratio'])
        self.assertEqual(a['state'],'unresolved')
        self.assertFalse(measure(1300,1300,True)['clear'])
        self.assertIsNone(measure(1300,1300,True)['truncation_ratio'])

    def test_gaps(self):
        self.assertEqual(returns(['full','full']),(True,'return_after_occlusion'))
        self.assertEqual(returns(['no_projection']),(False,'return_after_no_projection'))
        for gap in [['full','no_projection'],['water_only'],['unresolved','full']]:
            self.assertEqual(returns(gap),(False,'return_after_mixed_or_unresolved_gap'))
        self.assertTrue(returns(['full','no_projection'],True)[0])

    def test_asset_vs_class(self):
        catalog=Taxonomy()
        label=dict(simulator_type='BulkCargo',visual_class='cargo_hold_proxy',asset='library/ship-cargo-b')
        self.assertEqual(catalog.semantic(label)['class_id'],'cargo_ship')
        self.assertIsNone(catalog.semantic(label)['human_class'])
        label['asset']='different'
        self.assertEqual(catalog.semantic(label)['class_id'],'unknown')


if __name__=='__main__':
    unittest.main()
