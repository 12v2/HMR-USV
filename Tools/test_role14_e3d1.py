"""Narrow decision-boundary checks. Fixtures never enter a mission or a dataset."""
import unittest
from role14_e3d1 import score, search, clock, arrived, classify_views


class TaskAudit(unittest.TestCase):
    def setUp(self):
        self.group=[dict(policy='track_hold', correlation_id='c',local_track_id='u-L1',
                         target_id='v',instance_id='i',binding='matched',evidence='A') for _ in range(6)]

    def test_only_designated_object_counts(self):
        self.assertEqual(score(self.group),'A')
        for value,expected in [('B','B'),('C','C'),('N','gap')]:
            self.group[2].update(evidence=value,scene_continuous_A_ids=['other'])
            self.assertEqual(score(self.group),expected)

    def test_identity_or_role_change(self):
        for key,value in [('local_track_id','u-L2'),('target_id','next'),('instance_id','j'),
                          ('correlation_id','second'),('binding','request_unavailable')]:
            with self.subTest(key=key):
                self.assertEqual(score([*self.group[:5],dict(self.group[5],**{key:value})]),'unresolved')
        self.group[1]['policy']='track_acquire'
        self.assertEqual(score(self.group),'not_hold')

    def test_empty_context_is_independent_of_image_metrics(self):
        self.assertEqual(search(dict(visible_ids=[],adjacent_exact=True)),'empty_context')
        self.assertEqual(search(dict(visible_ids=['x','y'],first_ids=['y'])),'first_visible')

    def test_exposure_precedes_sense(self):
        e=dict(rgb_tick=950,tick=990,measurement_tick=980)
        self.assertTrue(clock(e)['measurement_after_rgb'])
        self.assertFalse(clock(dict(e,tick=950,measurement_tick=950))['usable_at_linked_exposure'])
        with self.assertRaises(ValueError):
            clock(dict(e,measurement_tick=991))

    def test_no_backfilled_or_unauthorized_request(self):
        m=dict(recipient='u',correlation_id='c',creation_timestamp_ns=1,send_timestamp_ns=2,
               receive_timestamp_ns=3,available_timestamp_ns=4,expiry_timestamp_ns=6)
        self.assertTrue(arrived(m,'u','c',5))
        for boat,cid,now in [('u','c',4),('u','c',3),('v','c',5),('u','d',5)]:
            self.assertFalse(arrived(m,boat,cid,now))
        self.assertFalse(arrived(dict(m,expiry_timestamp_ns=4),'u','c',5))

    def test_joint_view_requires_same_identity_and_interval(self):
        c=dict(same_instance=True,communication_closed=True,track_conflicts=0,target_id='t',
               correlation_id='c',start_tick=10,ack_tick=20,end_tick=90,stages=[dict(instance_id='i')])
        v=dict(target_id='t',instance_id='i',simulation_tick=20)
        self.assertEqual(classify_views(v,[c]),['c'])
        for key,value in [('simulation_tick',9),('simulation_tick',21),('target_id','other'),('instance_id','j')]:
            self.assertFalse(classify_views(dict(v,**{key:value}),[c]))
        self.assertFalse(classify_views(v,[dict(c,communication_closed=False)]))


if __name__=='__main__':
    unittest.main()
