"""Static offline review of D4 annotations. No network or automatic review decisions."""
import os
from html import escape
from urllib.parse import quote

STYLE = """
*{box-sizing:border-box}body{margin:0;background:#f3f6f7;color:#152e42;font:15px/1.6 system-ui,'Microsoft YaHei',sans-serif}
main,header>div{max-width:1260px;margin:auto;padding:24px}header{background:#102b40;color:white}
nav{display:flex;flex-wrap:wrap;gap:20px}nav a{color:#a9efda}h1{font-size:28px;margin:8px 0}
h2{margin:34px 0 8px}small,figcaption{color:#506578}header small{color:#bed6e2;overflow-wrap:anywhere}
.cards,.shots{display:grid;grid-template-columns:repeat(3,1fr);gap:12px}.cards{grid-template-columns:repeat(4,1fr)}
article,details{border:1px solid #dce4e8;background:white;border-radius:10px;padding:14px 18px;margin:8px 0}
article b{display:block;font-size:28px;color:#11675e}summary{font-weight:600;cursor:pointer}
figure{margin:12px 0;min-width:0}figure a{position:relative;display:block}img{display:block;width:100%;aspect-ratio:16/9}
i{position:absolute;outline:2px solid #ffd34a;box-shadow:0 0 0 3px #1116;pointer-events:none}
table{border-collapse:collapse;width:100%;font-size:14px}td,th{text-align:left;padding:6px;border-bottom:1px solid #e4e9ed}
.scroll{overflow:auto}code{overflow-wrap:anywhere}a{color:#16645c}.warn{color:#944215}
@media(max-width:740px){.shots{grid-template-columns:1fr}.cards{grid-template-columns:1fr 1fr}main,header>div{padding:14px}}
"""
NAMES = {'same_instance':'回执已送达 · 三艇身份一致','other_job_active_no_reply':'无回复 · 此前正处理其他任务',
         'active_at_end':'航次结束时仍在处理','abstained':'证据不足','handoff_failed':'交接失败',
         'no_reply':'无回复','incomplete':'证据不完整','identity_conflict':'身份冲突',
         'continued_local_track':'延续原轨迹','acquired':'新建轨迹','full_occlusion':'完全遮挡后重现',
         'no_projection':'无投影后再可见','mixed_or_unresolved':'混合缺口后再可见',
         'moving_contact_type_unknown':'运动目标，船型未知','insufficient_evidence':'证据不足'}


