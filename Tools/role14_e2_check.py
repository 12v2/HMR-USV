"""Audit one S02 E2 capture. Only a new experiments JSON is written."""
import argparse
import math
from collections import Counter, defaultdict
from itertools import combinations, zip_longest
from statistics import median

from hmr_storage import arg
from role14_access import check, lines, ns, read, trusted_file
from role14_build import write
from role14_e1_check import audit
from role14_review import RULES


def density(folder, result, targets, added):
    """Use D1/D2 geometry gates. Count an exposure once per camera and target."""
    water = {(w['usv_id'], w['frame_id'], w['target_id']): w
             for w in lines(trusted_file(folder,'TargetAnnotations/visibility_audit.jsonl'))}
    frames = defaultdict(dict)
    coverage = defaultdict(Counter)
    views = Counter()
    for x in lines(trusted_file(folder,'TargetAnnotations/instances.jsonl')):
        u, i, t = x['usv_id'], x['frame_id'], x['target_id']
        w = water.pop((u,i,t))
        check(t in targets and x['instance_id']==targets[t]['instance_id'], 'cross-camera identity')
        tick = x['simulation_tick']
        frame = frames[u].setdefault(i,dict(frame_id=i,simulation_tick=tick,image_ref=x['image_ref'],
                                            ids=set(),visible_ids=[],candidate_ids=[]))
        check(frame['simulation_tick']==tick and t not in frame['ids'], 'duplicate or mistimed label')
        frame['ids'].add(t)
        if not x['target_visible']:
            continue
        frame['visible_ids'].append(t)
        views[tick,t] += 1
        left,top,right,bottom = x['bbox_xyxy']
        if (not x['truncated'] and w['method']=='target_water_scene' and not w['disagreement_pixels']
                and 0 <= w['additional_occlusion'] <= RULES['max_clear_occlusion']
                and x['visible_pixels'] >= RULES['clear_pixels']
                and min(right-left,bottom-top) >= RULES['min_side']):
            frame['candidate_ids'].append(t)
            coverage[u][t] += 1
    check(not water and frames.keys()==result['boats'].keys(), 'incomplete camera coverage')
    cameras = {}
    for u, boat in result['boats'].items():
        history = frames[u]
        check(set(history)==set(range(1,boat['counts']['rgb']+1)), 'missing exposure')
        for frame in history.values():
            check(frame.pop('ids')==targets.keys(), 'incomplete target set')
        counts = [len(f['visible_ids']) for f in history.values()]
        peak = max(history.values(), key=lambda f:(len(f['visible_ids']),len(f['candidate_ids']),-f['frame_id']))
        cameras[u] = dict(visible_p50=median(counts), visible_max=max(counts), peak=peak,
                          candidate_target_frames=sum(coverage[u].values()),
                          frames_with_candidate=sum(bool(f['candidate_ids']) for f in history.values()),
                          candidates_by_target={t:coverage[u][t] for t in targets})
    new = {}
    for t in added:
        per = {u:b['targets'][t]['visible_frames'] for u,b in result['boats'].items()}
        new[t] = dict(visible_frames_by_camera=per, visible_observers=sum(n>0 for n in per.values()),
                      candidate_target_frames=sum(coverage[u][t] for u in cameras))
    return dict(cameras=cameras, added_visibility=new,
                unseen_added=[t for t,x in new.items() if not x['visible_observers']],
                multiview_target_ticks=dict(two_only=sum(n==2 for n in views.values()),
                                            three=sum(n==3 for n in views.values())),
                candidate_rule=dict(min_pixels=RULES['clear_pixels'],min_side=RULES['min_side'],
                                    max_additional_occlusion=RULES['max_clear_occlusion'],
                                    untruncated=True, human_verified=False))


def sweep(start, end):
    """Minimum center separation for a linear relative-motion segment in the XZ plane."""
    delta = end-start
    squared = delta.real**2+delta.imag**2
    fraction = min(1,max(0,-(start.conjugate()*delta).real/squared)) if squared else 0
    return abs(start+fraction*delta)


