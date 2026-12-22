"""Maritime 1.4 access boundary. Only trusted raw sensor journals can issue fields."""
import json, hashlib, math, re
from pathlib import Path
from bisect import bisect_right
from collections import defaultdict
from PIL import Image
from input_policy import instant, field, validate_inputs, CHANNELS, BOATS
from stage2_qa import check, rows
from hmr_storage import paths, safe_join
from jsonschema import Draft202012Validator

ROOT=Path(__file__).resolve().parents[1]
def encode(x):
    return json.dumps(x,ensure_ascii=False,allow_nan=False,sort_keys=True,separators=(',',':'))
def sha(x):return hashlib.sha256(encode(x).encode()).hexdigest()
def read(p):
    x=json.loads(p.read_text(encoding='utf-8-sig'));encode(x);return x
def lines(p):
    with p.open(encoding='utf-8-sig') as f:
        for line in f:
            x=json.loads(line);encode(x);yield x
def ns(utc):return instant(utc)*100
POLICY=read(ROOT/'Configs/roles.json')
RULE={r['role_id']:r for r in POLICY['roles']}
# Restore the frozen status-only policy for historical releases.
import copy
PORT_INITIAL=copy.deepcopy(POLICY)
r=next(x for x in PORT_INITIAL['roles'] if x['role_id']=='target_recognition')
r['allowed_actions'].remove('HANDOFF_REQUEST')
for kind in ('HANDOFF_ACK','HANDOFF_FAILED'):r['allowed_messages'].remove(kind)
LEGACY=copy.deepcopy(PORT_INITIAL)
for role in LEGACY["roles"]:role.pop("controller_observations")
for kind in ('RECOGNITION_RESPONSE','TRACKING_UPDATE'):
    LEGACY['roles'][0]['allowed_messages'].remove(kind)
DS=dict(zip(RULE,'SRT'))
SCHEMA={d:Draft202012Validator(read(ROOT/f'Schemas/Role14/Dataset_{d}.schema.json')) for d in 'SRT'}
# Unsplit annotation previews have their own validators. Frozen release schemas remain unchanged.
def _preview_schema(validator):
    spec=copy.deepcopy(validator.schema)
    spec['properties']['split']={'const':'unassigned'}
    return Draft202012Validator(spec)
D3_SCHEMA={k:_preview_schema(v) for k,v in SCHEMA.items()}

def trusted_file(root,rel):
    p=safe_join(root,rel)
    check(p.resolve()==p and p.is_file(),str(p))
    return p

