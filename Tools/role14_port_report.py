"""Read two explicit finalized missions or prepare a historical review. Never selects a pair by recency."""
from role14_access import *
from role14_build import build,inspect
from role14_loader import Release
from html import escape
from collections import Counter
from datetime import datetime
import argparse
import math

def h(x):return escape(str(x))
def table(cols,items):
    return '<div class="scroll"><table><thead><tr>'+''.join('<th>'+h(k)+'</th>' for k in cols.split())+'</tr></thead><tbody>'+''.join('<tr>'+''.join('<td>'+h(col)+'</td>' for col in row)+'</tr>' for row in items)+'</tbody></table></div>'
def image(p,caption):
    if not p.is_file():return '<p>缺少 '+h(p.name)+'</p>'
    with Image.open(p) as im:im.verify()
    return f'<figure><a href="{h(p.as_uri())}"><img loading="lazy" src="{h(p.as_uri())}"></a><figcaption>{h(caption)}</figcaption></figure>'
def gallery(items):return '<div class="gallery">'+''.join(items)+'</div>'
def digest(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def trajectory(a):
    s='<svg viewBox="0 0 730 265" width="100%" style="background:#0a2439;border-radius:12px">'
    for i,u in enumerate(sorted(BOATS)):
        c=['#55c5ff','#ffb46c','#62e1ac']['SRT'.index(DS[a.mapping[u]])]
        data=rows(a.p/u/'Platform/state.csv')
        coords=[(float(x['world_x_m']),float(x['world_z_m'])) for x in data]
        pts=' '.join(f'{365+x*5:.2f},{234-(z+72)*5:.2f}' for x,z in coords)
        deg=[float(r['heading_deg']) for r in data]
        turns=sum(abs((b-d+180)%360-180) for d,b in zip(deg,deg[1:]))
        s+=f'<polyline stroke="{c}" points="{pts}" fill="none" stroke-width="3"/><text x="{30+236*i}" y="24" fill="{c}">{u} · {DS[a.mapping[u]]} · Σ|Δψ| {turns:.1f}°</text>'
    return s+'<path d="M30 226h50" stroke="white" stroke-width="2"/><text x="30" y="218" fill="white">10 m</text></svg>'
def details(a):
    data=list(lines(a.p/'TargetAnnotations/instances.jsonl'))
    u=next(k for k in a.mapping if DS[a.mapping[k]]=='S')
    cam=next(c for c in rows(a.p/'GroundTruth/cameras.csv') if c['usv_id']==u)
    x,z=float(cam['world_x']),float(cam['world_z'])
    q,r,s,t=[float(cam['world_q'+k]) for k in 'xyzw']
    yaw=math.degrees(math.atan2(2*(q*s+r*t),1-2*(q*q+r*r)))
    f=float(cam['hfov_deg'])/2
    rows0=[];initial=0;later=0
    for o in data:
        if o['frame_id']!=1 or o['usv_id']!=u:continue
        p=o['position'];ang=math.degrees(math.atan2(p['x']-x,p['z']-z))
        first=next((v['frame_id'] for v in data if v['target_id']==o['target_id'] and v['usv_id']==u and v['target_visible']),None)
        initial+=int(o['target_visible']);later+=int(bool(first and first>1))
        rows0.append([o['target_id'],o['visual_class'],f"{p['x']:.1f}, {p['z']:.1f}",f'{ang:.1f}°',o['visible_pixels'],f"{o['occlusion_ratio']:.1%}" if o['projected_pixels'] else '未投影',first or '未见'])
    return f'<p>{h(a.mid)} · {u} · 相机坐标 ({x:.2f}, {z:.2f}) m，水平视场 {2*f:.2f}°，方位约 {yaw-f:.1f}° 至 {yaw+f:.1f}°。首帧 {initial}/{len(rows0)} 可见，后续新增 {later}。</p>'+table('目标 视觉类别 X,Z米 方位 可见像素 遮挡率 首见帧',rows0)
def evidence(a):
    r,t=[next(u for u in a.mapping if DS[a.mapping[u]]==k) for k in 'RT']
    items=list(lines(a.p/'TargetAnnotations/instances.jsonl'))
    series=defaultdict(list)
    for x in items:series[x['usv_id'],x['target_id']].append(x)
    out=gallery(image(a.image(u,1),u+' / '+a.mapping[u]+' · t = 0') for u in sorted(BOATS))
    views=[x for x in items if x['usv_id']==r and x['target_id']=='DYN_01' and x['target_visible']]
    if len(views)>1:
        out+='<h3>R · 同一实例的观测变化</h3>'+gallery(image(a.image(r,x['frame_id']),f"{r} · DYN_01 · F{x['frame_id']} · {x['aspect_deg']:.1f}° · {x['distance_m']:.1f} m") for x in (views[0],views[len(views)//2],views[-1]))
    out+='<h3>T · 连续原图</h3>'+gallery(image(a.image(t,i),f"{t} · F{i} · {a.sensors[t,'rgb'][i-1]['simulation_tick']} tick") for i in range(1,4))
    triplets=[]
    for (u,k),seq in series.items():
        for l,m,n in zip(seq,seq[1:],seq[2:]):
            if l['target_visible'] and n['target_visible'] and m['projected_pixels']>0 and not m['truncated']:
                triplets.append((m['occlusion_ratio']-max(l['occlusion_ratio'],n['occlusion_ratio']),[l,m,n]))
    if triplets:
        value,seq=max(triplets,key=lambda x:x[0])
        out+='<h3>同一目标 · 局部遮挡率峰值前后</h3><p>按实例掩膜统计。局部峰值不能证明完全遮挡或自主重捕获。</p>'+gallery(image(a.p/x['image_ref'],f"{x['usv_id']} · {x['target_id']} · F{x['frame_id']} · 遮挡 {x['occlusion_ratio']:.1%}") for x in seq)
    return out
def compare(A,B):
    perf=[read(a.p/'performance.json') for a in (A,B)]
    checks=[]
    for a,p in zip((A,B),perf):
        inspect(a)
        check(p['finished']==p['submitted'] and p['peakQueue']<=p['options']['queueLimit'],'queue')
        for u in sorted(BOATS):
            b=a.boats[u]['camera'];target=round(a.report['elapsedSeconds']*b['hz'])
            actual=len(list((a.p/u/'RGB').glob('frame_*.png')))
            check(actual==target,'missing images')
            checks.append([p['mode'],u,b['hz'],target,actual,target-actual,0])
    check(A.scene==B.scene and A.env==B.env and A.boats==B.boats and A.mapping==B.mapping and
          read(A.p/'dynamic_config.json')==read(B.p/'dynamic_config.json') and
          A.report['elapsedSeconds']==B.report['elapsedSeconds'] and
          {k:v for k,v in A.settings.items() if k!='mode'}=={k:v for k,v in B.settings.items() if k!='mode'},'not paired')
    from PIL import ImageChops,ImageStat
    quality=[]
    for u in sorted(BOATS):
        scores=[];flips=[];masks=0;formats=set()
        for i in range(1,len(B.sensors[u,'rgb'])+1):
            with Image.open(A.image(u,i)) as first,Image.open(B.image(u,i)) as second:
                formats.add(first.mode+' / '+second.mode)
                a=first.convert('RGB').resize((128,72))
                b=second.convert('RGB').resize((128,72))
                def delta(x):return sum(ImageStat.Stat(ImageChops.difference(a,x)).mean)/3
                scores.append(delta(b));flips.append(delta(b.transpose(Image.Transpose.FLIP_TOP_BOTTOM)))
            for item in B.labels[u,i].values():
                if not item['mask_ref']:continue
                with Image.open(B.p/item['mask_ref']) as mask:
                    seen=mask.getchannel('G')
                    check(sum(seen.histogram()[128:])==item['visible_pixels'],'mask area')
                    check(list(seen.getbbox() or [])==list(item['bbox_xyxy'] or []),'mask bounds')
                    masks+=1
        quality.append([u,','.join(sorted(formats)),masks,round(sum(scores)/len(scores),2),round(sum(flips)/len(flips),2),
                        '检查上下翻转' if sum(flips)<sum(scores) else '需人工确认色彩与轮廓'])
    return (table('组别 艇 Hz 预期 实际 缺帧 时间键异常',checks)+table('艇 A/B通道 B掩膜数 正向MAE 翻转MAE 复核',quality)+
        '<p>图像 MAE 使用 128 × 72 缩略图，只用于发现方向异常。逐张掩膜以原尺寸复核绿色通道像素数和外接框。</p>'+
        gallery(image(a.p/'GameView.png',a.settings['mode']) for a in (A,B)))
def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('--pair',nargs=2,metavar=('BASELINE','COLLECTION'))
    ap.add_argument('--derive',action='store_true')
    ap.add_argument('--scenario',default='S02')
    ap.add_argument('--historical',nargs='*')
    ap.add_argument('--baseline-release')
    args=ap.parse_args()
    default_root=paths().raw/'MaritimeV12'/args.scenario
    def resolve_mission(name,base_root):
        raw_root=paths().raw
        if '/' in name or '\\' in name:
            return Archive(safe_join(raw_root,name))
        cand=safe_join(base_root,name)
        if cand.exists():return Archive(cand)
        return Archive(safe_join(raw_root/'MaritimeV12'/args.scenario,name))
    old=[]
    if args.historical:
        old=[resolve_mission(m,default_root) for m in args.historical]
    elif default_root.is_dir():
        for stamp in ('20261216T020650688Z','20261218T080824384Z'):
            matches=sorted(default_root.glob('Mission_'+stamp+'_*'))
            if matches:old.append(Archive(matches[0]))
    view=old[-1] if old else None
    when=datetime.now().strftime('%Y%m%d_%H%M%S_%f')
    out=paths().experiments/'Reports'/('Role14_Port_'+when)
    out.mkdir(parents=True,exist_ok=False)
    proof='';perf=[{},{}];fresh=False;release=None
    check(not args.derive or args.pair,'explicit pair required')
    if args.pair:
        A,B=[resolve_mission(mid,default_root) for mid in args.pair]
        check(A.settings['mode']=='Baseline' and B.settings['mode']=='Collection','A/B order')
        proof=compare(A,B)
        perf=[read(a.p/'performance.json') for a in (A,B)]
        view=B;fresh=True
        if args.derive:
            dest=paths().roles/'Role14'/(B.sc+'_Port_'+when)
            release=build([B.p],dest,read(ROOT/'Configs/role_build.json'))
            obj=Release(dest)
            for ds in ('S','R','T','Mixed'):
                check(next(obj.checked(ds,'train',preview=True),None) is not None,'empty '+ds)
            proof+='<p>新预览 '+h(dest)+'</p>'
    check(view is not None,'No mission available: pass --pair or --historical')
    sc_label=view.sc
    status='短航次数据复核 · 详见指标' if fresh else '增量代码已部署 · 新版 Unity 实跑待验'
    page=['''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>Role14 · '''+h(sc_label)+''' 开发与验收</title><style>
    body{font:16px/1.75 "Microsoft YaHei",sans-serif;color:#163248;margin:0;background:#f0f5f7}
    main{max-width:1130px;margin:auto;padding:3vw}header,section{padding:28px 3%;background:white;margin-bottom:22px;border-radius:16px}
    header{background:#08283d;color:#fff;border-top:6px solid #24c4aa}small{letter-spacing:2px;color:#7ee5de}
    h1,h2,h3{line-height:1.35;margin:.55em 0}h2{color:#006963}h3{margin-top:22px}
    p,td{overflow-wrap:anywhere}.scroll{overflow:auto}table{border-collapse:collapse;width:100%;font-size:14px}td,th{padding:9px;text-align:left;border-bottom:1px solid #dfeaec}th{background:#e6f3f4;white-space:nowrap}
    .gallery{display:grid;gap:10px;grid-template-columns:repeat(auto-fit,minmax(250px,1fr))}figure{margin:8px 0}img{width:100%;border-radius:7px}figcaption{font-size:13px;color:#375b6b}
    code{color:#006963}a{color:#047975}.note{border-left:4px solid #eba13a;padding:8px 15px;background:#fff6e7}
    @media print{section,figure,tr{break-inside:avoid}main{padding:0}}
    </style><main><header><small>HMR-USV　 /　 ROLE14　 /　 '''+h(sc_label)+'''　 •　 1.4.1</small><h1>多角色协同采集系统</h1>'''+status+'　｜　Unity 6000.3.23f1　｜　'+when[:8]+'</header>']
    def sec(title,body):page.append('<section><h2>'+title+'</h2>'+body+'</section>')
    sec('01　交付范围与启动方式','''<p>使用原工程 MainOcean 和 Built-in 渲染管线。保留 Crest、三自由度运动、路径跟随、规划、安全联锁、Maritime V1.2 与 Role14 原始协议。没有改写场景、导入新模型、训练或批量采集。</p>
    <p>打开原工程中已保存的 MainOcean，退出播放，按 Ctrl+R 等待编译。通过 <b>HMR-USV → Role14 Port → Collection</b> 启动 S02（批处理也可通过 -hmrV12 选择其它场景）。普通播放沿用上次场景选择。Config 为 Configs/role14_port.json。</p>'''+table('模式 显示 数据',[
    ['Collection','默认单全景，轨迹与任务状态','后台三路 RGB、掩膜及日志。仅保留一次 MainOcean.png，saveOverview 可开连续全景'],
    ['Demo','单全景与角色状态','默认关闭重型图像输出，仍写任务和导航日志。demoCapture 可开启图片'],
    ['Debug','Map / 01 / 02 / 03 / Quad','Layers 打开视锥、几何覆盖、通信、轨迹、候选、框或首个可见实例掩膜'],
    ['Compare A and B','四画面后单全景','两个独立 survey。仅 A 正常结束后自动启动 B。勿手动连续点击']])+
    '<p>图层在 IMGUI 绘制，训练相机通过 Camera.Render 单独取景。框和掩膜为最近采样预览，可能滞后，真值核验以原始帧为准。</p>')
    sec('02　卡顿审查与对照','''<p>原 LayoutViews 每个显示帧重新启用 3 个艇载 Camera，加上俯视共 4 路。RGB 另按传感器周期离屏渲染，旧路径同步 ReadPixels、EncodeToPNG 和写文件。每个投影候选还有遮挡和孤立参考两次全分辨率渲染与像素复制。已确定这些工作同时存在，未测出 Crest、GPU、CPU、磁盘各自占比。</p>
    <p>新路径复用渲染纹理。支持异步回读时提交 RGB 请求，主线程复制已完成的缓冲，后台编码和写盘。不支持时回退同步。掩膜仍同步计算，入队编码。队列上限 10，满载等待，结束排空。任务线程不读取场景，采样时写下相机姿态、帧索引及同期目标真值。PNG 可能增加 Alpha 通道，需实跑核对方向、色彩和对齐。</p>
    <p>从首个仿真步到排空计时。A 保留四画面、同步保存及连续全景，B 组合优化。仅能比较整套开销。P95 和最大值为 LateUpdate 墙钟间隔，含渲染等待，不是纯 CPU 时间。编码和写盘为累计工作时间，不能相加推算总耗时。RTF 为仿真秒数除以墙钟秒数。</p>'''+proof+
    table('指标 A四画面 B单全景',[[label]+[round(p[k],3) if isinstance(p.get(k),float) else p.get(k,'unavailable') for p in perf] for label,k in zip(
    ['FPS','P95 间隔 ms','最大间隔 ms','P95 主线程独占耗时','GPU ms','读回累计 ms','异步提交至复制累计 ms','编码累计 ms','磁盘写累计 ms','掩膜累计 ms','主线程分配 B','进程峰值采样 B','最大队列','背压次数','提交数','完成数','仿真 s','墙钟 s','RTF'],
    'fps p95FrameMs maxFrameMs cpuOnly gpuMs readMs asyncCompletionMs encodeMs writeMs maskMs allocatedMainBytes peakWorkingSet peakQueue backpressure submitted finished simulation elapsed rtf'.split())])+
    ('<p>两组 RTF 相对变化 %.1f%%。</p>'%((perf[1]['rtf']/perf[0]['rtf']-1)*100) if fresh else '<p class="note">未取得配对实跑数据。此前两个航次的分段墙钟分别为 42.80 s 和 48.86 s，含初始化且角色不同，不能用于计算提速。新截图、队列、丢帧、同步和任务结果均待验。</p>'))
    sec('03　首帧为何五个目标都在画面中','<p>旧版三艇在 x = −18、0、18 m，z = −72 m 朝北出发，初速约 2 m/s。既有航线、相机朝向和五船布局使目标方位集中于搜索相机视场内。下表按原相机世界四元数与目标位置计算，非零掩膜证明无遮挡或部分可见。</p>'+(''.join(map(details,old)) if old else '<p class="note">未提供历史对照航次。</p>'))
    static=Counter(x['object_type'] for x in lines(view.p/'GroundTruth/objects.jsonl'))
    sec('04　港区结构与任务变化','''<p>沿用 370 × 370 m 港区和中心 (0, 7) 的 146 × 155 m 任务区。岸线、五段码头与防波堤限制通行。货场、仓库与吊机提供复杂背景。五个目标包含三艘多段航行船与两艘停泊船。晴朗早晨、轻海况，波浪权重 0.2，反射 0.76。</p>
    <p>Medium 按布局种子扰动航标，交通种子平移船舶和整条航线，任务种子偏移搜索终点，环境种子改变太阳方位。搜索云台以 22 s 为周期扫视，默认映射 A 首帧偏航由 +14° 调为 −56°。理论右边界约 −2.2°，右侧目标应延后出现，实际可见性以掩膜为准。</p>
    <p>Easy / Medium / Hard 调整航标扰动、船位与速度。干扰计数字段为预留。数量、路线及环境仍由 MaritimeV12 配置管理。独立难度下的船型组合、完整遮挡链和自动生成可行性尚待验证。</p>'''+table('设施 数量',static.items())+(details(view) if fresh else ''))
    sec('05　'+('新版 Collection' if fresh else '历史轮换 B · 非本次运行')+' 的实采证据',
        '<p>'+h(view.p)+'。点击可打开本机原始 PNG。轨迹图读取 Platform/state.csv，纵轴朝北，顶部为累计绝对航向变化。</p>'+image(view.p/'MainOcean.png','Unity 全景原图，不含研究图层')+trajectory(view)+evidence(view))
    sec('06　角色与因果边界','''<p>以 roles.json 六种映射绑定角色，颜色随角色变化。旧版主要沿规划航点运行，依靠定时机位并用真值生成监督，通信仅有传感器计数。新版每艇维护状态、历史、接收记录、候选和本地轨迹。无岸基智能体。</p>'''+table('角色 行为 记录与限制',[
    ['S 蓝','巡查、扫视、首次上报、继续搜索、按请求重搜','访问格、视锥格、三维盒遮挡估计、首见和首报分开。当前只接入航点巡查和既有避障'],
    ['R 橙','接收候选、角度调整、有限接近、证据不足或请求跟踪','观测方位估计框、原图与候选裁剪。未知类别保留 unknown，真值框仅用于监督'],
    ['T 绿','本地预测门控、交接应答、更新、暂失、重捕获请求','本地 ID、候选 ID 与独立实例 ID 分离，连续窗口与未来监督分开']])+
    '''<p>角色动作读取带噪本艇位置、姿态、匿名雷达和已到达消息。与实际视觉检测有区别，雷达没有完整视觉遮挡建模。低层规划安全否决仍可用仿真真值，可能间接影响轨迹。不可用于声称纯感知自主避碰。R/T 的有限航向修正只在前 8.8 s 且安全控制未接管时生效。完整往复、未覆盖区域优先、真实船型确认与拒绝、长期持续追随尚未完成。</p>
    <p>普通采集标记 sensor_based。scripted_oracle 归档由普通加载器拒绝，未新增真值驱动的脚本交接编排。Oracle_R 裁剪单独存储。任务消息、估计框和未来轨迹不进入默认推理投影。未人工确认的属性仍标未知。</p>''')
    taskrows=[[m['send_tick'],m['sender'],m['recipient'],m['message_type'],m['message_id'].split('/')[-1],m['parent_message_id'].split('/')[-1],view.receipts.get(k,{}).get('simulation_tick',m['delivery_status'])] for k,m in sorted(view.tasks.items(),key=lambda x:x[1]['send_tick'])]
    baseline_path=Path(args.baseline_release)/'manifest.json' if args.baseline_release else paths().roles/'Role14/S02_20261218/manifest.json'
    baseline_manifest=read(baseline_path) if baseline_path.is_file() else None
    sec('07　通信、交接与数据量','''<p>通信路径为候选上报 → 请求识别 → 识别反馈 → 交接与跟踪请求 → 关联应答或失败 → 跟踪更新或丢失与重搜。此为可执行分支，实际记录见下。主键为任务、消息、父消息和关联 ID。状态广播不计任务成功。</p>'''+
        (table('发送tick 从 到 类型 尾号 父尾号 接收tick或状态',taskrows) if taskrows else '<p>当前展示航次无任务级消息。没有可供确认的实跑交接。</p>')+
        table('艇 角色 RGB分辨率 RGB频率 RGB张 GPS条 IMU条',[[u,view.mapping[u],str(b['camera']['width'])+' × '+str(b['camera']['height']),b['camera']['hz']]+[len(view.sensors[u,k]) for k in ('rgb','gps','imu')] for u,b in view.boats.items()])+
        '<p>历史 Role14 预览统计和新预览结果分列，Mixed 仅索引，不增加图片。</p>'+table('集合 历史预览 本次新预览',[[k,('无历史基线' if baseline_manifest is None else baseline_manifest['mixed'] if k=='Mixed' else baseline_manifest['counts'].get(k,0)),('未生成' if not release else release['mixed'] if k=='Mixed' else release['counts'].get(k,0))] for k in ['Dataset_S','Dataset_R','Dataset_T','Mixed','Oracle_R']])+
        '<p>TaskEvents.jsonl 绑定 measurement_tick、rgb_tick、simulation_tick、frame_id、候选框与来源、云台角和本地关联。PortEvidence 中 task_chain 与 role_windows 回溯原始相机、控制、消息和监督。时间不重合的事件不生成裁剪。按 Mission、布局种子、实例及配对绑定分组，空集合保持空。</p>')
    data=read(ROOT/'Configs/MaritimeV12/assets.json')
    sec('08　已有资产与授权','<p>本轮没有下载素材。沿用 VRX WAM-V、Crest 及以下 46 个网格。船型包括货船、集装箱船、渔船、快艇、拖轮、游艇和客船。代理货舱和同源外观不可视为新增细分类别。巡逻艇专用船体尚未单独确认。资产映射见 library.json，源包摘要见 assets.json，分发前请复核 ExternalAssets/LICENSES。</p>'+table('本地来源 作者 许可 关联网格',[[s['title'],s.get('author','见清单'),s['license'],', '.join(m['mesh'] for m in data['meshes'] if m['source']==s['title'])] for s in data['sources']]))
    sec('09　质量门与后续','''<p>本轮开发检查通过 Unity 安装目录自带的 Roslyn 编译运行时和编辑器程序集。历史四类入口各读取一个预览样本。内存测试覆盖合法消息链、任务隔离、未来测量、晚到父消息、真实 ID 与类别注入拒绝、历史原图裁剪往返、旋转遮挡盒。修复历史归档没有 protocol_id 时的派生兼容问题。用历史轮换 B 原始数据在内存中复核 R 首帧分类、T 连续五帧运动理解和 S 首帧区域评估，并用临时任务状态检查新增监督字段可通过 Schema。测试包未写入正式数据。</p>
    <p class="note">暂缓正式采集。须核实新截图、首帧子集与后续首见、转向和遮挡、任务日志、RGB 方向与色彩、掩膜边缘、同步与写盘排空，以及安全联锁记录。任何失败都保留原始航次。尚未进行完整回归、长时压测、模型训练或基准评测。</p>''')
    manifest_path=ROOT/'Docs/Role14/PortFiles.json'
    if manifest_path.is_file():
        manifest=read(manifest_path)
        files=[[k,kind,digest(ROOT/k)] for k,kind in manifest.items() if (ROOT/k).is_file()]
        sec('10　文件清单与 SHA-256',table('工程相对路径 操作 SHA-256',files))
    else:
        files=[]
        sec('10　文件清单与 SHA-256','<p class="note">未找到 Docs/Role14/PortFiles.json。</p>')
    dest=out/'HMR-USV-Role14-Port-Implementation-Report.html'
    dest.write_text(''.join(page)+'</main></html>',encoding='utf8')
    (out/'sha256.json').write_text(encode(dict(files=files,report=digest(dest),source_mission=view.mid)),encoding='utf8')
    print(dest)
if __name__=='__main__':main()