def traffic(folder, result, report, targets, added):
    plan = read(trusted_file(folder,'planner_statistics.json'))
    check(plan['mission_id']==folder.name and plan['scenario_id']==result['scenario_id'], 'planner origin')
    radius = {b['usv_id']:b['hull']['radius'] for b in plan['boats']}
    check(radius.keys()==result['boats'].keys(), 'planner hull set')
    limits = dict(traffic=0.25, usv=read(trusted_file(folder,'dynamic_config.json'))['rules']['buffer'])
    ids = sorted(radius)
    pairs = [(i,j,'traffic') for i,j in combinations(targets,2)]
    pairs.extend((i,j,'usv') for i in targets for j in ids)
    channels = ['DynamicObstacleGroundTruth/records.jsonl']+[u+'/GroundTruth/motion.jsonl' for u in ids]
    streams = [lines(trusted_file(folder, name)) for name in channels]
    prev, minimum, breaches, halted = {}, {}, {}, {}
    hz, epoch = report['simulationHz'], ns(report['epochUtc'])
    count = 0
    for tick, batch in enumerate(zip_longest(*streams)):
        check(all(row and row['mission_id']==folder.name and row['scenario_id']==result['scenario_id']
                  and row['simulation_tick']==tick and ns(row['timestamp_utc'])==epoch+tick*10**9//hz
                  for row in batch), 'incomplete or misaligned truth stream')
        rows = batch[0]['data']
        check(len(rows)==len(targets) and {r['object_id'] for r in rows}==targets.keys(), 'traffic ID set')
        pos = {}
        for r in rows:
            t, state = r['object_id'], r['state']
            check(state['simulation_tick']==tick and r['physical_instance_id']==targets[t]['instance_id']
                  and r['visual_asset']==targets[t]['asset'] and r['obstacle_type']==targets[t]['simulator_type'],
                  'traffic identity drift')
            size = math.hypot(r['physical_length'],r['physical_width'])/2
            check(radius.setdefault(t,size)==size and size>0, 'changed hull')
            p = state['position']
            pos[t] = complex(p['x'],p['y'])  # MovingPose.Flat maps Unity z to Vector2.y.
            if r['simulator_halt']:
                halted.setdefault(t,tick)
        for u, row in zip(ids,batch[1:]):
            check(row['usv_id']==u and row['state']['tick']==tick, 'platform truth mismatch')
            p = row['state']['position']
            pos[u] = complex(p['x'],p['z'])
        for i,j,kind in pairs:
            end = pos[i]-pos[j]
            gap = sweep(prev[i]-prev[j],end) if prev else abs(end)
            gap -= radius[i]+radius[j]
            check(math.isfinite(gap), 'invalid displacement')
            groups = [kind]
            if i in added or j in added:
                groups.append('added_'+kind)
            for key in groups:
                if key not in minimum or gap<minimum[key]['clearance_m']:
                    minimum[key] = dict(pair=[i,j],end_tick=tick,clearance_m=gap,buffer_m=limits[kind])
            if gap<=limits[kind]:
                breaches.setdefault(i+'/'+j,tick)
        prev = pos
        count += 1
    check(count==round(result['elapsed_seconds']*hz)>0, 'wrong motion tick count')
    return dict(ticks=count,hz=hz,first_halt_tick=halted,added_halted=[t for t in added if t in halted],
                minimum=minimum,first_buffer_breach_tick=breaches,
                scope='Traffic vs traffic and traffic vs USV only. Linear interpolation between recorded '
                      'XZ samples, circumscribed disks, no exact mesh contact or shoreline test.')


def audit_e2(folder,before=None):
    result = audit(folder,before,e2=True)
    report = read(trusted_file(folder,'mission_report.json'))
    dynamic = read(trusted_file(folder,'dynamic_report.json'))
    targets = result['boats']['USV_01']['targets']
    n = len(targets)
    check(result['scenario_id']=='S02' and dynamic['mission_id']==folder.name and
          10<=n<=12 and n==dynamic['traffic_count']==report['targets'], 'E2 traffic count')
    check({f'DYN_{i:02}' for i in range(1,n+1)}==targets.keys() and
          len({x['instance_id'] for x in targets.values() if x['instance_id']})==n, 'nonunique identity')
    expected = n*result['totals']['rgb']
    check(result['totals']['annotations']==expected,'expected one label per target per exposure')
    added = [f'DYN_{i:02}' for i in range(7,n+1)]  # E2 appends to the six E1 traffic slots.
    info = density(folder,result,targets,added)
    safety = traffic(folder,result,report,targets,added)
    result['e2'] = dict(**info,traffic=safety,target_count=n,expected_annotations=expected,
                        added_ids=added,independent_instance_ids=True,
                        halted_ids=sorted(safety['first_halt_tick']))
    result['passed'] = result['passed'] and not safety['first_buffer_breach_tick'] and not safety['added_halted']
    return result


if __name__=='__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('mission',type=arg('raw'))
    cli.add_argument('--before',type=arg('raw'))
    cli.add_argument('--out',type=arg('experiments',True),required=True)
    args = cli.parse_args()
    check(args.out.suffix.lower()=='.json' and not args.out.exists(), 'choose a new experiments JSON')
    result = audit_e2(args.mission,args.before)
    write(args.out,result)
    print(args.out,result['totals'],'unseen added',result['e2']['unseen_added'],'passed',result['passed'])
    raise SystemExit(0 if result['passed'] else 1)
