"""Audit one completed S02 role capture. Never launches Unity or writes to the raw archive."""
import argparse
import csv
import math
import re
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from html import escape
from hmr_storage import paths
from role14_access import ROOT, read, lines, check, trusted_file
from role14_e3a import digest, dump, run_one, snapshot
from role14_e3b import analyze, publish, S, R, T, OFFLINE

PLAN = "EnvironmentMetadata/role14_e3c.json"


def checksums(folder):
    with (folder/'SHA256SUMS').open('x',encoding='utf8') as manifest:
        for f in sorted(folder.rglob('*')):
            if f.is_file() and f != folder/'SHA256SUMS':
                manifest.write(digest(f)+'  '+f.relative_to(folder).as_posix()+'\n')


def verify_actions(raw, report):
    mid=raw.name
    check(report['missionId']==mid and report['status']=='Completed','incomplete mission')
    plan=read(trusted_file(raw,PLAN))
    check(plan['version']=='E3C.1' and report['simulationHz']==50,'capture profile')
    stats={}
    for boat in report['usvs']:
        u=boat['usvId']
        role=boat['role']
        check(role in (S,R,T) and u not in stats,'role assignment')
        with trusted_file(raw,u+'/RGB/frames.csv').open(encoding='utf-8-sig') as fp:
            frames=list(csv.DictReader(fp))
        rows=list(lines(trusted_file(raw,u+'/RoleCapture.jsonl')))
        check(len(rows)==len(frames)==boat['rgb']>0,u+' missing action or frame')
        last=-1
        for index,(x,f) in enumerate(zip(rows,frames,strict=True),1):
            t=x['simulation_tick']
            ident=(mid,'S02',u,role,'rgb',index)
            check(tuple(x[k] for k in ('mission_id','scenario_id','usv_id','role_id','sensor_id','frame_id'))==ident
                  and x['allowed_for_inference'] is False,u+' invalid action ID or scope')
            check(all(x[k]==f[k] for k in ('mission_id','scenario_id','usv_id','sensor_id','timestamp_utc'))
                  and int(f['frame_id'])==index and int(f['simulation_tick'])==t>last
                  and -1<=x['cue_tick']<=t,u+' timing or source mismatch')
            check(0<x['vertical_fov_deg']<180 and math.isclose(float(f['vertical_fov_deg']),x['vertical_fov_deg'],abs_tol=1e-4)
                  and abs(x['yaw_deg'])<=120.01 and math.isfinite(x['pitch_deg']),u+' camera mismatch')
            check(x['policy'].startswith({S:'sector_',R:'inspect_',T:'track_'}[role])
                  or (role==S and x['policy']=='search_recheck'),u+' invalid policy')
            if role==S:
                check(0<=x['cells_sampled']<=x['cells_total'] and
                      (index==1 or rows[index-2]['cells_sampled']<=x['cells_sampled']),u+' grid')
            last=t
        stats[u]=dict(role=role,rgb=len(rows),actions=Counter(x['policy'] for x in rows),
                      cells=rows[-1]['cells_sampled'],grid=rows[-1]['cells_total'],
                      yaw=[min(x['yaw_deg'] for x in rows),max(x['yaw_deg'] for x in rows)],
                      fov=[min(x['vertical_fov_deg'] for x in rows),max(x['vertical_fov_deg'] for x in rows)],
                      sha256=digest(raw/u/'RoleCapture.jsonl'))
    check({s['role'] for s in stats.values()}=={S,R,T} and len(stats)==3,'invalid role coverage')
    return stats


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('mission',help='exact Mission ID, no directory')
    mid=ap.parse_args().mission
    check(re.fullmatch(r'Mission_[a-zA-Z0-9_]+',mid),'mission ID')
    st=paths()
    raw=st.raw_ref('MaritimeV12/S02/'+mid)
    report=read(trusted_file(raw,'mission_report.json'))
    before=snapshot(raw)
    actions=verify_actions(raw,report)
    out=st.resolve('Role14/E3C/'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S_%fZ'),'experiments',True)
    out.mkdir(parents=True,exist_ok=False)
    print(out,flush=True)
    try:
        audit=out/'audit'
        review=out/'review'
        audit.mkdir()
        review.mkdir()
        sm=run_one(st,read(ROOT/'Configs/role14_e3a.json'),'E3C',raw,audit)
        checksums(audit)
        c=read(ROOT/'Configs/role14_e3b.json')
        c.update(edition='E3C',output='Role14/E3C',audit=audit.relative_to(st.experiments).as_posix())
        dump(review/'config.json',c)
        result=analyze(st,c,review)
        publish(review,result)
        check(snapshot(raw)==before,'raw archive changed')
        for k in ('gps','imu','rgb'):
            check(sm[k]==sum(b[k] for b in report['usvs']),k+' count')
        summary=dict(**OFFLINE,mission_id=mid,scenario_id='S02',actions=actions,
                     role_plan_sha256=digest(raw/PLAN),tool_sha256=digest(Path(__file__)),
                     gps=sm['gps'],imu=sm['imu'],rgb=sm['rgb'],masks=sm['mask_count'],
                     tracking_returns=sm['tracking_full'],communication=sm['communication'])
        render(out,summary,sm,result)
        dump(out/'role_summary.json',summary)
        checksums(out)
        print(out/'index.html')
    except BaseException as exc:
        dump(out/'FAILED.json',dict(**OFFLINE,error=str(exc)))
        raise

    # Keep E3-C immutable even if the separate D1 audit fails.
    from role14_e3d1 import generate
    generate(out,run_id=out.name)


def render(out,summary,sm,result):
    boats=result['boats']
    actions=summary['actions']
    frames=list(lines(out/'review/frames.jsonl'))
    check(len(frames)==summary['rgb'],'review rows')
    role={b['role']:u for u,b in boats.items()}
    search=[f for f in frames if f['role_id']==S]
    found=[f for f in search if f['first_ids']]
    empty=[f for f in search if not f['visible_ids']]
    summary['search_first_frames']=[f['frame_id'] for f in found]
    summary['search_empty_frames']=[f['frame_id'] for f in empty]
    rows=[]
    for r,label in [(S,'分区搜索'),(R,'候选识别'),(T,'连续跟踪')]:
        u=role[r]
        a=actions[u]
        check(a['role']==r and a['rgb']==boats[u]['rgb'],'action/role mismatch')
        angle=' → '.join(f'{v:.1f}°' for v in a['yaw'])
        fov=' / '.join(f'{v:.1f}°' for v in a['fov'])
        policies=' · '.join(f'{escape(k)} × {n}' for k,n in a['actions'].items())
        rows.append(f'<tr><td>{escape(u)}　{label}</td><td>{a["rgb"]}</td><td>{angle}</td><td>{fov}</td><td>{policies}</td></tr>')
    s=actions[role[S]]
    r=boats[role[R]]
    t=boats[role[T]]
    comm=sm['communication']
    def nums(group):
        return '、'.join('F'+str(f['frame_id']) for f in group) or '无'
    def stat(d):
        return ' · '.join(escape(str(k))+' '+str(v) for k,v in d.items()) or '无'
    page=f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>E3-C ｜三艇采集核对</title>
<style>body{{margin:auto;max-width:1150px;padding:4vw;background:#f0f5f6;color:#132e41;font:16px/1.75 system-ui}}
h1,h2{{line-height:1.3}}small{{overflow-wrap:anywhere}}b,a{{color:#006e69}}section{{padding:1.3rem;background:white;border-radius:14px;margin:16px 0;overflow:auto}}
table{{border-collapse:collapse;width:100%;text-align:left}}td,th{{padding:10px 14px;border-bottom:1px solid #d6e4e4}}td:last-child{{max-width:350px}}
nav a{{display:inline-block;background:#075f62;color:white;padding:8px 14px;border-radius:8px;text-decoration:none;margin:6px 8px 0 0}}</style>
<b>HMR-USV　 /　S02　 /　E3-C　 /　单航次</b><h1>三艇采集核对</h1>
<small>{summary['mission_id']}　·　{sm['seconds']} 秒　·　仅供离线复核</small>
<nav><a href="../../E3D1/{out.name}/index.html">E3-D1 指定任务复核</a>
<a href="review/index.html">原画面分档与逐帧图像</a><a href="role_summary.json">动作统计</a>
<a href="audit/E3C/summary.json">数据完整性</a><a href="audit/E3C/chains.jsonl">交接记录</a></nav>
<section><h2>逐帧核对通过</h2>
RGB {sm['rgb']} 张　·　GPS {sm['gps']} 条　·　IMU {sm['imu']} 条　·　可见掩码引用 {sm['mask_count']} 条
<p>已按艇号、角色、帧号、时间、仿真步和视场角核对拍摄记录。各传感器按自己的频率计数。</p>
<table><tr><th>角色</th><th>RGB</th><th>相对偏航范围</th><th>垂直视场最小 / 最大</th><th>取景策略与帧数</th></tr>{''.join(rows)}</table></section>
<section><h2>搜索　·　{len(empty)} 帧无可见任务目标</h2>
本艇首次出现新目标的帧为 {nums(found)}。无可见任务目标的帧为 {nums(empty)}。
<p>估计视锥覆盖 {s['cells']} / {s['grid']} 个网格中心。未扣除遮挡，空帧仍可能包含码头、设施或其他背景船舶。</p></section>
<section><h2>识别　·　{r['visible']} 条可见目标观测</h2>
分档 {stat(r['samples'])}。确认截断 {r['truncation'].get('confirmed_outside',0)} 条。
<p>A 档角度分布为 {stat(r['core_angle'])}。覆盖 {len(r['core_classes'])} 个类别。几何与图像筛选结果仍需人工复核船型。</p></section>
<section><h2>跟踪　·　{t['windows']} 个重叠窗口</h2>
全遮挡后重现 {sm['tracking_full']} 段，其中 {sm['tracking_context']} 段具备指定前后文。控制器丢测恢复取景 {actions[role[T]]['actions'].get('track_recovery',0)} 帧。
<p>原分档按画面中任意连续目标计分。请在 E3-D1 查看指定任务目标、独立片段和空景。</p></section>
<section><h2>多艇关联</h2>三艇同刻共视 {result['three']} 组，其中三视角几何均 A 的有 {result['three_all_A']} 组。
<p>任务链 {comm['chains']} 条，通信闭环 {comm['communication_closed']} 条，离线核对同一实例 {comm['same_instance']} 条。船型确认 {comm['classification_confirmed']} 条。</p></section></html>"""
    (out/'index.html').write_text(page,encoding='utf8')


if __name__=='__main__':
    main()