def render(meta,data,raw,folder):
    def esc(v):
        return escape(str(v))
    def show(k):
        return esc(NAMES.get(k,k or '—'))
    def time(t):
        return '—' if t is None else f"{t/meta['clock_hz']:.2f} s"
    frames = {f['frame_uid']:f for f in data['frames']}
    messages = {m['message_id']:m for m in data['messages']}
    s=meta['stats']
    def shot(uid, target, caption):
        f=frames[uid]
        lab=f['targets'].get(target)
        path=raw/f['image_ref']
        try:
            url=quote(os.path.relpath(path,folder).replace(os.sep,'/'))
        except ValueError:
            url=path.as_uri()
        box=''
        info='未关联'
        if lab:
            info=f"{esc(target)} · {lab['visible_pixels']:,} px · {esc(lab['state'])}"
            if lab['target_visible']:
                x,y,r,b=lab['bbox_xyxy']
                w,h=f['size']
                box=f'<i style="left:{100*x/w:.4f}%;top:{100*y/h:.4f}%;width:{100*(r-x)/w:.4f}%;height:{100*(b-y)/h:.4f}%"></i>'
        return f"""<figure><b>{esc(caption)} · {esc(f['usv_id'])}</b>
          <a href="{esc(url)}" target="_blank" rel="noopener"><img loading="lazy" src="{esc(url)}" alt="F{f['frame_id']}">{box}</a>
          <figcaption>F{f['frame_id']} · {time(f['simulation_tick'])} · {info}</figcaption></figure>"""

    pieces = [f"""<!doctype html><html lang="zh"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
    <title>HMR-USV · D4 交接与时序复核</title><style>{STYLE}</style>
    <header><div>HMR-USV　/　ROLE14　/　D4　·　{esc(meta['scenario_id'])}
    <h1>跨艇任务交接与目标重现</h1><small>{esc(meta['mission_id'])}</small>
    <nav><a href="#chains">01　逐条任务</a><a href="#gaps">02　可见性缺口</a><a href="#views">03　同步视角</a></nav></div></header>
    <main><div class="cards">"""]
    for title,n in [('识别请求',s['sent'].get('RECOGNITION_REQUEST',0)),('识别回复',s['sent'].get('RECOGNITION_RESPONSE',0)),
                    ('同一实例交接',s['outcomes'].get('same_instance',0)),('遮挡后重现',s['returns'].get('full_occlusion',0))]:
        pieces.append(f'<article>{title}<b>{n}</b></article>')
    pieces.append(f"""</div><p>仅做离线标注，尚未人工复核。{len(frames)} 次曝光，{s['d3_links']} 条 D3 任务引用。
    本次三艇任务消息共 {len(messages)} 条，有送达记录 {s['delivered']} 条。船型未知的回复有 {s['classification'].get('moving_contact_type_unknown',0)} 条。
    同一实例交接要求任务消息有因果关联，且发送艇各自的测量能唯一关联到同一仿真实例。回执无法证明视觉识别正确。</p>
    <h2 id="chains">01　逐条任务</h2>
    <p>按上报顺序排列。图像来自各艇发消息时最近一次曝光，三图可能不同步。黄色框是离线可见区域，点击图片查看无框原图。
    “此前正处理其他任务”取送达前最后一次任务记录，仅描述上下文。</p>""")
    for n,c in enumerate(data['chains'],1):
        ms=[messages[k] for k in c['message_ids']]
        anchors=[messages[k] for k in c['anchor_messages']]
        target=anchors[0]['target_id'] if anchors else None
        pieces.append(f"""<details {'open' if n==1 else ''}><summary>{n:02}　{time(c['first_report_tick'])}　{esc(target or '待核')}　{show(c['outcome'])}</summary>
        <p>识别回复　{show(c['classification_result'])}　 /　跟踪入口　{show(c['tracking_entry'])}　 /　跟踪测量 {c['measured_track_events']} 条　 /　未关联 {c['track_unresolved']} 条　 /　身份冲突 {show(c['track_conflicts']) if c['track_conflicts'] is None else c['track_conflicts']}</p>
        <small>任务链　{esc(c['correlation_id'])}　 接收前事件　{esc(c['receiver_prior_event'] or '—')}</small><div class="shots">""")
        for m in anchors:
            pieces.append(shot(m['frame_uid'],m['target_id'],{'CANDIDATE_DISCOVERED':'搜索上报','RECOGNITION_RESPONSE':'识别回复','HANDOFF_ACK':'跟踪回执'}[m['message_type']]))
        pieces.append('</div><div class="scroll"><table><tr><th>任务消息</th><th>发送 → 接收</th><th>采样</th><th>发送</th><th>可用</th><th>离线身份</th><th>本艇轨迹</th></tr>')
        for m in ms:
            pieces.append(f"""<tr><td>{esc(m['message_type'])}</td><td>{esc(m['sender'])} → {esc(m['recipient'])}</td>
              <td>{time(m['measurement_tick'])}</td><td>{time(m['send_tick'])}</td><td>{time(m['available_tick'])}</td>
              <td>{esc(m['target_id'] or '待核')}</td><td>{esc(m['local_track_id'] or '—')}</td></tr>""")
        pieces.append('</table></div></details>')
    pieces.append(f"""<h2 id="gaps">02　可见性缺口</h2><p>共 {len(data['gaps'])} 段，其中 {s['gap_types'].get('reappearance',0)} 段前后均可见。
    这里只展开有前后画面的缺口。可见性来自实例像素，无法据此判断艇载跟踪器是否失锁。缺口只展示中间一帧，完整序列保存在 gaps.jsonl。</p>""")
    for g in sorted(data['gaps'],key=lambda r:(r['cause'],r['first_missing_tick'])):
        if g['kind']!='reappearance':
            continue
        ids=g['missing_uids']
        target=g['target_id']
        pieces.append(f"""<details><summary>{esc(g['usv_id'])}　{esc(target)}　{time(g['first_missing_tick'])}　{show(g['cause'])}　·　缺 {len(ids)} 帧</summary><div class="shots">""")
        for uid,what in zip([g['before_uid'],ids[len(ids)//2],g['after_uid']],['缺口前','缺口中','再可见']):
            pieces.append(shot(uid,target,what))
        pieces.append('</div></details>')
    pieces.append(f"""<h2 id="views">03　同步视角</h2><p>同一时刻同一目标，两艇 {s['views'].get('2',0)} 组，三艇 {s['views'].get('3',0)} 组。
    数据按目标和仿真时刻计数。仅有少量像素也可能计入，需另行判断是否可辨认。以下每个目标选一组，优先艇数多、最小可见面积大的画面。</p>""")
    best={}
    for x in data['multiview']:
        target=x['target_id']
        score=(len(x['frame_uids']),min(frames[uid]['targets'][target]['visible_pixels'] for uid in x['frame_uids']))
        if target not in best or score>best[target][0]:
            best[target]=(score,x)
    for target,(_,x) in sorted(best.items()):
        pieces.append(f"""<details open><summary>{esc(target)}　{time(x['simulation_tick'])}　最大视角差 {x['max_angle_deg']:.1f}°</summary><div class="shots">""")
        for uid in x['frame_uids']:
            pieces.append(shot(uid,target,'同步'))
        pieces.append('</div></details>')
    return ''.join(pieces)+'</main></html>'
