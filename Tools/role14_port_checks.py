"""Focused tests. In-memory packets are never added to a dataset."""
import tempfile
from unittest.mock import patch
import role14_access as access
from role14_access import *
from role14_loader import load_role_dataset
from role14_port import export,unblocked

def verify():
    for sender,receiver,types in [
            ('target_recognition','target_tracking',['TRACKING_REQUEST','HANDOFF_REQUEST']),
            ('target_tracking','target_recognition',['HANDOFF_ACK','HANDOFF_FAILED'])]:
        for typ in types:
            assert typ in RULE[sender]['allowed_actions'] and typ in RULE[receiver]['allowed_messages'],typ
    print('PASS handoff ACL / request, tracking and both replies')
    release=paths().roles/'Role14/S02_20261218'
    for ds in ('S','R','T','Mixed'):
        inp=next(load_role_dataset(release,ds,preview=True))
        assert inp['images']
        print('PASS legacy',ds,inp['instruction'])
    root=paths().raw/'MaritimeV12/S02'
    a=Archive(next(root.glob('Mission_20261218T080824384Z_*')))
    u,v,w=[next(z for z,r in a.mapping.items() if r==role) for role in RULE]
    a.settings=dict(protocol_id='sensor_based')
    packets=defaultdict(list)
    w_clock='USV_03'
    def add(s,d,kind,t,parent=''):
        key=a.mid+'/'+s+'/task/1'
        utc=a.sensors[w_clock,'rgb'][t//10+1]['timestamp_utc']
        m=dict(mission_id=a.mid,scenario_id=a.sc,usv_id=s,message_id=key,send_tick=t,frame_id=1+t*a.boats[s]["camera"]["hz"]//a.hz,
               source_usv_id=s,destination_usv_id=d,source_role_id=a.mapping[s],destination_role_id=a.mapping[d],
               sender=s,recipient=d,data_source='rule_based_estimate',message_type=kind,direction='send',event_order=4,
               payload=encode(dict(sample=t-10,candidate='cue-10',result='unclassified',x=2,z=3,vx=1,vz=0)),
               creation_timestamp_ns=a.clock(t),send_timestamp_ns=a.clock(t),expiry_timestamp_ns=a.clock(t+40),
               delivery_status='queued',parent_message_id=parent,correlation_id=parent or key)
        packets[s].append(m)
        packets[d].append(dict(m,usv_id=d,direction='receive',event_order=1,packet_lost=False,delivery_status='delivered',
                               receive_timestamp_ns=a.clock(t+9),simulation_tick=t+10,available_timestamp_ns=a.clock(t+10),timestamp_utc=utc))
        return key
    first=add(u,v,'RECOGNITION_REQUEST',10)
    add(v,w,'TRACKING_REQUEST',20,first)
    def run(data):
        a.inbox.clear();a.tasks.clear();a.receipts.clear()
        with patch.object(access,'lines',lambda path:data[path.parent.parent.name]):
            a.messages()
    run(packets)
    assert len(a.tasks)==len(a.receipts)==2 and not a.inbox
    print('PASS authorized chain / isolated task messages')
    for key,value in [('sample',11),('instance_id','hidden'),('target_class','secret')]:
        bad=copy.deepcopy(packets);s=bad[u][0];s['payload']=encode(dict(json.loads(s['payload']),**{key:value}))
        try:run(bad)
        except ValueError as e:assert 'bad task' in str(e)
        else:raise AssertionError(key)
        print('PASS reject',key)
    late=copy.deepcopy(packets);late[v][0].update(simulation_tick=30,available_timestamp_ns=a.clock(30),timestamp_utc=a.sensors[w_clock,'rgb'][3]['timestamp_utc'])
    try:run(late)
    except ValueError as e:assert 'parent not available' in str(e)
    else:raise AssertionError('future parent')
    print('PASS reject late parent')
    run(packets)
    a.split='train'
    a.port_events={(v,1):[dict(simulation_tick=0,candidate_bbox=[10,12,80,73])]}
    with tempfile.TemporaryDirectory() as folder:
        out=Path(folder);result=export([a],out)
        assert result['candidate_crops']==1
        assert len(list(lines(next(out.rglob('task_chain.jsonl')))))==2
    print('PASS crop round-trip on historical RGB / fixture coordinates')
    cam=dict(world_x=0,world_y=2,world_z=0)
    box=dict(kind='obstacle',collider_center=dict(x=0,y=1,z=3),heading=45,local_size=dict(x=1,y=4,z=1))
    r=dict(x=0,y=8,width=2,height=2)
    assert unblocked(cam,{0},r,1,[],{})=={0} and not unblocked(cam,{0},r,1,[box],{})
    print('PASS rotated occluder / clear ray')
if __name__=='__main__':verify()

