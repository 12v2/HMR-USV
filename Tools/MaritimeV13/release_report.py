"""Evidence report for the frozen 2026-12-15 release. Refuses other versions or datasets."""
from common import *
import argparse,base64
from html import escape
from itertools import chain
from integrity import verify_sums
p=argparse.ArgumentParser()
p.add_argument('dataset',type=arg('datasets'))
p.add_argument('output',type=arg('experiments',True))
p.add_argument('--project',type=Path,default=HOME.parent.parent)
args=p.parse_args()
ds=args.dataset.resolve()
pr=args.project.resolve()
data=ds
tools=pr/'Tools/MaritimeV13'
raw=paths().dataset_root(ds)
out=args.output.resolve()
check(not out.is_relative_to(raw) and not out.is_relative_to(ds) and not out.exists() and not out.with_suffix('.sha256').exists(),'new report outside data only')
q=read(ds/'Quality/statistics.json')
stats=q['summary'];audit=read(ds/'Quality/sources.json')
repro=read(ds/'Quality/reproducibility.json')
check(audit['snapshot_sha256']==repro['before']==repro['after']=='c025b4fdb10ca17273ca7109ad0b93a28bc00ca32c1f584ca72f3214bfd17915','wrong release')
check(stats['integrity']=='passed' and stats['frames']==14560 and stats['keyframes']==6966 and
      stats['events']==11858 and stats['manual_reviewed']==0 and stats['partition_status']=='not_assigned','not the frozen V1.3 release')
check(all(sha(ds/name)==value for name,value in repro['output_hashes'].items()),'release drift')
for d in [HOME,ds]:verify_sums(d,d/'SHA256SUMS')
files=lambda path:[(name,h)for h,name in (l.split('  ',1)for l in load(path/'SHA256SUMS').splitlines())]
mf=read(ds/'manifest.json')
missions=list(records(ds/'MissionMetadata/missions.jsonl'))
sources=audit['missions'];roles=list(BOATS.values())
names={r['scenario_id']:r['scene'] for r in missions}
N=stats['frames'];K=stats['keyframes']
fmt=lambda n:f'{n:,}' if type(n)==int else str(n)
pct=lambda a,b:f'{100*a/b:.2f}%'
def link(path,label,style=''):
    return f'<a class="{style}" href="{escape(path.as_uri())}">{escape(label)}</a>'
def table(headers,rows,wrap=-1):
    head=''.join(f'<th>{h}</th>'for h in headers.split('|'))
    body=''.join('<tr>'+''.join('<td'+(' class="wrap"'if i==wrap else '')+'>'+fmt(v)+'</td>'for i,v in enumerate(row))+'</tr>'for row in rows)
    return f'<div class="scroll"><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>'
def bar(n,total):return f'<span class="bar"><span style="width:{n/total:.3%}"></span></span>{pct(n,total)}'
def split(a,b,s='十场景短航次',l='S01 长航次'):
    return f'<div class="split"><i style="width:{a/(a+b):.3%}"></i><b style="flex:1"></b></div><div class="legend"><span>{s}　{a:,} · {pct(a,a+b)}</span><span>{l}　{b:,} · {pct(b,a+b)}</span></div>'
def call(body,w=False):return '<div class="call'+(' warn'if w else '')+'">'+body+'</div>'
def det(title,body):return '<details><summary>'+title+'</summary>'+body+'</details>'
def lab(n):return f'<code>{escape(n)}</code>'
def render(label,f,oid):
    target=f.get('target') or f['labels'][oid]
    xy=target['bbox_xyxy'];file=raw/f['image_ref']
    pic=base64.b64encode(file.read_bytes()).decode()
    w,h=map(int,(f['calibration']['width'],f['calibration']['height']))
    overlay=''
    if xy:
        x,y,x1,y1=xy
        overlay=f'<svg viewBox="0 0 {w} {h}"><rect x="{x}" y="{y}" width="{x1-x}" height="{y1-y}" fill="none" stroke="#52ffe1" stroke-width="{w/310:.2f}"/></svg>'
    detail=f'{target["visible_pixels"]:,} / {target["projected_pixels"]:,} 像素可见'
    return f'<figure><a class="photo" href="{file.as_uri()}" target="_blank" rel="noopener"><img alt="{label}" src="data:image/png;base64,{pic}">{overlay}</a><figcaption><b>{label}　#{f["frame_id"]}</b> · {w} × {h}<br>{detail}</figcaption></figure>'
