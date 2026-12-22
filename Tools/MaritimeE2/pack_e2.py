"""Offline converter. Work on GLB copies. The moored yacht uses only furled sails."""
from pathlib import Path
import sys, json, subprocess, shutil, argparse
tool = Path(__file__).resolve().parent
sys.path.insert(0, str(tool.parent/'MaritimeE1'))
from pack import sha, pack

bindings = {'speedboat': ('SpeedBoat','speedboat'), 'sailing-yacht': ('Yacht','sailing_yacht'),
            'warehouse': ('warehouse',''), 'container-stack-20-ft-three-high': ('yard_b',''),
            'container-stack-40-ft-two-high': ('yard_a','')}

def build(src,decoder,dest):
    pins = json.loads((tool/'sources.json').read_bytes())
    glbs = [src/(stem+'.glb') for stem in bindings]
    for f in glbs:
        if sha(f)!=pins[f.stem]['sha256'] or f.stat().st_size!=pins[f.stem]['bytes']:
            raise ValueError('input digest or length '+f.name)
    subprocess.run([shutil.which('node'),tool.parent/'MaritimeE1/decode.cjs',decoder,*glbs],check=True)
    out=dest/'Assets/Resources/Maritime/E2'
    out.mkdir(parents=True,exist_ok=True)
    entries=[]
    for f in glbs:
        skip=('mainsail_set','genoa_set') if f.stem=='sailing-yacht' else ()
        binding=(*bindings[f.stem],pins[f.stem]['version'])
        entry=pack(f,out/(f.stem+'.bytes'),binding=binding,series='E2',skip_nodes=skip)
        entry['omitted_nodes']=list(skip)
        entries.append(entry)
    catalog=dest/'ExternalAssets/LICENSES/MaritimeE2/sources.json'
    catalog.parent.mkdir(parents=True,exist_ok=True)
    catalog.write_text(json.dumps(dict(license_url='https://creativecommons.org/publicdomain/zero/1.0/',
                                      assets=entries),indent=2)+'\n',encoding='utf-8')
    cfg=dest/'Configs/role14_e2.json'
    if cfg.is_file():
        data=json.loads(cfg.read_bytes())
        data['assets']=entries
        cfg.write_text(json.dumps(data,indent=2)+'\n',encoding='utf-8')

if __name__=='__main__':
    p=argparse.ArgumentParser()
    for name in ('sources','decoder','destination'):
        p.add_argument(name,type=Path)
    a=p.parse_args()
    build(a.sources,a.decoder,a.destination)
