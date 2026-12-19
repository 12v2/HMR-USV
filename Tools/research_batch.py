"""Run serial isolated mission configs on a closed Unity project or validation copy."""
from pathlib import Path
import json
import subprocess
import sys
import uuid
from hmr_storage import Storage
def run(editor,project,plan):
    project=Path(project).resolve()
    store=Storage()
    if store.file.resolve() != (project/'Configs/storage.json').resolve() and not __import__('os').getenv('HMR_USV_STORAGE'):
        raise ValueError('Use the target project batch runner or explicitly select HMR_USV_STORAGE')
    batch=uuid.uuid4().hex
    jobs=json.loads(Path(plan).read_text(encoding="utf-8-sig"))
    results=[]
    from stage2_batch_finish import finish
    for job in jobs:
        work=store.experiments/"Batches"/batch/("batch-"+uuid.uuid4().hex)
        work.mkdir(parents=True)
        args=[editor,"-batchmode","-projectPath",str(project),"-executeMethod","HmrUsv.MainOceanEditor.RunSmoke","-logFile",str(work/"unity.log")]
        for name,switch in (("mission","-hmrMission"),("research","-hmrResearch")):
            profile=job.get(name+"Profile",name)
            base=json.loads((project/"Configs"/(profile+".json")).read_text(encoding="utf-8-sig"))
            base.update(job.get(name,{}))
            if name=="mission":
                base["collectionRoot"]=str(store.resolve(base["collectionRoot"],"raw",True))
            path=work/(name+".json")
            path.write_text(json.dumps(base),encoding="utf-8")
            args.extend([switch,str(path)])
        job['derivedRoot']=str(store.resolve(job.get('derivedRoot','@roles/Batches/Stage2'),'roles',True)/batch)
        subprocess.run(args,check=True,timeout=job.get("timeout",600))
        result=finish(work,job)
        if result: results.append(result)
    if results:
        out=store.experiments/"Batches"/batch/"batch-report.json"
        out.write_text(json.dumps(results,indent=2))
        print(out)
if __name__=="__main__": run(*sys.argv[1:])