blocks=[]
def add(key,title,content):
    blocks.append(f'<section id="{key}"><h2><span class="n">{len(blocks)+1:02d}</span>{title}</h2>{content}</section>')
part=lambda g:[r for r in sources if r['group']==g]
cats={'legacy':'V1 历史归档','survey':'V1.2 十场景短航次','endurance':'V1.2 长航次','interlocked':'安全联锁记录','superseded':'已由后续采集替代','stopped':'受控停止','unregistered':'未登记航次'}
source_rows=[]
for k,title in cats.items():
    bucket=part(k)
    source_rows.append((title,len(bucket),sum(i['onboard']for i in bucket),sum(i['rgb'].get('Overview',0)for i in bucket),
                        sum(i['onboard']for i in bucket if i['included']),sum(i['files']for i in bucket)))
source_rows.append(('<b>合计</b>',*[sum(r[i]for r in source_rows)for i in range(1,6)]))
add('inventory','原始数据与纳入范围',
    '<p>清点 V1 和 V1.2 的全部 Mission 目录，再核对 V1.2 采集清单、原始哈希、质量报告与角色链。只纳入清单中完成、无联锁及无复核警告的正式短航次与长航次。俯视图保留在原目录，艇载样本只引用三艇相机。</p>'+
    table('来源|航次|艇载 RGB|俯视 RGB|纳入 RGB|航次文件',source_rows)+
    '<h3>纳入帧的来源</h3>'+split(2560,12000)+
    call('<b>采样集中于同一布局。</b> S01 短航次和 5、15、30 分钟长航次共用种子 23642。长航次降低了相机分辨率与频率。连同短航次，S01 占入选关键帧的 '+pct(q['scene']['S01']['kept'],K)+'。下表把长短航次分开，避免按帧数推断场景多样性。',True)+
    link(data/'manifest.json','打开数据清单','btn')+link(data/'Quality/sources.json','查看逐航次依据')+'　'+link(tools/'README.md','复现与读取说明'))
criteria=['本航次本艇第一次可见，可同时发现多个目标','可见像素 ≥ 100，可见比 ≥ 80%，无截断。作为几何清晰度候选','距离 ≥ 85 m，可见像素占画面 ≤ 0.2%','可见目标距离 < 40 m',
'平面速度 ≥ 0.25 m/s，航向变化率 ≥ 3°/s','相邻帧平面速率变化的绝对值 ≥ 0.15 m/s²','仍可见且遮挡比例 ≥ 20%','投影像素 > 0 且可见像素为 0，无可见框','上次可见后有完全遮挡证据，当前帧再次可见',
'轨迹相交时间窗内，两目标在同艇画面共同可见','同一目标在至少两艇同一仿真刻可见','Hard / Extreme，或静态件 ≥ 20，或动态实例 ≥ 6','场景记录的能见度 ≤ 300 m','去除目标框后的海面候选带出现高对比亮斑，需人工判断','跨角色观测链锚点，或不可见间隔前后身份一致']
add('keys','关键帧筛选与多标签',
    '<p>按 Mission 和艇独立遍历。搜索、识别、跟踪分别每 4、4、3 秒取样，保留序列末帧、首次出现、首次清晰、完全遮挡边界、重现与跨角色锚点。普通变化候选最小间隔依次为 1.5、1.5、1 秒。共保留 3,838 张锚点和 3,128 张变化帧。</p>'+
    '<p>将 RGB 以 BOX 采样到 64 × 36，计算归一化平均绝对差。相邻帧差 ≤ 0.012 记为近似，与上次保留帧差 ≥ 0.075 触发变化候选。几何变化还包括框中心位移达图像对角线 6%、可见面积比达 1.65 倍、航向变化达 18° 或观察方位变化达 20°。</p>'+
    table('标签|原始命中帧|入选帧|其中短航次|自动判断依据',[(k+'　'+v,q['key'][k]['count'],q['key'][k]['kept'],q['key'][k]['survey'],criteria[i])for i,(k,v) in enumerate(KEYS.items())],4)+
    '<p class="sub">各标签按帧去重，同一帧可有多个标签。K14 在画面高度 51% 至 87% 的采样带内排除已标目标框，亮度至少 215、超过带内中位数至少 85、亮点比例至少 0.4%。浪花、云层或岸线也可能触发。</p>'+
    link(data/'Keyframes/frames.jsonl','关键帧索引')+'　'+link(data/'config.json','完整阈值配置'))
