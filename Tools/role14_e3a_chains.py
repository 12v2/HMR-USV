"""E3-A. Offline task evidence only. Never backfill an RGB observation with a later event."""
from collections import Counter, defaultdict
from pathlib import Path

import role14_d4 as d4
from role14_access import Archive, check


def _index(a, frames, truth):
    """Adapt the three full RGB timelines to D4 without generating a new D3/D4 release."""
    seq = {u: [] for u in a.mapping}
    index = {}
    for f in sorted(frames, key=lambda x: (x['usv_id'], x['frame_id'])):
        u, i, t = f['usv_id'], f['frame_id'], f['simulation_tick']
        rgb = a.sensors[u, 'rgb'][i-1]
        check(i == len(seq[u])+1 and int(rgb['simulation_tick']) == t and
              Path(f['image_ref']).as_posix() == u+'/RGB/'+rgb['file'], 'E3-A RGB origin mismatch')
        visible, qualified = set(f['visible_ids']), set(f['qualified_ids'])
        check(qualified <= visible <= truth[t].keys(), 'E3-A target set mismatch')
        uid = f'{a.mid}/{u}/{i}'
        labels = {v: dict(instance_id=ident, target_visible=v in visible)
                  for v, ident in truth[t].items()}
        seq[u].append(dict(frame_uid=uid, simulation_tick=t, labels=labels))
        index[uid] = dict(targets=labels, frame=f)
    check(all(len(seq[u]) == len(a.sensors[u, 'rgb']) for u in seq), 'E3-A requires all RGB frames')
    return seq, index


def audit_chains(raw: Path, frames: list[dict]) -> dict:
    """Audit one mission. All identity and visibility matches are offline annotations."""
    a = Archive(raw)
    obs, truth = d4.contact_index(a)
    seq, index = _index(a, frames, truth)
    events = d4.journal(a, seq, obs, truth)
    groups = d4.packets(a, events, obs, truth)
    chains = []
    at_tick = defaultdict(list)
    for row in d4.chains(groups, events, index):
        cid = row['correlation_id']
        stages = []
        for m in groups[cid]:
            u, t = m['sender'], m['send_tick']
            f = index[m['frame_uid']]['frame']  # journal verifies latest exposure <= send tick
            target = m['target_id']
            stage = {k: m[k] for k in ('message_id', 'parent_message_id', 'message_type', 'event_id',
                     'recipient', 'available_tick', 'measurement_tick', 'target_id', 'instance_id',
                     'association', 'result', 'local_track_id')}
            stage.update(tick=t, usv_id=u, role_id=a.mapping[u], frame_id=f['frame_id'],
                         image_ref=f['image_ref'], rgb_tick=f['simulation_tick'],
                         measurement_after_rgb=m['measurement_tick'] > f['simulation_tick'],
                         visible=target in f['visible_ids'] if target else None,
                         qualified=target in f['qualified_ids'] if target else None)
            stages.append(stage)
            at_tick[u,t].append(stage)
        state = row['identity_check']
        # D4 checks the six protocol nodes, independently of later tracking updates.
        closed = state != 'incomplete'
        same = (state == 'same_instance') if state in ('same_instance','identity_conflict') else None
        ids = {s['target_id'] for s in stages if s['message_type'] in
               (d4.DISC, d4.REQ, d4.RESP, d4.PASS, d4.TRACK, d4.ACK)}
        target = next(iter(ids)) if len(ids) == 1 and same is not False else None
        status = row['outcome']
        # The archived sensor-rule protocol has no vessel-class assertion. Never infer
        # a class from an ACK, a GT mesh name or the moving_contact_type_unknown reply.
        reason = ('handoff_same_instance_class_unknown' if status == 'same_instance' else status)
        end = max(s['available_tick'] if s['available_tick'] is not None else s['tick'] for s in stages)
        chains.append(dict(correlation_id=cid, status=status, target_id=target,
            classification=row['classification_result'], classification_confirmed=False,
            same_instance=same, communication_closed=closed,
            ack=row['acknowledgement_available_tick'] is not None,
            ack_tick=row['acknowledgement_available_tick'], start_tick=stages[0]['tick'], end_tick=end,
            stages=stages, reason=reason, tracking_entry=row['tracking_entry'],
            track_conflicts=row['track_conflicts'], track_unresolved=row['track_unresolved'],
            anchors_all_visible=row['anchor_rgb_all_visible'], allowed_for_inference=False))

    timeline = []
    for (u,t), e in sorted(events.items(), key=lambda item: (item[0][1],item[0][0])):
        f = index[e['frame_uid']]['frame']
        msgs = at_tick[u,t]
        timeline.append(dict(e, tick=t, image_ref=f['image_ref'], allowed_for_inference=False,
            event_after_rgb=t > e['rgb_tick'], measurement_after_rgb=e['measurement_tick'] > e['rgb_tick'],
            rgb_qualified=e['target_id'] in f['qualified_ids'] if e['target_id'] else None,
            message_ids=[m['message_id'] for m in msgs], message_types=[m['message_type'] for m in msgs]))
    packets = [m for c in chains for m in c['stages']]
    replies = [m for m in packets if m['message_type'] == d4.RESP]
    summary = dict(chains=len(chains), task_events=len(timeline), messages=len(packets),
        delivered=sum(m['available_tick'] is not None for m in packets),
        events_after_rgb=sum(e['event_after_rgb'] for e in timeline),
        measurements_after_rgb=sum(e['measurement_after_rgb'] for e in timeline),
        replies=len(replies), unknown_replies=sum(m['result']=='moving_contact_type_unknown' for m in replies),
        acknowledgements=sum(c['ack'] for c in chains),
        communication_closed=sum(c['communication_closed'] for c in chains),
        same_instance=sum(c['same_instance'] is True for c in chains),
        classification_confirmed=sum(c['classification_confirmed'] for c in chains),
        status_counts=dict(Counter(c['status'] for c in chains)))
    return dict(summary=summary, chains=chains, timeline=timeline)
