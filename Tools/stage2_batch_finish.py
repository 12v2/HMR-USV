import json
from pathlib import Path
from hmr_storage import paths
from stage2_qa import validate,read
from stage2_index import publish
from research_data import ROLES

def finish(work,job):
    text=(work/'unity.log').read_text(errors='replace')
    runs=[line.split('HMR-USV SMOKE PASS: ',1)[1].strip() for line in text.splitlines() if 'HMR-USV SMOKE PASS: ' in line]
    if not runs:raise RuntimeError('Missing completed mission path')
    m=Path(runs[-1])
    if not (m/'GroundTruth/visibility.csv').exists():return
    if job.get("benchmark_capture"):
        # The formal publisher reviews each role in a separate tree. Keep Raw immutable.
        return dict(mission=m.name, qa="recorded", experiment=read(m/"research.json"))
    try:
        metrics=validate(m,job.get('approve_after_qa',False))
    except (ValueError,OSError,KeyError) as exc:
        result=dict(mission=m.name,metrics=None,qa=read(paths().qa_read(m,'quality_review.json'))['status'],split='excluded',reason=str(exc),experiment=read(m/'research.json'))
        (work/'batch_result.json').write_text(json.dumps(result,indent=2))
        return result
    dest=paths().resolve(job.get('derivedRoot','@roles/Batches/Stage2'),'roles',True)
    index=publish(m.parent,dest,ROLES)
    result=dict(mission=m.name,metrics=metrics,qa=read(paths().qa_read(m,'quality_review.json'))['status'],
                split=index.get(m.name,{}).get('split','pending_approval'),experiment=read(m/'research.json'))
    (work/'batch_result.json').write_text(json.dumps(result,indent=2))
    return result