role_rows=[]
for b,role in BOATS.items():
    r=q['role'][role];name=DATASETS[b];s=q['dataset'][name]
    role_rows.append((b+'<br>'+lab(role),r['count'],r['kept'],bar(r['kept'],r['count']),q['role_group']['survey/'+b]['kept'],q['role_group']['endurance/'+b]['kept'],s['count']))
add('roles','三个角色的独立数据集',table('角色与艇|原始帧|关键帧|保留率|短航次关键帧|长航次关键帧|角色记录',role_rows)+
    '<p><b>环境搜索</b>　'+link(data/'EnvironmentSearchDataset/samples.jsonl','2,026 条帧级样本')+'。覆盖网格增长、扫描方向、远距小目标、多目标同时出现与首次发现分别保留。覆盖沿用仿真视锥网格记录。</p>'+
    '<p><b>目标识别</b>　'+link(data/'TargetRecognitionDataset/samples.jsonl','4,218 条可见目标样本')+'。在 1,743 张图像上按可见实例展开，按 45° 观察角、距离、像素面积、遮挡、截断与同类同屏情况保留变化。短航次 545 条，长航次 3,673 条。</p>'+
    '<p><b>目标跟踪</b>　'+link(data/'TargetTrackingDataset/keyframes.jsonl','3,197 个关键帧位置')+'。另存完整有序帧索引、逐目标轨迹与事件，将不可见前后、转弯、加减速和交叉保留在时间上下文中。</p>'+
    call('三类记录的计量单位分别是搜索帧、可见目标和跟踪帧。角色数据通过 temporal_ref 和原帧编号回到完整传感器记录，原始 RGB 不复制。'))
scene_counts=[]
for file in ['EnvironmentSearchDataset/samples','TargetRecognitionDataset/samples','TargetTrackingDataset/keyframes','MultiViewCorrespondenceDataset/observations']:
    scene_counts.append(Counter(r['scenario_id']for r in records(ds/(file+'.jsonl'))))
rows_scene=[]
for sc,s in q['scene'].items():
    m=next(r for r in missions if r['scenario_id']==sc and r['group']=='survey')
    kept=q['mission'][m['mission_id']]['kept']
    rows_scene.append((sc+' '+escape(names[sc]),s['count'],s['kept'],bar(kept,256),*[c[sc]for c in scene_counts]))
def bygroup(key):
    return table('条件|原始帧|入选帧|保留率',[(k,v['count'],v['kept'],pct(v['kept'],v['count']))for k,v in q[key].items()])
add('scenes','场景、光照与天气',
    '<p>每类场景的正式短航次为 32 秒，各有 256 张艇载图。短航次合计 2,560 张，入选 896 张，保留率 35.00%。表中 S01 计数含三次长航次，保留率列统一只看短航次。</p>'+
    table('场景|原始帧|入选帧|短航次保留率|搜索帧|识别目标|跟踪帧|多视角组',rows_scene)+
    '<div class="two"><div><h3>光照</h3>'+bygroup('lighting')+'</div><div><h3>天气</h3>'+bygroup('weather')+'</div></div>'+
    det('逐航次采样与种子',table('场景|航次标识|种子|时长 s|目标|原始帧|关键帧',[(r['scenario_id'],link(raw/Path(r['config_ref']).parent/'mission_report.json',r['mission_id'][8:27]),r['seed'],int(r['duration_s']),r['targets'],q['mission'][r['mission_id']]['count'],q['mission'][r['mission_id']]['kept']) for r in missions])))
