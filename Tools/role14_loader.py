"""Public API. The default iterator yields reviewed input projections, never entire records."""
from role14_access import *
from role14_build import prevent_overlap

class Release:
    def __init__(self,root):
        self.p=Path(root).absolute()
        self.manifest=read(self.p/'manifest.json')
        self.groups=read(self.p/'split_registry.json')
        check(self.groups==self.manifest['groups'] and self.manifest['policy_digest'] in (sha(POLICY),sha(PORT_INITIAL),sha(LEGACY)),'registry/policy mismatch')
        prevent_overlap(self.groups)
        self.splits={mid:g['split'] for g in self.groups for mid in g['missions']}
        self.archives={}
    def archive(self,mid):
        if mid not in self.archives:
            a=Archive(safe_join(paths().raw,self.manifest['missions'][mid]['raw_path']))
            check(mid==a.mid,'archive mismatch')
            self.archives[mid]=a
        return self.archives[mid]
    def checked(self,ds,split,preview=False):
        check(ds in ('S','R','T','Mixed') and split in ('train','val','test','ood_test'),'dataset')
        check(ds!='Mixed' or split=='train','Mixed is train only')
        seen=set()
        for row in lines(trusted_file(self.p,f'Dataset_{ds}/{split}.jsonl')):
            if ds=='Mixed':
                ref=row
                check(ref['source_dataset'] in ('Dataset_S','Dataset_R','Dataset_T') and ref['split']=='train','mixed source')
                with trusted_file(self.p,ref['source_dataset']+'/train.jsonl').open('rb') as f:
                    f.seek(ref['offset']);row=json.loads(f.readline())
                check(row['sample_id']==ref['sample_id'] and row['mission_id']==ref['source_mission'] and row['role_id']==ref['role_id'] and
                      row['task_type']==ref['task_type'] and 'Dataset_'+DS[row['role_id']]==ref['source_dataset'],'mixed reference')
            d=DS[row['role_id']];mid=row['mission_id'];sid=row['sample_id']
            check(ds in (d,'Mixed') and row['split']==self.splits[mid]==split and sid not in seen,'wrong dataset, duplicate or split')
            check(preview or self.manifest['missions'][mid]['review'][d]['benchmark_approved'] is True,'preview only')
            seen.add(sid)
            a=self.archive(mid)
            authorize(row,a)
            check('instance_id' not in row['supervision']['labels'],'deployment row must not carry instance_id')
            check(sid==sha([mid,row['usv_id'],row['task_type'],row['provenance']['source_frame_ids'],'deployment',None]),'sample identity')
            yield row,a

def load_role_dataset(root,ds,split='train',*,preview=False):
    for row,a in Release(root).checked(ds,split,preview):
        yield get_inference_input(row,a)
def load_search_dataset(root,**opt):return load_role_dataset(root,'S',**opt)
def load_recognition_dataset(root,**opt):return load_role_dataset(root,'R',**opt)
def load_tracking_dataset(root,**opt):return load_role_dataset(root,'T',**opt)
def load_mixed_dataset(root,**opt):return load_role_dataset(root,'Mixed',**opt)
def oracle_crop(row,root):
    check(row['protocol_id']=='oracle_crop' and DS[row['role_id']]=='R','Oracle only')
    return trusted_file(Path(root).absolute(),row['supervision']['labels']['target_crop_ref']).read_bytes()

