"""Offline D4 event annotation. Nothing written here is a deployment input."""
import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path

from role14_d3 import (DS, RULES, VERSION, check, check_source, digest, encode, lines,
                       ns, paths, read, safe_join, sha, trusted_file)
from role14_d4_view import render

EDITION = 'D4-01'
OBS = 'DynamicObstacleObservations/records.jsonl'
GT = 'DynamicObstacleGroundTruth/records.jsonl'
EPS = 0.0001  # serialization tolerance, not a nearest-target gate
DISC = 'CANDIDATE_DISCOVERED'
REQ = 'RECOGNITION_REQUEST'
RESP = 'RECOGNITION_RESPONSE'
PASS = 'HANDOFF_REQUEST'
TRACK = 'TRACKING_REQUEST'
ACK = 'HANDOFF_ACK'


def matching_contact(observations, cue, tick):
    """Only a unique, arrived copy of the logged local measurement is usable."""
    matches = set()
    for logged, o in observations:
        if (o['peer'] or not 0 <= cue['sample'] == o['observation_tick'] <=
                o['arrival_tick'] <= logged <= tick):
            continue
        values = [o['position']['x'], o['position']['y'], o['velocity']['x'], o['velocity']['y']]
        if all(abs(a - cue[k]) <= EPS for a, k in zip(values, ('x', 'z', 'vx', 'vz'))):
            matches.add(o['obstacle_id'])
    if len(matches) != 1:
        return None, 'ambiguous' if matches else 'unmatched'
    return matches.pop(), 'exact_local_observation'


def contact_index(a):
    obs = defaultdict(list)
    truth = {}
    for name in [OBS, GT]:
        for r in lines(trusted_file(a.p, name)):
            t = r['simulation_tick']
            check(r['mission_id'] == a.mid and r['scenario_id'] == a.sc and
                  ns(r['timestamp_utc']) == a.clock(t) and r['sensor_id'] == name.split('/')[0],
                  'sensor origin or time mismatch')
            if name == OBS:
                for o in r['data']:
                    obs[r['usv_id'], o['observation_tick']].append((t, o))
            else:
                check(t not in truth, 'duplicate truth tick')
                truth[t] = {o['object_id']: o['physical_instance_id'] for o in r['data']}
                check(len(truth[t]) == len(r['data']) == len(set(truth[t].values())), 'nonunique identity')
    return obs, truth


def source(folder):
    storage = paths()
    root = Path(folder).resolve(strict=True)
    meta = read(trusted_file(root, 'manifest.json'))
    check(meta['version'] == VERSION and meta['split'] == 'unassigned' and meta['rules'] == RULES
          and not meta['approved_for_training'] and root.parent.parent == (storage.roles/'Role14').resolve(),
          'expected D3 preview')
    src = safe_join(storage.datasets, meta['derived_path'])
    check(digest(trusted_file(src, 'manifest.json')) == meta['source_digest'], 'different source edition')
    src, a, seq = check_source(src, storage)
    check(a.mid == meta['mission_id'] == root.name and a.sc == meta['scenario_id'] and
          a.p == safe_join(storage.raw, meta['raw_path']), 'mission mismatch')
    multi = trusted_file(src, 'multiview.jsonl')
    check(digest(multi) == read(src/'manifest.json')['checksum'][multi.name], 'changed multiview')
    links = defaultdict(list)
    for role in 'SRT':
        f = trusted_file(root, f'Dataset_{role}/samples.jsonl')
        check(digest(f) == meta['sha256'][role], 'D3 samples changed')
        for s in lines(f):
            u = s['usv_id']
            v = s['provenance']
            rgb = seq[u][v['source_frame_ids'][-1]-1]
            check(s['mission_id'] == a.mid and s['role_id'] == a.mapping[u] and DS[a.mapping[u]] == role
                  and rgb['frame_uid'] == v['frame_uids'][-1] and ns(rgb['timestamp_utc']) ==
                  s['decision_timestamp_ns'], 'D3 frame link')
            links[rgb['frame_uid']].append(s['sample_id'])
    return storage, root, src, a, seq, links