def distribution(metric,lookup):
    return table('类别|目标帧|可见|入选且可见|识别条目',[(lab(k),r['count'],r['visible'],r['retained_visible'],q[lookup].get(k,{}).get('count',0))for k,r in sorted(q[metric].items(),key=lambda p:-p[1]['count'])])
def subdist(metric,keys):
    return table('条件|目标帧|入选目标帧|入选且可见',[(desc,q[metric][s]['count'],q[metric][s]['kept'],q[metric][s]['retained_visible'])for s,desc in keys])
add('classes','船型、目标距离与遮挡',
    '<p>按一个艇载帧中的一个目标计一条，共 48,288 条，含暂时不可见的状态。21 类仿真目标含船舶和漂浮物。仿真类型、实际加载的视觉类别与后续人工细类各自保留。</p>'+
    distribution('simulator','recognition_simulator')+
    call('识别样本以 LargeContainer、WaterTaxi 和 SpeedBoat 为主。ContainerShip 有 198 次可见记录，但 USV_02 入选图中该类识别样本为 0。保留这一缺口，不用其他类别替代。',True)+
    det('查看视觉资产类别分布',distribution('appearance','recognition_classes'))+
    '<div class="two"><div><h3>距离分段</h3>'+subdist('distance',[('near','< 40 m'),('middle','40 至 < 85 m'),('far','≥ 85 m')])+'</div><div><h3>可见状态</h3>'+subdist('occlusion',[('visible','投影全部可见'),('partial','部分像素缺失'),('full','完全遮挡'),('no_projection','无投影')])+'</div></div>'+
    '<p class="sub">部分像素缺失包括小于 20% 的损失，按投影像素与可见像素计算。K07 采用更严格的损失门槛。自动类型和清晰标签均待人工核验。</p>')
families=['首次出现','目标转向','目标变速','遮挡区间','目标重现','多目标交互','多艇共同观测','环境变化与条件','新增搜索覆盖']
events=q['events']
add('events','九类事件与时间边界',
    '<p>共 11,858 条事件记录。按 Mission、观察艇、目标及事件类型记录起止 UTC、仿真刻、原 Frame ID、两端图像路径、可见状态和待复核标志。环境和区域事件不绑定单一目标。连续区间包含首尾两帧。</p>'+
    table('事件类别|短航次|长航次|记录数',[(link(data/'Events'/k/'events.jsonl',d)+'　'+lab(k),events[k].get('survey',0),events[k].get('endurance',0),events[k]['count']) for k,d in zip(EVENTS,families)])+
    '<p>163 次首次可见落在 46 张图中。变速包含 1,337 段加速和 1,536 段减速。遮挡包含 2,331 段部分遮挡和 59 段完全遮挡。452 次重现中，47 次有完全遮挡证据，405 次只确认中间无投影。事件数和去重帧数分别报告。</p>'+
    call('<b>一次空间交叉，三条观察记录。</b> S08 的 DYN_04 和 DYN_03 分别约在 5.16 秒和 10.07 秒经过同一 XZ 交点。以已采轨迹线段求交，夹角正弦至少 0.5，通过时间差不超过 6 秒，前后各扩 1 秒。三艇共同可见的目标对分别命中 14、6、35 帧。不能据此认定发生碰撞。')+
    det('全部细分事件与来源组',table('类型|短航次|长航次|合计',[(k,v.get('survey',0),v.get('endurance',0),v['count'])for k,v in q['event_detail'].items()]))+
    '<small>轨迹转向和变速依据各艇时钟采样的场景真值，可跨不可见时段。同一目标的各艇事件不能相加当作独立物理事件。交叉接近、相向靠近与实际线段相交分开记录。</small>')
