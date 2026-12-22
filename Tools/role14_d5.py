"""D5 local human review. Only the separate annotation directory is writable."""
import argparse
import json
import secrets
import sqlite3
import webbrowser
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from role14_d3 import ROOT, TASKS, check, digest, encode, lines, paths, read, safe_join, trusted_file
from role14_keyframes import PROMPTS, EVIDENCE
from role14_review import FIELDS, EXTRA, schema, validate

HERE = Path(__file__).resolve().parent
DECISIONS = ('approved','needs_correction','ambiguous','rejected')
CHOICES = {'chain':['same','different','incomplete','uncertain'],
           'gap':['occlusion','out_of_view','mixed','uncertain'],
           'qa':['supported','incorrect','insufficient','invalid']}


def checked(root, rel, expected):
    file = trusted_file(root,rel)
    check(digest(file)==expected,'Changed source '+rel)
    return file


def load(folder=None):
    s=paths()
    if not folder:
        editions=list((s.roles/'Role14'/'D4-01').glob('Mission_*/manifest.json'))
        check(len(editions)==1,'Specify one D4 mission folder')
        folder=editions[0].parent
    root=Path(folder).resolve(strict=True)
    meta=read(trusted_file(root,'manifest.json'))
    mid=meta['mission_id']
    check(root==safe_join(s.roles,'Role14/'+meta['edition']+'/'+mid) and
          meta['version']=='Role14-D4.1' and meta['split']=='unassigned','D4 source mismatch')
    d3=safe_join(s.roles,meta['d3_path'])
    d1=safe_join(s.datasets,meta['derived_path'])
    raw=safe_join(s.raw,meta['raw_path'])
    a,b=[read(checked(path,'manifest.json',meta['source_sha256'][k]))
         for path,k in ((d3,'d3'),(d1,'d1d2'))]
    check(mid==a['mission_id']==b['mission_id']==raw.name and a['rules']['tasks']==TASKS and
          b['source']==a['raw_path']==meta['raw_path'],'Source mismatch')
    def records(kind):
        name=kind+'.jsonl'
        for x in lines(checked(root,name,meta['sha256'][name])):
            check(x['mission_id']==mid and x['allowed_for_inference'] is False,'wrong D4 scope')
            yield x
    frames={x['frame_uid']:x for x in records('frames')}
    media={}
    def media_id(file):
        k=str(len(media))
        media[k]=file
        return k
    timeline={}
    for f in frames.values():
        f['image']=media_id(trusted_file(raw,f['image_ref'][len(meta['raw_path'])+1:]))
        check(f['image_ref'].startswith(meta['raw_path']+'/') and
              f['image_ref'].endswith('/RGB/frame_%06d.png'%f['frame_id']),'unexpected RGB')
        timeline.setdefault(f['usv_id'],[]).append(f['frame_uid'])
        for lab in f['targets'].values():
            if lab['mask_ref']:
                check(lab['mask_ref'].startswith('GroundTruth/Masks/') and lab['mask_ref'].endswith('.png'),'bad mask')
                lab['mask']=media_id(trusted_file(raw,lab['mask_ref']))
    tasks={}
    def add(kind,key,refs,targets,**info):
        check(key not in tasks and len(refs)==len(targets)>0 and
              all(uid in frames and (not t or t in frames[uid]['targets']) for uid,t in zip(refs,targets)),
              'invalid task references')
        f=frames[refs[0]]
        tasks[key]=dict(kind=kind,key=key,refs=refs,targets=targets,role=f['role_id'],boat=f['usv_id'],**info)
    for x in lines(checked(d1,'review_queue.jsonl',b['checksum']['review_queue.jsonl'])):
        uid=x['frame_uid']
        f=frames[uid]
        lab=f['targets'][x['target_id']]
        check(x['review_key']==lab['review_key'] and x['instance_id']==lab['instance_id'],'wrong target')
        i=f['frame_id']-1
        refs=timeline[f['usv_id']][max(0,i-2):i+3]
        add('image',x['review_key'],refs,[x['target_id']]*len(refs),anchor=refs.index(uid),
            auto=dict(class_id=x['semantic']['class_id'],category=x['semantic']['class_name'],mapping=x['semantic']['mapping_status'],
                      clarity=x['recognizability'],state=lab['state'],truncated=lab['truncated'],
                      occlusion=lab['object_occlusion_ratio']))
    for ds in 'SRT':
        for x in lines(checked(d3,'Dataset_'+ds+'/samples.jsonl',a['sha256'][ds])):
            refs=x['provenance']['frame_uids']
            check(x['sample_id'] in frames[refs[-1]]['d3_endpoint_samples'] and x['mission_id']==mid,
                  'unlinked D3 sample')
            add('qa',x['sample_id'],refs,[None]*len(refs),anchor=len(refs)-1,
                question=TASKS[x['role_id']][x['task_type']],task=x['task_type'],
                auto=x['supervision']['answer'],order=x['evaluation']['target_ids'])
    messages={x['message_id']:x for x in records('messages')}
    for x in records('chains'):
        anchor=[messages[k] for k in x['anchor_messages']]
        ms=[messages[k] for k in x['message_ids']]
        add('chain',x['correlation_id'],[m['frame_uid'] for m in anchor],[m['target_id'] for m in anchor],
            anchor=0, stages=[m['message_type'] for m in anchor],
            log=[[m['message_type'],m['sender'],m['recipient'],m['send_tick'],m['available_tick']] for m in ms],
            auto={k:x[k] for k in ('outcome','classification_result','tracking_entry','measured_track_events')})
    for x in records('gaps'):
        if x['kind']!='reappearance':
            continue
        refs=[x['before_uid'],*x['missing_uids'],x['after_uid']]
        add('gap',x['gap_id'],refs,[x['target_id']]*len(refs),anchor=0,auto=dict(cause=x['cause']))
    taxonomy=read(ROOT/'Configs/maritime_taxonomy.json')
    cfg=dict(mission=mid,scenario=meta['scenario_id'],hz=meta['clock_hz'],edition=meta['edition'],
             digest=digest(root/'manifest.json'),frames_digest=b['checksum']['frames.jsonl'],
             classes={k:v[-1] for k,v in taxonomy['classes'].items()},prompts=PROMPTS,
             evidence=EVIDENCE,attributes=FIELDS+EXTRA)
    out=safe_join(s.annotations,'Role14/D5-01/'+meta['edition']+'/'+mid)
    check(out==out.resolve(),'redirected annotation folder')
    return cfg,frames,tasks,media,out