def index_frames(a, seq, links, truth):
    out = {}
    identities = {}
    for u, frames in seq.items():
        for f in frames:
            tick = f['simulation_tick']
            uid = f['frame_uid']
            check(uid not in out and ns(f['timestamp_utc']) == a.clock(tick), 'duplicate frame or clock')
            row = {k: f[k] for k in ('frame_uid','usv_id','role_id','frame_id','simulation_tick',
                                      'timestamp_utc','sensor_id','image_ref','event_ids')}
            row.update(d3_endpoint_samples=links[uid], targets={},
                       size=[int(f['calibration'][k]) for k in ('width','height')])
            for target, l in f['labels'].items():
                ident = l['instance_id']
                check(target == l['target_id'] and identities.setdefault(target, ident) ==
                      truth[tick][target] == ident, 'target changed identity')
                row['targets'][target] = {k: l[k] for k in ('instance_id','state','target_visible',
                    'visible_pixels','bbox_xyxy','mask_ref','truncated','object_occlusion_ratio','review_key')}
            out[uid] = row
    return out


def journal(a, seq, obs, truth):
    events = {}
    for u in sorted(seq):
        for e in lines(trusted_file(a.p, u+'/TaskEvents.jsonl')):
            i, t, k = e['frame_id'], e['simulation_tick'], e['measurement_tick']
            f = seq[u][i-1]
            check(e['mission_id'] == a.mid and e['usv_id'] == u and e['scenario_id'] == a.sc and
                  e['role_id'] == a.mapping[u] and e['timestamp_ns'] == a.clock(t) and
                  1 <= i and f['simulation_tick'] == e['rgb_tick'] <= t and
                  (i == len(seq[u]) or seq[u][i]['simulation_tick'] > t) and (u,t) not in events,
                  'invalid event, duplicate or future RGB')
            row = {key: e[key] for key in ('usv_id','role_id','event_id','event_type','correlation_id',
                'simulation_tick','measurement_tick','rgb_tick','timestamp_ns','frame_id','local_track_id',
                'track_phase','source_type','parent_event_id')}
            target, status = None, 'no_measurement'
            if k >= 0:
                check(k == e['observation']['sample'] <= t, 'future observation')
                target, status = matching_contact(obs[u,k], e['observation'], t)
            instance = truth[k][target] if target else None
            label = f['labels'].get(target)
            if label:
                check(label['instance_id'] == instance, 'local measurement identity mismatch')
            row.update(frame_uid=f['frame_uid'], target_id=target, instance_id=instance,
                       association=status, rgb_visible=label['target_visible'] if label else None)
            events[u,t] = row
    return events


def packets(a, events, obs, truth):
    groups = defaultdict(list)
    for key,m in sorted(a.tasks.items(), key=lambda it:(it[1]['send_tick'],it[0])):
        d = a.receipts.get(key)
        u,t = m['sender'],m['send_tick']
        q = json.loads(m['payload'])
        e = events[u,t]
        check(e['correlation_id'] == m['correlation_id'] and e['frame_id'] == m['frame_id'],
              'message owner mismatch')
        target, status = matching_contact(obs[u,q['sample']], q, t)
        if target and (e['target_id'] != target or e['measurement_tick'] != q['sample']):
            target, status = None, 'not_current_local_evidence'
        r = {k:m[k] for k in ('message_id','parent_message_id','correlation_id','message_type',
             'sender','recipient','send_tick','creation_timestamp_ns','expiry_timestamp_ns','frame_id')}
        r.update(event_id=e['event_id'], frame_uid=e['frame_uid'], local_track_id=e['local_track_id'],
                 result=q['result'], measurement_tick=q['sample'], association=status, target_id=target,
                 instance_id=truth[q['sample']][target] if target else None,
                 receive_timestamp_ns=d['receive_timestamp_ns'] if d else None,
                 available_timestamp_ns=d['available_timestamp_ns'] if d else None,
                 available_tick=d['simulation_tick'] if d else None)
        groups[m['correlation_id']].append(r)
    return groups