seqs=list(records(ds/'TemporalDataset/sequences.jsonl'))
seq=next(r for r in seqs if r['scenario_id']=='S09'and r['usv_id']=='USV_03')
examples=[r for r in records(ds/seq['frames_ref'])if r['frame_id']in (81,91,102)]
check([r['labels']['DYN_02']['state']for r in examples]==['visible','full','visible'],'incorrect trace')
add('temporal','完整时序与遮挡后重现',
    '<p>'+link(data/'TemporalDataset/sequences.jsonl','39 条有序视频流')+'保留全部 14,560 张原图引用。USV_03 的 7,600 张连续图像构成 '+link(data/'TargetTrackingDataset/sequences.jsonl','57 条航次内目标轨迹')+'，共 25,680 个目标时刻，其中完全遮挡 212、无投影 1,852。跨重放按实例标识去重后有 48 个标识。</p>'+
    table('相机|短航次分辨率|短航次频率|长航次分辨率|长航次频率|连续帧',
          [('USV_01','960 × 540','2 Hz','480 × 270','1 Hz',3640),('USV_02','1,920 × 1,080','1 Hz','768 × 432','1 Hz',3320),('USV_03','800 × 450','5 Hz','400 × 226','2 Hz',7600)])+
    '<h3>S09　USV_03 跟踪 DYN_02</h3><div class="three">'+''.join(render(h,f,'DYN_02')for h,f in zip(['可见 · 16.0 s','完全遮挡 · 18.0 s','重现 · 20.2 s'],examples))+'</div>'+
    '<p>第 82 至 101 帧连续 20 帧完全遮挡。第 91 帧仍有 580 个投影像素，可见像素为零，因此没有可见框。第 102 帧关联回同一物理实例，保留 K09 和 K15。点击画面打开原始 PNG，青色线框仅叠加在本报告。</p>'+
    '<small>'+lab(seq['mission_id'])+'　'+link(data/seq['frames_ref'],'查看逐帧记录')+'</small>')
mv=next(r for r in records(ds/'MultiViewCorrespondenceDataset/observations.jsonl') if r['scenario_id']=='S08' and r['target_id']=='DYN_01'and r['simulation_tick']==1000)
check(len(mv['views'])==3 and len({v['timestamp_utc'] for v in mv['views']})==1,'view linkage')
add('views','同刻多视角与跨角色链',
    '<h3>S08　DYN_01 · 20.0 s · simulation_tick 1000</h3><div class="three">'+''.join(render(v['usv_id'],v,'DYN_01')for v in mv['views'])+'</div>'+
    f'<p>原始曝光时间 {lab(mv["timestamp_utc"])}，三个原始帧号分别为 41、21、101，记录的最大观测方位差为 {mv["maximum_aspect_difference"]:.2f}°。用航次、原时刻、Target ID 和实例 ID 共同匹配。每个视角可取回内外参、真值位置、四元数、可见像素、框与掩码。</p>'+
    table('对应关系|短航次|长航次|合计',[(link(data/'MultiViewCorrespondenceDataset/observations.jsonl','同刻共同可见'),1105,8429,9534),(link(data/'MultiViewCorrespondenceDataset/role_chains.jsonl','发现 → 清晰观测 → 持续跟踪'),28,9,37)])+
    '<p>其中 7,411 组为三艇同刻观测，2,123 组为两艇同刻观测。705 条共同观测区间按目标、观察者集合及共同采样周期合并。37 条跨角色链按先后时刻串联，不表示实际执行了通信交接。</p>')
add('human','人工语义复核',
    call('<b>人工复核进度　0 / 6,966（0%）</b>　所有任务与事件初始状态均为 pending。当前冻结版没有导入任何人工结果。',True)+
    '<p>页面按场景、艇、关键帧标签与长短航次筛选，自动建议和空白人工表单分开。每个目标可填类别、细分类、属性、行为、可见性、遮挡程度、截断。全帧记录清晰度、环境、天气、光照和风险。</p>'+
    '<p>保存后定期导出 JSONL，保存在独立工作目录。浏览器本地空间有限，不能作为唯一存档。导出的记录含复核人、UTC、任务与帧标识，校验会拒绝未知或重复任务、错误目标集合以及非人工来源。确认或修正计入已解决，存疑单列。</p>'+
    link(data/'ManualReview/Review.html','打开本地人工复核页 ↗','btn')+link(data/'ManualReview/response.schema.json','响应 Schema')+'　'+link(tools/'README.md','校验与导出说明'))