def clean(data,task,cfg,user):
    kind=task['kind']
    status=data['status']
    note=data['note'].strip()
    check(status in DECISIONS and len(note)<=3000 and (status=='approved' or note),'未通过的项目请说明原因')
    judgment=data['judgment']
    answer=dict(status=status,note=note,judgment=judgment)
    if kind=='image':
        r=task['role']
        check(judgment in PROMPTS[r]+['uncertain'] and
              data['evidence'] in [*EVIDENCE[r],'insufficient'],'请选择角色判断及画面依据')
        cls,clarity,occ=data['category'],data['clarity'],data['occlusion']
        attrs=data['attributes']
        check(cls in ['',*cfg['classes']] and isinstance(attrs,list) and set(attrs)<=set(FIELDS+EXTRA),
              '类别或属性不在词表')
        check(clarity in ['clearly_recognizable','partially_recognizable','insufficient_evidence','fully_occluded']
              and occ in ['clear','partial','full','unknown'],'请选择可辨程度和遮挡状态')
        check((occ=='full')==(clarity=='fully_occluded'),'完全遮挡与可辨程度不一致')
        check(clarity not in ('insufficient_evidence','fully_occluded') or (not cls and not attrs),
              '证据不足时请清空类别和属性')
        if status=='approved':
            check(occ=={'visible':'clear','partial':'partial','full':'full'}.get(task['auto']['state']),
                  '遮挡与自动标签不同，请选需修正或存疑')
            check(not cls or cls in ('unknown','unknown_vessel',task['auto']['class_id']),
                  '船型与自动标签不同，请选需修正或存疑')
            check(clarity!='clearly_recognizable' or cls not in ('','unknown','unknown_vessel'),
                  '清晰可辨时请选择可确认的类别')
        vote=dict(reviewed_by=user,review_notes=note,visible_attributes=sorted(attrs),
                  semantic_review_status=status,recognizability=clarity,observed_class=cls,
                  exception='',annotation_correct={'approved':'yes','needs_correction':'no',
                  'rejected':'no'}.get(status,'unreviewed'))
        validate(vote,schema('image'))
        answer.update(vote=vote,evidence=data['evidence'],occlusion=occ)
    else:
        check(judgment in CHOICES[kind],'请选择判断')
        if status=='approved':
            if kind=='qa':
                check(judgment=='supported','问答通过需要画面支持')
            if kind=='chain':
                expected={'same_instance':'same','identity_conflict':'different'}.get(task['auto']['outcome'],'incomplete')
                check(judgment==expected,'与自动结论不同，请选需修正或存疑')
            if kind=='gap':
                expected={'full_occlusion':'occlusion','no_projection':'out_of_view','mixed_or_unresolved':'mixed'}
                check(judgment==expected[task['auto']['cause']],'与自动原因不同，请选需修正或存疑')
        if kind=='qa' and status=='needs_correction':
            correction=data['correction'].strip()
            check(0<len(correction)<=5000,'请填写建议答案')
            answer['suggested_answer']=correction
    return answer


