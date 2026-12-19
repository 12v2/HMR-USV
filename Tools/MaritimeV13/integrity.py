"""Check an archived release against all frozen hashes. Never write to the release or sources."""
from common import *
from concurrent.futures import ThreadPoolExecutor
import argparse
from itertools import islice
def verify_sums(root,manifest):
    files=set()
    root=root.resolve(strict=True)
    def one(pair):
        digest,relative=pair
        path=root/relative
        check(len(digest)==64 and not Path(relative).is_absolute() and '..' not in Path(relative).parts,relative)
        check(path.is_file() and sha(path)==digest,relative)
        return relative
    with ThreadPoolExecutor(max_workers=4) as pool, manifest.open(encoding='utf-8-sig') as f:
        while batch:=list(islice(f,512)):
            for name in pool.map(one,(s.rstrip('\n').split('  ',1)for s in batch)):
                check(name not in files,name)
                files.add(name)
    check(files,manifest)
    return len(files)
if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('dataset',type=arg('datasets'),nargs='?',default=paths().dataset('V1.3'))
    p.add_argument('--raw',type=arg('raw'))
    p.add_argument('--include-raw',action='store_true')
    a=p.parse_args()
    root=a.dataset
    result={}
    for name,folder in [('dataset',root),('tools',HOME)]:
        sums=folder/'SHA256SUMS'
        if sums.is_file():result[name]=verify_sums(folder,sums)
    check('dataset' in result or a.include_raw,'no release checksum list')
    if a.include_raw:
        m=read(root/'manifest.json')
        inv=root/'Quality/sources.sha256'
        check(sha(inv)==m['source_snapshot'],'source snapshot mismatch')
        result['raw_and_indexes']=verify_sums(a.raw or paths().dataset_root(root),inv)
    print(pack(result))