add('quality','数据质量与使用边界',
    table('检查|结果|方法',[
        ('RGB 解码与曝光','14,560 张通过','原始 PNG 全量解码，核对宽高。缩略图均值低于 6、高于 249 或标准差低于 2 的告警为 0。'),
        ('文件完全重复','0 / 14,560','按艇载 PNG 原始文件 SHA-256 去重。'),
        ('相邻图像近似','1,102 / 14,521 · '+pct(1102,14521),'按同一航次和同一艇相邻帧计算。跟踪艇贡献 1,000 对，全部原帧仍可访问。'),
        ('时序与同步','39 / 39 条连续','逐帧核对原始帧号、相机频率、仿真刻及 UTC。未按不同频率的相同数组下标配对。'),
        ('姿态、类别和可见状态','48,288 条已对齐','对照原始位置、四元数、速度、框、可见像素与掩码路径。未进行人工像素级正确性复判。'),
        ('多视角和角色链','9,534 + 37','逐观测验证时间、实例、角色、本艇原图、标定、目标状态及顺序。'),
        ('事件区间','11,858 条通过','校验唯一 ID、首尾时间和原帧引用，核对区间连续性及共同观测数量。'),
        ('人工接口','6,966 条路径可解析','9 个 Python 回归用例通过。以 Node 内存页面对象测试筛选、框、表单和缺图处理，未冒充真人复核。'),
        ('数据划分','未分配','仅生成 10 个约束组。按航次、场景、相同布局种子和实例传递绑定，所有 partition 为 null。')
    ],2)+
    call('只有 inputs 中经过原工程信息访问规则校验的本艇当前 RGB 可作为当前帧观测。几何真值、关键帧选择结果、事件、跨艇关联和未来时序全部用于离线标注。未运行模型、训练、泛化验证或 Benchmark。')+
    link(data/'Quality/statistics.json','完整统计')+'　'+link(data/'Quality/tests.json','测试日志')+'　'+link(data/'SplitMetadata/policy.json','划分约束'))
def notes(r):
    if r['halts']:return '、'.join(f'{a} @ {b}' for a,b in r['halts'].items())+'（仿真刻）'
    if r['error']:return escape(r['error'].splitlines()[0].split('Exception: ')[-1])
    if r['group']=='unregistered':return link(data/'Quality'/('unregistered_'+r['scenario_id']+'.json'),'独立复核通过，未进入原 V1.2 清单')
    return '原始状态为受控停止'
add('failures','失败、中断与其他未纳入航次',
    '<p>42 个航次中纳入 13 个，其余 29 个航次全部保留在原路径。排除清单涵盖 V1 的 13 个航次、7 个历史联锁航次、6 个被替代航次、1 个登记在册的受控停止航次和 2 个未登记航次。</p>'+
    table('场景与组别|状态|秒|艇载帧|原因或证据',[(r['scenario_id']+' · '+link(raw/r['source']/'mission_report.json',cats[r['group']]),r['status'],r['seconds'],r['onboard'],notes(r))for r in sources if r['halts'] or r['status']!='Completed' or r['group']=='unregistered'],4)+
    '<p>联锁航次的采集程序可报告 Completed，仍保留其原始停止原因。未将其归入正式采集。S09 中断的 718 个仿真步及 S06 新增的 1,600 个仿真步已分别复核，结果存入派生目录。</p>'+
    link(data/'Quality/exclusions.jsonl','全部未纳入记录'))