def verdict(stages, chain):
    """Require an actual causal path. A receipt is not a classification."""
    if not all(k in stages for k in (DISC, REQ, RESP, PASS, TRACK, ACK)):
        return 'incomplete'
    s, q, r, h, tr, ack = (stages[k] for k in (DISC,REQ,RESP,PASS,TRACK,ACK))
    if (s['message_id'] != chain or any(x['available_tick'] is None for x in (q,r,h,tr,ack))
            or not (q['parent_message_id'] == s['message_id'] and r['parent_message_id'] == q['message_id']
                    and h['parent_message_id'] == r['message_id'] and tr['parent_message_id'] == h['message_id']
                    and ack['parent_message_id'] == h['message_id'])
            or not (q['available_tick'] <= r['send_tick'] <= h['send_tick'] <= h['available_tick']
                    <= ack['send_tick'] < ack['available_tick'])
            or not (h['send_tick'] <= ack['measurement_tick'] <= ack['send_tick'])
            or r['result'] != 'moving_contact_type_unknown' or ack['result'] != 'local_measurement'):
        return 'incomplete'
    ids = {x['instance_id'] for x in (s,q,r,h,tr,ack)}
    if None in ids:
        return 'unresolved_identity'
    return 'same_instance' if len(ids) == 1 else 'identity_conflict'


def chains(groups, events, frames):
    by_id = {e['event_id']:e for e in events.values()}
    active = {'RECEIVE_REQUEST','APPROACH_CANDIDATE','CHANGE_VIEWPOINT','OBSERVE_TARGET'}
    for cid, msgs in groups.items():
        by_kind = defaultdict(list)
        for m in msgs:
            by_kind[m['message_type']].append(m)
        one = {k:v[0] for k,v in by_kind.items() if len(v) == 1}
        q, r, ack = (one.get(k) for k in (REQ,RESP,ACK))
        state = verdict(one, cid)
        evidence = [e for e in events.values() if e['correlation_id'] == cid]
        context = None
        if any(len(by_kind[k]) > 1 for k in (DISC,REQ,RESP,PASS,TRACK,ACK)):
            outcome = 'multiple_attempts_review'
        elif not q or q['available_tick'] is None:
            outcome = 'request_unconfirmed'
        elif not r:
            receiver = [e for e in events.values() if e['usv_id'] == q['recipient']]
            before = [e for e in receiver if e['simulation_tick'] < q['available_tick']]
            context = before[-1] if before else None
            if receiver and receiver[-1]['correlation_id'] == cid and receiver[-1]['event_type'] in active:
                outcome = 'active_at_end'
            elif (not any(e['correlation_id'] == cid for e in receiver) and context
                  and context['event_type'] in active and context['correlation_id'] != cid):
                outcome = 'other_job_active_no_reply'
            else:
                outcome = 'no_reply'
        elif r['result'] == 'insufficient_evidence':
            outcome = 'abstained'
        elif 'HANDOFF_FAILED' in by_kind:
            outcome = 'handoff_failed'
        elif state == 'incomplete':
            outcome = 'protocol_incomplete'
        else:
            outcome = state
        track = [e for e in evidence if e['track_phase'] in ('measured','reacquired')]
        mode = None
        if ack:
            e = by_id[ack['event_id']]
            prev = [v for v in events.values() if v['usv_id'] == ack['sender'] and
                    v['simulation_tick'] < ack['send_tick'] and v['local_track_id']]
            mode = ('continued_local_track' if prev and e['local_track_id'] == prev[-1]['local_track_id']
                    else 'acquired' if e['event_type'] == 'ACQUIRE_TARGET' else 'review')
        anchors = [one[k] for k in (DISC,RESP,ACK) if k in one]
        visible = [bool(m['target_id'] and frames[m['frame_uid']]['targets'].get(
                   m['target_id'],{}).get('target_visible')) for m in anchors]
        yield dict(correlation_id=cid, outcome=outcome, identity_check=state,
                   classification_result=r['result'] if r else None, tracking_entry=mode,
                   receiver_prior_event=context['event_id'] if context else None,
                   receiver_prior_chain=context['correlation_id'] if context else None,
                   message_ids=[m['message_id'] for m in msgs], event_ids=[e['event_id'] for e in evidence],
                   anchor_messages=[m['message_id'] for m in anchors], anchor_visibility=visible,
                   anchor_rgb_all_visible=len(visible)==3 and all(visible),
                   measured_track_events=len(track), track_unresolved=sum(not x['instance_id'] for x in track),
                   track_conflicts=sum(x['instance_id'] is not None and x['instance_id'] != ack['instance_id']
                                       for x in track) if ack and ack['instance_id'] else None,
                   first_report_tick=one[DISC]['send_tick'] if DISC in one else None,
                   acknowledgement_available_tick=ack['available_tick'] if ack else None)

