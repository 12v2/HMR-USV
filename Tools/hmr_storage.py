"""One storage contract for Unity, Python and the offline annotation workspace."""
import argparse,json,os,re
from pathlib import Path
PROJECT=Path(__file__).resolve().parents[1]
AREAS=('raw','datasets','roles','annotations','experiments','models')
ROLE_FOLDERS={'environment_search':'EnvironmentSearchDataset','target_recognition':'TargetRecognitionDataset',
              'target_tracking':'TargetTrackingDataset'}
def safe_join(root,value):
    name=str(value).replace('\\','/')
    if not name or any(not re.fullmatch(r'[a-zA-Z0-9_][a-zA-Z0-9_.-]*',p) or p.endswith('.') or
        re.fullmatch(r'(?i)(con|prn|aux|nul|com[1-9]|lpt[1-9])(\..*)?',p) for p in name.split('/')):
        raise ValueError('Invalid storage name: '+name)
    return Path(root)/name

class Storage:
    role_folders=ROLE_FOLDERS
    def __init__(self,config=None):
        chosen=config or os.getenv('HMR_USV_STORAGE') or PROJECT/'Configs/storage.json'
        self.file=Path(chosen)
        if not self.file.is_absolute():raise ValueError('Use absolute config path')
        self.cfg=c=json.loads(self.file.read_text(encoding='utf-8-sig'))
        root=Path(c['root'])
        if c.get('schemaVersion')!=1 or not root.is_absolute() or root==root.parent or '..' in root.parts:
            raise ValueError('Invalid storage configuration or root')
        self.root=root
        dirs=[]
        for key in AREAS:
            folder=safe_join(root,c[key])
            if folder.parent!=root or folder in dirs or folder.resolve().parent!=root.resolve():
                raise ValueError('Overlapping or redirected storage areas')
            setattr(self,key,folder);dirs.append(folder)
        self.default_roles=self.role_dir(c['roleVersion'])
        self.legacy_roles=safe_join(self.roles,c['legacyRoles'])
        self.review=safe_join(self.annotations,c['annotationVersion'])
        for v in ('V1','V1.2','V1.3'):self.dataset(v)
    def dataset(self,version):
        safe_join(self.datasets,version)
        return safe_join(self.datasets,self.cfg['versions'].get(version,version))
    def role_dir(self,version):
        return safe_join(self.roles,version)
    def role(self,role,version=None):
        return self.role_dir(version or self.cfg['roleVersion'])/self.role_folders[role]
    def path(self,key):
        if key in AREAS or key in ('root','review','default_roles','legacy_roles'):return getattr(self,key)
        if key.startswith('version:'):return self.dataset(key[8:])
        if key.startswith('role:'):return self.role(key[5:])
        raise ValueError('Unknown storage key '+key)
    def resolve(self,value,area=None,write=False):
        name=str(value).replace('\\','/')
        if name.startswith('@'):
            key,sep,suffix=name[1:].partition('/')
            root=self.path(key)
            out=safe_join(root,suffix)if sep else root
        elif Path(name).is_absolute():out=Path(name)
        elif area:out=safe_join(self.path(area),name)
        else:raise ValueError('Specify a storage token or absolute path')
        if '..' in out.parts:raise ValueError('Path traversal')
        if write:
            if area not in AREAS or not out.resolve().is_relative_to(self.path(area).resolve()):
                raise ValueError('Output outside configured area: '+str(out))
            if area=='datasets':
                frozen=[self.dataset(v)for v in ('V1','V1.2','V1.3')]
                if any(out.resolve().is_relative_to(p.resolve()) for p in frozen):
                    raise ValueError('Frozen dataset: choose a new version or working directory')
            if area=='roles' and any(out.resolve().is_relative_to(d.resolve()) for d in
                        (self.legacy_roles,self.roles/'Validation',self.role_dir('V1'),self.role_dir('V1.2'),self.role_dir('V1.3'))):
                raise ValueError('Frozen role archive')
        return out
    def raw_ref(self,relative):
        p=safe_join(self.raw,relative)
        if not p.resolve().is_relative_to(self.raw.resolve()):raise ValueError('Raw reference escaped')
        return p
    def dataset_root(self,folder):
        # Raw refs in V1.3 are relative to a pre-migration archive; no drive substitution.
        if folder.resolve()==self.dataset('V1.3').resolve():return self.raw
        manifest=json.loads((folder/'manifest.json').read_text(encoding='utf-8-sig'))
        return (folder/manifest['raw_root']).resolve()
    def qa_folder(self,mission):
        name=Path(mission).name
        if not name.startswith('Mission_'):raise ValueError('Expected Mission ID')
        return self.resolve('@experiments/Stage2QA/'+name,'experiments',True)
    def qa_read(self,mission,name):
        sidecar=self.qa_folder(mission)/name
        return sidecar if sidecar.is_file() else Path(mission)/name
    def archive_image(self,row,location):
        # Legacy absolute references are provenance only. Match the original Mission ID
        # in the corresponding validation archive without rewriting the JSONL record.
        folder=Path(location).resolve()
        if not folder.is_relative_to(self.roles/'Validation'):
            return (folder/row['path']).resolve()
        group=folder.relative_to(self.roles/'Validation').parts[0]
        part=Path(row['path'].replace('\\','/')).parts
        name=row['mission_id']
        if name not in part:raise ValueError('Incorrect archive identity')
        return self.raw_ref('/'.join(('Validation',group,'Raw',*part[part.index(name):])))
    def describe(self):
        return {k:str(self.path(k))for k in ('root',*AREAS,'default_roles','legacy_roles','review',*('version:'+v for v in self.cfg['versions']))}

def paths():return Storage()
def arg(area,write=False):
    return lambda value:paths().resolve(value,area,write)
if __name__=='__main__':
    cli=argparse.ArgumentParser()
    cli.add_argument('key',nargs='?')
    args=cli.parse_args();s=paths()
    print(s.path(args.key)if args.key else json.dumps(s.describe(),ensure_ascii=False,indent=2))