class Archive:
    def __init__(self,root):
        self.p=root=Path(root).absolute()
        self.mid=root.name
        check(root.resolve()==root and root.is_relative_to(paths().raw) and re.fullmatch('Mission_[0-9]+T[0-9]+Z_[a-f0-9]{32}',self.mid),'raw root')
        r=self.report=read(root/'mission_report.json')
        check(r['missionId']==self.mid and r['status']=='Completed' and not r['error'],'incomplete: retain raw only')
        self.cfg=read(root/'mission_config.json')
        self.scene=read(root/'scenario.json')
        self.sc=self.scene['id']
        self.env=read(trusted_file(root,'EnvironmentMetadata/'+self.sc+'.json'))
        self.base=ns(r['epochUtc']); self.hz=r['simulationHz']
        self.boats={x['id']:x for x in self.cfg['usvs']}
        self.mapping={x['usvId']:x['role'] for x in r['usvs']}
        check(set(self.mapping)==BOATS and set(self.mapping.values())==set(RULE) and len(r['usvs'])==3,'role assignment')
        self.sensors={};self.inbox=defaultdict(list);self.task_inbox=defaultdict(list);self.hashes={}
        self.settings=read(root/'capture_settings.json') if (root/'capture_settings.json').exists() else {}
        check(self.settings.get('protocol_id','sensor_based')=='sensor_based','Oracle archive excluded')
        check(not self.settings.get('human_assisted') and not self.settings.get('oracle_high_level_dependency_count'),'assistance excluded')
        shield=root/'ShieldInterceptions/records.jsonl'
        summary=root/'oracle_intervention_report.json'
        if summary.exists():
            meta=read(summary)
            check(meta['mission_id']==self.mid and meta['protocol_id']=='sensor_based' and
                  meta['oracle_intervention_count']==0 and not meta.get('oracle_high_level_dependency_count') and
                  shield.is_file(),'Oracle summary mismatch')
        check(not shield.exists() or not any(lines(shield)),'shield intervention: separate audit only')
        self.tasks={};self.receipts={}
        self.new=(root/'role_policy.json').exists()
        self.rotation='legacy'
        if self.new:
            saved=read(root/'role_policy.json')
            check(saved['roles'] in (POLICY['roles'],PORT_INITIAL['roles'],LEGACY['roles']) and saved['version']=='1.4','unknown policy')
            assignments=list(lines(root/'role_assignments.jsonl'))
            self.rotation=assignments[0]['rotation']
            check(len(assignments)==6 and [self.mapping[u] for u in sorted(BOATS)]==next(x['roles'] for x in saved['rotations'] if x['name']==self.rotation),'rotation')
            for u in BOATS:
                a,b=[x for x in assignments if x['usv_id']==u]
                check(a['effective_ns']==self.base and b['end_ns']==self.clock(b['simulation_tick']) and
                      all(x['role_assignment_id']==self.aid(u) and x['role_id']==self.mapping[u] for x in (a,b)),'assignment boundary')
        for counts in r['usvs']:
            u=counts['usvId'];b=self.boats[u]
            check(b['role']==self.mapping[u],'role mismatch')
            for k in ('rgb','gps','imu'):
                table=rows(trusted_file(root,f'{u}/{k.upper()}/'+('frames.csv' if k=='rgb' else k+'.csv')))
                freq=b['camera' if k=='rgb' else k]['hz']
                check(self.hz%freq==0 and len(table)==counts[k]==round(r['elapsedSeconds']*freq)>0,'frame count '+k)
                for i,row in enumerate(table):
                    tick=i*(self.hz//freq)
                    check(row['mission_id']==self.mid and row['usv_id']==u and row['scenario_id']==self.sc and row['sensor_id']==k and
                          int(row['simulation_tick'])==tick and int(row['frame_id'])==i+1 and ns(row['timestamp_utc'])==self.clock(tick),'sensor sync')
                    if k=='rgb':check(row['file']==f'frame_{i+1:06d}.png','RGB filename')
                    else:check(row['source']=='SIM_'+k.upper(),'sim source')
                self.sensors[u,k]=table
            if self.new:
                notes=list(lines(root/u/'RoleEvents.jsonl'))
                check(len(notes)==counts['rgb'],'runtime history')
                for i,n in enumerate(notes):
                    check(n['frame_id']==i+1 and n['role_assignment_id']==self.aid(u) and n['event_type']==RULE[b['role']]['recording_policy'] and
                          n['timestamp_ns']==ns(self.sensors[u,'rgb'][i]['timestamp_utc']),'event alignment')
        if self.new:self.messages()
    def aid(self,u):return self.mid+'/'+u+'/0'
    def clock(self,t):return self.base+t*10**9//self.hz
    def messages(self):
        sent={};received={}
        for u in BOATS:
            for m in lines(trusted_file(self.p,u+'/Communication/messages.jsonl')):
                s,d=m['sender'],m['recipient']; key=m['message_id'];t=m['send_tick']
                sr,dr=self.mapping[s],self.mapping[d]
                if m['message_type']!='PEER_STATUS':
                    kind=m['message_type'];cue=json.loads(m['payload'])
                    n=t*self.boats[s]['camera']['hz']//self.hz+1
                    check(1<=n<=len(self.sensors[s,'rgb']) and n==m['frame_id'] and key.startswith(self.mid+'/'+s+'/task/'),'task frame')
                    check(m['parent_message_id']!=key and (m['parent_message_id'] or key==m['correlation_id']),'task root')
                    check(self.settings and s!=d and m['usv_id']==u and m['mission_id']==self.mid and m['scenario_id']==self.sc and
                          m['source_usv_id']==s and m['destination_usv_id']==d and m['source_role_id']==sr and m['destination_role_id']==dr and
                          kind in RULE[sr]['allowed_actions'] and kind in RULE[dr]['allowed_messages'] and
                          m['data_source']=='rule_based_estimate' and m['creation_timestamp_ns']==self.clock(t) and
                          set(cue)==set('x z vx vz sample candidate result'.split()) and 0<=cue['sample']<=t and
                          all(math.isfinite(cue[k]) for k in ('x','z','vx','vz')) and re.fullmatch('cue-[0-9]+',cue['candidate']) and
                          cue['result'] in ('moving_contact','unclassified','recheck','moving_contact_type_unknown','insufficient_evidence','track_unclassified_contact','local_measurement','no_association'),'bad task')
                    store=self.tasks if m['direction']=='send' else self.receipts
                    check(key not in store and (u,m['direction'],m['event_order']) in [(s,'send',4),(d,'receive',1)],'task order')
                    store[key]=m
                    continue
                n=t*self.boats[s]['camera']['hz']//self.hz+1
                check(s!=d and m['usv_id']==u and m['mission_id']==self.mid and m['scenario_id']==self.sc and
                   m['source_usv_id']==s and m['destination_usv_id']==d and m['destination_role_id']==dr and m['source_role_id']==sr and
                   m['message_type']=='PEER_STATUS' and 'PEER_STATUS' in RULE[sr]['allowed_actions'] and 'PEER_STATUS' in RULE[dr]['allowed_messages'] and
                   m['data_source']=='sensor_measurement' and m['payload']==f'rgb_count={n}' and m['frame_id']==n and
                   1<=n<=len(self.sensors[s,'rgb']) and key==f'{self.mid}/{s}/{d}/{t}' and self.clock(t)==m['creation_timestamp_ns'],'untrusted packet')
                journal=sent if m['direction']=='send' else received
                check(key not in journal and (u,m['direction'],m['event_order']) in [(s,'send',4),(d,'receive',1)],'direction')
                journal[key]=m
        for k,m in received.items():
            a=sent[k];v=m['available_timestamp_ns']
            check(a['delivery_status']=='queued' and m['delivery_status']=='delivered' and not m['packet_lost'] and
                a['creation_timestamp_ns']<=a['send_timestamp_ns']==m['send_timestamp_ns']<=m['receive_timestamp_ns']<=v<a['expiry_timestamp_ns']==m['expiry_timestamp_ns']
                and self.clock(m['simulation_tick'])==ns(m['timestamp_utc'])==v and v>m['creation_timestamp_ns'],'arrival')
            self.inbox[m['recipient']].append(m)
        for key,m in self.receipts.items():
            a=self.tasks[key]
            check(all(a[k]==m[k] for k in ('payload','frame_id','recipient','sender','message_type','send_tick','parent_message_id','correlation_id','expiry_timestamp_ns','send_timestamp_ns')) and
              a['delivery_status']=='queued' and m['delivery_status']=='delivered' and not m['packet_lost'] and
              a['creation_timestamp_ns']<=a['send_timestamp_ns']<=m['receive_timestamp_ns']<=m['available_timestamp_ns']<m['expiry_timestamp_ns'] and
              m['available_timestamp_ns']>m['creation_timestamp_ns'] and
              m['message_type'] in RULE[self.mapping[m['recipient']]]['allowed_messages'] and
              m['available_timestamp_ns']==self.clock(m['simulation_tick'])==ns(m['timestamp_utc']),'task causality')
            self.task_inbox[m['recipient']].append(m)
        for m in self.tasks.values():
            parent=m['parent_message_id']
            if parent:
                prev=self.tasks[parent]
                check(prev['correlation_id']==m['correlation_id'] and
                     (prev['sender']==m['sender'] and prev['creation_timestamp_ns']<=m['creation_timestamp_ns'] or
                      prev['recipient']==m['sender'] and self.receipts[parent]['available_timestamp_ns']<=m['creation_timestamp_ns']),'parent not available')
        self.sent=sent
    def image(self,u,i):
        return trusted_file(self.p,f'{u}/RGB/frame_{i:06d}.png')
    def issue(self,u,frames,task):
        rule=RULE[self.mapping[u]]
        check(task in rule['primary_tasks']+rule['auxiliary_tasks'] and frames and 1<=frames[0]<=frames[-1]<=len(self.sensors[u,'rgb']) and frames==list(range(frames[0],frames[-1]+1)),'role/history')
        if len(frames)>1:check('local_frames' in rule['allowed_history'],'history denied')
        current=self.sensors[u,'rgb'][frames[-1]-1]
        utc=current['timestamp_utc'];now=ns(utc); tick=int(current['simulation_tick'])
        old=[];meta=[]
        for k,i in [('rgb',i) for i in frames]+[(k,1+tick*self.boats[u][k]['hz']//self.hz) for k in ('gps','imu')]:
            check(k in rule['allowed_observations'],'observation denied')
            r=self.sensors[u,k][i-1];time=ns(r['timestamp_utc'])
            if k=='rgb':
                val=dict(path=f'media/{self.mid}/{u}/RGB/'+r['file'],frame_id=i,role=self.mapping[u])
                if (u,i) not in self.hashes:self.hashes[u,i]=hashlib.sha256(self.image(u,i).read_bytes()).hexdigest()
                data={'sha256':self.hashes[u,i]}
            else:
                val={key:float(r[key]) if r[key] else None for key in CHANNELS[k][2]}
                data=val
            old.append(field(k,u,r['timestamp_utc'],utc,val))
            meta.append(dict(source_type=CHANNELS[k][0],source_usv_id=u,source_sensor_id=k,capture_time=time,available_time=time,
                derived_from=[f'{k}/{i}'],access_scope='local',semantic_type=k,is_ground_truth=False,allowed_for_inference=True,
                event_order=2,value=data))
        validate_inputs(old,u,utc,mission=self.mid)
        messages=[]
        for m in self.inbox[u]:
            if m['available_timestamp_ns']<=now<m['expiry_timestamp_ns']:
                messages.append(dict(source_type='sensor_measurement',source_usv_id=m['sender'],source_sensor_id='p2p',
                    capture_time=m['creation_timestamp_ns'],available_time=m['available_timestamp_ns'],derived_from=[m['message_id']],
                    access_scope='received',semantic_type='PEER_STATUS',is_ground_truth=False,allowed_for_inference=True,event_order=1,value=m['payload']))
        for m in self.task_inbox[u]:
            if m['available_timestamp_ns']<=now<m['expiry_timestamp_ns'] and m['message_type'] in rule['allowed_messages']:
                messages.append(dict(source_type='rule_based_estimate',source_usv_id=m['sender'],source_sensor_id='p2p',
                    capture_time=m['creation_timestamp_ns'],available_time=m['available_timestamp_ns'],derived_from=[m['message_id']],
                    access_scope='received',semantic_type=m['message_type'],is_ground_truth=False,allowed_for_inference=True,event_order=1,value=json.loads(m['payload'])))
        messages.sort(key=lambda m:(m['available_time'],m['derived_from'][0]))
        return dict(images=meta[-3:-2],sensor_records=meta[-2:],history=meta[:-3],received_messages=messages,instruction=task)

def authorize(row,a):
    u=row['usv_id'];r=a.mapping[u];frames=row['provenance']['source_frame_ids']
    preview=row.get('split')=='unassigned' and row.get('provenance',{}).get('generator_version')=='Role14-D3.1'
    (D3_SCHEMA if preview else SCHEMA)[DS[r]].validate(row)
    check(row['mission_id']==a.mid and row['role_id']==r and row['role_assignment_id']==a.aid(u) and
          row['scenario_id']==a.sc and row['protocol_id']=='deployment','oracle or invalid origin')
    expected=a.issue(u,frames,row['task_type'])
    check(row['decision_timestamp_ns']==expected['images'][0]['capture_time'] and encode(row['input'])==encode(expected),'untrusted input lineage or time')
    return expected
def get_inference_input(row,archive):
    obj=authorize(row,archive)
    frames=row['provenance']['source_frame_ids']
    def image(i,m):
        data=archive.image(row['usv_id'],i).read_bytes()
        check(hashlib.sha256(data).hexdigest()==m['value']['sha256'],'image changed')
        return data
    return dict(images=[image(i,m) for i,m in zip(frames,obj['history']+obj['images'])],
        sensor_records=[x['value'] for x in obj['sensor_records']],
        observation_times_ns=[m['capture_time']-archive.base for m in obj['history']+obj['images']],
        received_messages=[dict(sender=m['source_usv_id'],message_type=m['semantic_type'],payload=m['value'],
                                capture_ns=m['capture_time']-archive.base,
                                available_ns=m['available_time']-archive.base) for m in obj['received_messages']],
        instruction=obj['instruction'])
def get_supervision(row):return row['supervision']
def get_evaluation_reference(row):return row['evaluation']
def as_qwen3_vl(inputs,*,role_id=None,mode='role_specialized',image_format='bytes',answer=None):
    if role_id is not None or image_format!='bytes' or answer is not None:
        from role14_prompts import format_vlm_messages
        return format_vlm_messages(inputs,role_id=role_id,mode=mode,image_format=image_format,answer=answer)
    return [{'role':'user','content':[{'type':'image','image':b} for b in inputs['images']]+
        [{'type':'text','text':encode({k:v for k,v in inputs.items() if k!='images'})}]}]