def gaps(seq):
    """Bounded invisible runs only count as a return if visible on both sides."""
    for u, fs in seq.items():
        for target in sorted(fs[0]['labels']):
            start = None
            for i in range(len(fs)+1):
                if i < len(fs) and not fs[i]['labels'][target]['target_visible']:
                    if start is None:
                        start = i
                    continue
                if start is None:
                    continue
                missing = fs[start:i]
                states = Counter(f['labels'][target]['state'] for f in missing)
                cause = ('full_occlusion' if set(states)=={'full'} else 'no_projection'
                         if set(states)=={'no_projection'} else 'mixed_or_unresolved')
                kind = ('never_visible' if not start and i==len(fs) else 'initial_absence' if not start
                        else 'open_at_end' if i==len(fs) else 'reappearance')
                yield dict(gap_id=sha([fs[start]['frame_uid'],target]), target_id=target,
                    instance_id=fs[start]['labels'][target]['instance_id'], usv_id=u, role_id=fs[start]['role_id'],
                    kind=kind, cause=cause, state_counts=states, first_missing_tick=fs[start]['simulation_tick'],
                    before_uid=fs[start-1]['frame_uid'] if start else None,
                    missing_uids=[f['frame_uid'] for f in missing],
                    after_uid=fs[i]['frame_uid'] if i<len(fs) else None)
                start = None


def multiview(src, frames):
    seen = set()
    for m in lines(src/'multiview.jsonl'):
        target,t = m['target_id'], m['simulation_tick']
        refs = [f['frame_uid'] for f in m['frame_refs']]
        rows = [frames[x] for x in refs]
        ids = {f['targets'][target]['instance_id'] for f in rows}
        check(len(ids)==1 and len({f['usv_id'] for f in rows})==len(refs)>=2 and
              all(f['simulation_tick']==t and f['targets'][target]['target_visible'] for f in rows)
              and (target,t) not in seen, 'invalid simultaneous evidence')
        seen.add((target,t))
        yield dict(event_id=m['event_id'], target_id=target, instance_id=ids.pop(), simulation_tick=t,
                   frame_uids=refs, max_angle_deg=m['max_angle_deg'])
    expected=Counter((o,f['simulation_tick']) for f in frames.values()
                     for o,l in f['targets'].items() if l['target_visible'])
    check(seen=={k for k,v in expected.items() if v>=2}, 'missing multiview groups')


