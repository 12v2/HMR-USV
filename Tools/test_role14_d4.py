"""Small D4 edge cases. No synthetic data is exported."""
import unittest
from role14_d4 import matching_contact, verdict, gaps, DISC,REQ,RESP,PASS,TRACK,ACK


class D4Boundary(unittest.TestCase):
    def test_evidence(self):
        q = dict(x=1,z=2,vx=3,vz=4,sample=7)
        o = dict(peer=False,observation_tick=7,arrival_tick=9,
                 obstacle_id='A',position=dict(x=1,y=2),velocity=dict(x=3,y=4))
        self.assertEqual(matching_contact([(9,o)],q,9)[0],'A')
        self.assertIsNone(matching_contact([(9,o)],q,8)[0])
        self.assertIsNone(matching_contact([(9,dict(o,peer=True))],q,9)[0])
        self.assertIsNone(matching_contact([(9,o)],dict(q,x=1.01),9)[0])
        self.assertEqual(matching_contact([(9,o),(9,dict(o,obstacle_id='B'))],q,9)[1],'ambiguous')

    def test_chain(self):
        stages = {k:dict(message_id=k,parent_message_id=p,send_tick=3*i,available_tick=3*i+2,
                         instance_id='A',measurement_tick=3*i-1) for i,(k,p) in enumerate(
                          [(DISC,''),(REQ,DISC),(RESP,REQ),(PASS,RESP),(TRACK,PASS),(ACK,PASS)])}
        stages[ACK]['result']='local_measurement'
        stages[RESP]['result']='moving_contact_type_unknown'
        self.assertEqual(verdict(stages,DISC),'same_instance')
        for key, change, expected in [(ACK,dict(available_tick=None),'incomplete'),
                (ACK,dict(parent_message_id=REQ),'incomplete'),(ACK,dict(measurement_tick=1),'incomplete'),
                (REQ,dict(available_tick=10),'incomplete'),(RESP,dict(result='insufficient_evidence'),'incomplete'),
                (ACK,dict(instance_id='B'),'identity_conflict'),(PASS,dict(instance_id=None),'unresolved_identity')]:
            modified=stages.copy()
            modified[key]=dict(stages[key],**change)
            self.assertEqual(verdict(modified,DISC),expected)

    def test_gap_boundaries(self):
        seq=[dict(frame_uid=str(i),role_id='T',simulation_tick=i,
             labels={'A':dict(target_visible=k=='visible',state=k,instance_id='a')})
             for i,k in enumerate('full visible full full visible no_projection visible full'.split())]
        rows=list(gaps({'u':seq}))
        self.assertEqual([r['kind'] for r in rows],
                         ['initial_absence','reappearance','reappearance','open_at_end'])
        self.assertEqual(rows[1]['missing_uids'],['2','3'])
        self.assertEqual(rows[2]['cause'],'no_projection')


if __name__=='__main__':
    unittest.main()