class Desk:
    def __init__(self,parts):
        self.cfg,self.frames,self.tasks,self.media,self.out=parts
        self.db=self.out/'history.sqlite'
        self.page=Path(__file__).with_suffix('.html').read_bytes()
        self.token=secrets.token_urlsafe(32)

    def connect(self):
        self.out.mkdir(parents=True,exist_ok=True)
        check(self.db.resolve()==self.db,'unsafe history location')
        con=sqlite3.connect(self.db)
        con.execute('CREATE TABLE IF NOT EXISTS votes (id INTEGER PRIMARY KEY, digest TEXT, user TEXT, task TEXT, body TEXT)')
        con.execute('CREATE INDEX IF NOT EXISTS latest ON votes(digest,user,task,id)')
        return con

    def request(self,action,data):
        user=data['user'].strip()
        check(1<=len(user)<=64 and user.isprintable(),'请填写复核人姓名或代号')
        source=self.cfg['digest']
        if action=='progress':
            if not self.db.exists():
                return {}
            con=self.connect()
            try:
                return {k:dict(json.loads(body),revision=i) for k,i,body in con.execute(
                    'SELECT task,id,body FROM votes WHERE digest=? AND user=? ORDER BY id',(source,user))}
            finally:
                con.close()
        if action=='export':
            rows=self.request('progress',data)
            check(rows,'尚无可导出的记录')
            self.out.mkdir(parents=True,exist_ok=True)
            name='snapshot-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'-'+secrets.token_hex(3)+'.jsonl'
            with (self.out/name).open('x',encoding='utf-8',newline='\n') as f:
                for row in rows.values():
                    f.write(encode(row)+'\n')
            return dict(file=str(self.out/name),count=len(rows))
        check(action=='save' and data['digest']==source,'版本不匹配')
        key=data['key']
        task=self.tasks[key]
        decision=clean(data['decision'],task,self.cfg,user)
        context=[]
        for uid,target in zip(task['refs'],task['targets']):
            f=self.frames[uid]
            ref={k:f[k] for k in ('frame_uid','frame_id','sensor_id','usv_id','role_id','timestamp_utc',
                                   'simulation_tick','image_ref')}
            ref.update(target_id=target,instance_id=f['targets'][target]['instance_id'] if target else None)
            context.append(ref)
        row=dict(task_key=key,kind=task['kind'],reviewed_by=user,source='human_review',
                 mission_id=self.cfg['mission'],scenario_id=self.cfg['scenario'],d4_digest=source,
                 edition=self.cfg['edition'],frames_sha256=self.cfg['frames_digest'],
                 anchor=task['anchor'],context=context,decision=decision,allowed_for_inference=False,
                 approved_for_training=False,review_timestamp=datetime.now(timezone.utc).isoformat())
        con=self.connect()
        try:
            with con:
                con.execute('BEGIN IMMEDIATE')
                old=con.execute('SELECT max(id) FROM votes WHERE digest=? AND user=? AND task=?',
                                (source,user,key)).fetchone()[0] or 0
                check(old==data['revision'],'记录已更新，请刷新后重新查看')
                row['revision']=con.execute('INSERT INTO votes(digest,user,task,body) VALUES (?,?,?,?)',
                                            (source,user,key,encode(row))).lastrowid
        finally:
            con.close()
        return row