def derive(folder):
    storage, root, src, a, seq, links = source(folder)
    obs, truth = contact_index(a)
    frames = index_frames(a, seq, links, truth)
    events = journal(a, seq, obs, truth)
    grouped = packets(a, events, obs, truth)
    data = dict(frames=list(frames.values()), task_events=list(events.values()),
                messages=[m for ms in grouped.values() for m in ms],
                chains=list(chains(grouped, events, frames)), gaps=list(gaps(seq)),
                multiview=list(multiview(src, frames)))
    check(len(data['messages']) == len(a.tasks) and all(not e['correlation_id'] or
          e['correlation_id'] in grouped for e in events.values()), 'unlinked tasks')
    logged_returns = Counter((x['usv_id'],x['target_id'],x['start_frame_id'],x['missing_frames'])
                         for x in lines(src/'events.jsonl') if x['event_type'].startswith('return_after_'))
    actual = Counter((x['usv_id'],x['target_id'],frames[x['after_uid']]['frame_id'],len(x['missing_uids']))
                     for x in data['gaps'] if x['kind']=='reappearance')
    check(actual == logged_returns, 'reappearance disagreement with D1/D2')
    check(len(links)==len(frames) and len(frames)==sum(len(s) for s in seq.values()), 'frame references')
    stats = dict(counts={k:len(v) for k,v in data.items()},
                 d3_links=sum(map(len,links.values())), sent=Counter(m['message_type'] for m in data['messages']),
                 delivered=sum(m['available_tick'] is not None for m in data['messages']),
                 outcomes=Counter(x['outcome'] for x in data['chains']),
                 classification=Counter(x['classification_result'] or 'no_reply' for x in data['chains']),
                 track_entry=Counter(x['tracking_entry'] for x in data['chains'] if x['tracking_entry']),
                 track_conflicts=sum(x['track_conflicts'] or 0 for x in data['chains']),
                 measured=sum(x['measured_track_events'] for x in data['chains']),
                 unlinked_track=sum(x['track_unresolved'] for x in data['chains']),
                 views=Counter(str(len(x['frame_uids'])) for x in data['multiview']),
                 gap_types=Counter(x['kind'] for x in data['gaps']),
                 returns=Counter(x['cause'] for x in data['gaps'] if x['kind']=='reappearance'))
    raw = [OBS,GT]+[u+'/'+s for u in seq for s in ('TaskEvents.jsonl','Communication/messages.jsonl')]
    meta = dict(version='Role14-D4.1', mission_id=a.mid, scenario_id=a.sc, clock_hz=a.hz,
        split='unassigned', allowed_for_inference=False, approved_for_training=False,
        annotation_status='automatic_pending_review',human_verified=False, stats=stats,
        roles=a.mapping, match_tolerance=EPS, raw_path=a.p.relative_to(storage.raw).as_posix(),
        d3_path=root.relative_to(storage.roles).as_posix(), derived_path=src.relative_to(storage.datasets).as_posix(),
        source_sha256=dict(d3=digest(root/'manifest.json'), d1d2=digest(src/'manifest.json'),
                           raw={n:digest(a.p/n) for n in raw}),
        generator_sha256={f:digest(Path(__file__).with_name(f)) for f in ('role14_d4.py','role14_d4_view.py')})
    return storage, meta, data


def build(folder, edition=EDITION):
    storage, meta, data = derive(folder)
    check('/' not in edition and '\\' not in edition and edition.startswith('D4-'), 'bad edition')
    suffix='Role14/'+edition+'/'+meta['mission_id']
    dest, report = [safe_join(r,suffix) for r in (storage.roles,storage.experiments)]
    for path in (dest,report):
        check(path.resolve()==path and not path.exists(), 'choose a new edition: '+str(path))
    html = render(meta,data,storage.raw,report)
    dest.mkdir(parents=True,exist_ok=False)
    report.mkdir(parents=True,exist_ok=False)
    common={k:meta[k] for k in ('mission_id','scenario_id','annotation_status','allowed_for_inference')}
    hashes={}
    for key,rows in data.items():
        out=dest/(key+'.jsonl')
        with out.open('x',encoding='utf8',newline='\n') as fp:
            for row in rows:
                fp.write(encode({**row,**common})+'\n')
        check(list(lines(out))==[{**r,**common} for r in rows], 'round-trip failed')
        hashes[out.name]=digest(out)
    meta.update(edition=edition,sha256=hashes)
    with (dest/'manifest.json').open('x',encoding='utf8') as fp:
        json.dump(meta,fp,ensure_ascii=False,indent=2)
    with (report/'index.html').open('x',encoding='utf8') as fp:
        fp.write(html)
    with (report/'validation.json').open('x',encoding='utf8') as fp:
        json.dump(dict(stats=meta['stats'], index_sha256=digest(report/'index.html'),
                       manifest_sha256=digest(dest/'manifest.json'), jsonl_roundtrip=True,
                       reappearance_crosscheck=True, data_sha256=hashes),fp,indent=2)
    print(dest,report,encode(meta['stats']),sep='\n')


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('d3_folder')
    cli.add_argument('--edition',default=EDITION)
    args=cli.parse_args()
    build(args.d3_folder,args.edition)