add('integrity','原始数据完整性与复现',
    '<p>首次清点 41 个航次及复核目录，共 92,449 个文件。复查时多出 1 个未登记的 S06 航次，含 1,366 个文件。逐路径对比证实初始文件无丢失或哈希变化。将新增目录纳入完整清单后，再次核验全部 93,815 个文件，其中 93,679 个为航次文件，136 个为复核与索引文件。</p>'+
    '<p>38 个航次具有此前的哈希清单且匹配。V1 的两个 S10 航次及未登记的 S06、S09 共 4 个航次首次建立指纹，只能证实本次快照范围内的完整性。</p>'+
    table('核验环节|数量|结果',[
        ('原始文件与原索引',93815,'最终两份快照 SHA-256 全部相同'),
        ('独立特征提取',repro['final_feature_files'],'两次重新解码，缓存按文件匹配'),
        ('派生文件',repro['verified_outputs'],'两次输出逐字节一致，含复核页面和统计，不含封装证据与报告'),
        ('原清单与扩充清单',13,'选入 Mission 不变，所有角色样本、时序及事件一致')],2)+
    '<p>完整源清单的 SHA-256<br>'+lab(repro['after'])+'</p>'+
    link(data/'Quality/sources.sha256','逐源文件哈希')+'　'+link(data/'Quality/reproducibility.json','两次构建对照')+'　'+link(tools/'README.md','复现命令'))
toolset=files(HOME);outputs=files(ds)
groups=Counter((n.split('/')[0] if '/' in n else '根目录')for n,h in outputs)
def listing(records_,root):
    return table('相对路径|SHA-256',[(link(root/n,n),lab(h)) for n,h in records_],1)
add('files','新增文件与 SHA-256',
    '<p>本次使用统一存储配置，版本数据、角色入口和实验报告分区存放。原 Unity 代码、场景、协议、旧版工具和原始 Mission 保留原位。两个清单均不自哈希。</p>'+
    table('范围|文件数|清单 SHA-256',[(link(tools/'SHA256SUMS','离线工具'),len(toolset),lab(sha(HOME/'SHA256SUMS'))),
                  (link(data/'SHA256SUMS','独立派生数据'),len(outputs),lab(sha(ds/'SHA256SUMS')))],2)+
    det('工具、规则和复核页面源文件',listing(toolset,tools))+
    det('按目录查看派生文件',table('目录|清单内文件数',sorted(groups.items())))+
    det('全部派生文件与摘要',listing(outputs,data))+
    '<p>原工程复用 input_policy.py，SHA-256 为 '+lab(mf['policy_sha256'])+'。</p>'+
    link(out.with_suffix('.sha256'),'报告本身的 SHA-256')+'　'+link(data,'打开派生目录')+'　'+link(tools,'打开工具目录'))
nav=[('inventory','数据来源'),('keys','关键帧'),('roles','角色'),('scenes','场景'),('classes','目标'),('events','事件'),('temporal','时序'),('views','多视角'),('human','人工复核'),('quality','质量'),('failures','排除记录'),('integrity','复现'),('files','文件')]
toc=''.join(f'<a href="#{a}">{b}</a>'for a,b in nav)
kpi=''.join(f'<div><strong>{v}</strong><span>{t}</span></div>' for v,t in [('14,560','纳入艇载 RGB'),('6,966','唯一关键帧'),(pct(K,N),'关键帧保留率'),('57','航次内目标轨迹'),('9,534','同刻多视角组')])
css=load(HOME/'release.css')
html=f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>HMR-USV Maritime V1.3 · 数据整理与复核报告</title><style>{css}</style></head>
<body><header><div><div class="eyebrow">HMR-USV　 /　 MARITIME V1.3　 /　 2026.12.15</div>
<h1>多无人艇海事影像数据整理报告</h1><p>10 类海域　·　13 个采集航次　·　39 条艇载时序　·　原始文件复核通过　·　人工语义复核待开展</p>
<div class="kpis">{kpi}</div></div></header><nav><div>{toc}</div></nav>
<main>{''.join(blocks)}</main><footer>HMR-USV　·　Maritime V1.3　 /　 离线整理版　·　原始图片与本地数据保留原路径引用。</footer></body></html>"""
with create(out)as f:f.write(html)
with create(out.with_suffix('.sha256'))as f:f.write(sha(out)+'  '+out.name+'\n')
print(out,sha(out),out.stat().st_size)