def serve(desk):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):
            pass

        def respond(self,body,kind='application/json',status=200):
            if not isinstance(body,bytes):
                body=encode(body).encode('utf8')
            self.send_response(status)
            self.send_header('Content-Type',kind)
            self.send_header('Content-Length',str(len(body)))
            self.send_header('Referrer-Policy','no-referrer')
            self.send_header('X-Content-Type-Options','nosniff')
            self.send_header('Content-Security-Policy',"default-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'")
            self.send_header('Cache-Control','private, max-age=300' if kind=='image/png' else 'no-store')
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            self.dispatch(False)

        def do_POST(self):
            self.dispatch(True)

        def dispatch(self,post):
            prefix='/'+desk.token+'/'
            if (self.headers.get('Host')!=self.server.host or not self.path.startswith(prefix)
                    or post and (self.headers.get('Origin')!='http://'+self.server.host or
                                 self.headers.get('Content-Type')!='application/json')):
                return self.respond({},status=403)
            path=self.path[len(prefix):]
            try:
                if post:
                    length=int(self.headers.get('Content-Length','0'))
                    check(0<length<=65536,'请求过大')
                    return self.respond(desk.request(path,json.loads(self.rfile.read(length))))
                if path=='':
                    return self.respond(desk.page,'text/html; charset=utf-8')
                if path=='data':
                    return self.respond(dict(cfg=desk.cfg,frames=desk.frames,tasks=list(desk.tasks.values())))
                if path.startswith('media/'):
                    return self.respond(desk.media[path[6:]].read_bytes(),'image/png')
                self.respond({},status=404)
            except (KeyError,AttributeError,ValueError,TypeError) as e:
                self.respond(dict(error=str(e)[:200]),status=400)
            except (BrokenPipeError,ConnectionResetError):
                pass
            except (OSError,sqlite3.Error):
                self.respond(dict(error='读写失败，请检查文件位置、权限及磁盘空间'),status=500)
    http=ThreadingHTTPServer(('127.0.0.1',0),Handler)
    http.host='127.0.0.1:'+str(http.server_port)
    http.url='http://'+http.host+'/'+desk.token+'/'
    return http


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('folder',nargs='?')
    p.add_argument('--no-browser',action='store_true')
    args=p.parse_args()
    desk=Desk(load(args.folder))
    with serve(desk) as http:
        print('Role14 D5 | Close this window or press Ctrl+C to stop.',http.url,desk.out,sep='\n',flush=True)
        if not args.no_browser:
            webbrowser.open(http.url)
        try:
            http.serve_forever()
        except KeyboardInterrupt:
            pass
