"""Compile the editable task dictionary to the public versioned contracts."""
from pathlib import Path
import json
ROOT=Path(__file__).resolve().parents[1]
REGISTRY=ROOT/'Configs/Instructions/INSTRUCTION_TEMPLATE_REGISTRY.json'
SCHEMA=ROOT/'Schemas/Role14/VLM_SUPERVISION_SCHEMA.json'
ROLES=dict(S='environment_search',R='target_recognition',T='target_tracking')
TASKS="""
S environment_understanding bool 当前交通目标是否分布在至少两个图像水平三等分区
S candidate_discovery bool 当前图像是否存在可见交通目标
S candidate_counting count 此刻可见的独立交通目标数量
S relative_direction sectors 当前候选中心所在的图像水平三等分区集合
S region_assessment ratio 任务区累计重复覆盖比例（海平面视锥网格）
S coverage_estimation ratio 任务区累计覆盖比例（海平面视锥网格）
S first_discovery count 本艇本航次在当前帧首次可见的目标数
S repeated_discovery count 本艇当前重新可见且先前已出现的目标数
S blind_region_assessment quadrants 任务区域累计覆盖低于一半的地理象限集合
S recognition_request request 此刻是否记录了本艇发出的识别请求
R vessel_classification text 唯一可见候选的审核类别，证据不足须拒识
R vessel_subcategory text 单一候选可辨识的船型子类别
R hull_color_recognition text 单一候选当前可见的船体颜色
R structure_recognition text 单一候选当前可见的船体结构
R attribute_recognition attrs 单一候选可确认的外观属性集合
R target_verification decision 单一候选的证据状态或拒识原因
R hard_negative_rejection decision 当前未见目标时应给出的拒识状态
R insufficient_evidence_rejection decision 当前候选证据是否支持分类或需要拒识
R unknown_class_rejection decision 候选是否超出已知类别，给出对应状态
R tracking_request request 此刻是否记录了本艇发出的跟踪请求
T identity_continuity bool 窗口内唯一目标是否持续可见
T motion_direction direction 同一目标中心在图像平面首末可见位置的水平移动方向
T movement_state movement 唯一目标中心的图像水平位移绝对值是否超过两像素
T turning_detection bool 唯一目标在窗口内相邻可见帧是否发生至少十度的航向变化
T trajectory_estimation pixels 唯一目标的可见中心序列（图像左上原点，右下为正，像素）
T occlusion_reasoning bool 唯一目标在窗口内是否出现完全遮挡
T target_loss bool 唯一目标是否由可见转为不可见并持续到窗口结束
T reacquisition bool 窗口内唯一目标在失去可见性后是否再次出现
T trajectory_prediction meters 唯一可见目标在未来{future}秒的世界平面位移（东、北，米）
T cross_usv_handoff messages 当前有效收件中请求跟踪或交接的消息类型集合
T tracking_failure bool 窗口内本艇跟踪任务是否进入失败状态
C recognition_request_decision request 存在有效重搜请求时本艇当前是否实际发送了识别请求
C recognition_response messages 当前有效收件中的识别响应消息类型集合
C target_confirmation messages 当前有效收件中明确确认目标的消息类型集合
C tracking_handoff messages 当前有效收件中的交接请求与回执类型集合
C tracking_lost_report messages 当前有效收件中的跟踪丢失报告类型集合
C reacquisition_request messages 当前有效收件中的重搜请求类型集合
C collaborative_recovery messages 当前有效收件中明确记录协同恢复的消息类型集合
"""
MESSAGES={'cross_usv_handoff':['HANDOFF_REQUEST','TRACKING_REQUEST'],
'recognition_request_decision':['REACQUISITION_REQUEST'],'recognition_response':['RECOGNITION_RESPONSE'],
'target_confirmation':['TARGET_CONFIRMED'],'tracking_handoff':['HANDOFF_REQUEST','HANDOFF_ACK','HANDOFF_FAILED'],
'tracking_lost_report':['TRACKING_LOST'],'reacquisition_request':['REACQUISITION_REQUEST'],
'collaborative_recovery':['COLLABORATIVE_RECOVERY']}
FRAMES=['请根据本艇可用观测，判断{q}。','值班记录需要填写以下内容。请报告{q}。','仅使用所给证据，回答关于{q}的问题。','请核对传感器记录并给出{q}。','为本次海事观测生成一项结构化结论。待核查的内容为{q}。']
def obj(**props):
    return dict(type='object',properties=props,required=list(props),additionalProperties=False)
def choices(*options):return dict(enum=list(options))
def many(values):return dict(type='array',items=choices(*values),uniqueItems=True)
def formats():
    text=dict(type='string',minLength=1,maxLength=120)
    point=dict(type='number',minimum=0)
    return dict(text=text,bool=dict(type='boolean'),request=dict(type='boolean'),
        sectors=many(['left','center','right']),count=dict(type='integer',minimum=0),
        ratio=dict(type='number',minimum=0,maximum=1),quadrants=many(['NE','NW','SW','SE']),
        decision=choices('no_target','abstain','occluded','non_target','unknown_class','annotation_conflict','invalid_candidate','classify'),
        direction=choices('left','right','stationary'),movement=choices('moving','stationary'),
        pixels=dict(type='array',items=obj(index=dict(type='integer',minimum=0),x=point,y=point),minItems=2),
        meters=obj(east=dict(type='number'),north=dict(type='number')),
        attrs=dict(type='object',minProperties=1,propertyNames=choices('mast','antenna','crane','fishing_equipment','container_stack','rescue_equipment','hull_color','hull_type','hull_structure','dominant_color','secondary_color','cabin','vessel_subcategory'),additionalProperties=text))
def compile_tasks():
    templates=[];schemas={}
    for line in TASKS.strip().splitlines():
        group,name,kind,q=line.split(' ',3)
        msg=MESSAGES.get(name,[])
        source='authorized_inbox' if kind=='messages' else 'controller_journal' if kind=='request' or name=='tracking_failure' else 'review_and_geometry' if group=='R' else 'simulation_geometry'
        history=group=='T' or name in ['region_assessment','coverage_estimation','first_discovery','repeated_discovery','blind_region_assessment']
        frame,unit={'pixels':('image_xy','px'),'meters':('world_xz','m'),'direction':('image_x','sign'),
            'movement':('image_x','state'),'ratio':('mission_grid','fraction'),'sectors':('image_x','thirds'),
            'quadrants':('mission_grid','quadrant'),'count':('image','objects')}.get(kind,('none','none'))
        value=many(msg) if kind=='messages' else formats()[kind]
        schemas[name]=obj(task={'const':name},unit={'const':unit},coordinate_system={'const':frame},
            result={'oneOf':[obj(status={'const':'ok'},value=value),obj(status=choices('abstain','unavailable'),value={'type':'null'})]})
        for j,pattern in enumerate(FRAMES):
            templates.append(dict(instruction_id=f'{name}.zh.{j+1}',template_family_id=f'zh.{j+1}',
                role_id=ROLES.get(group,'authorized_recipient'),group=group,task_type=name,task_definition=q,
                language='zh',instruction=('观察时段为{seconds}秒。' if history else '')+pattern.format(q=q),
                required_observations=['rgb','gps','imu'],required_history='window' if history else 'current',
                required_messages=msg,output_schema=name,supervision_source=source,
                eligibility_conditions=['authorized','evidence_required',kind],template_split='heldout' if j==4 else 'standard',template_version='1.0'))
    return templates,dict(**{'$schema':'https://json-schema.org/draft/2020-12/schema','$defs':schemas},oneOf=[{'$ref':'#/$defs/'+k} for k in schemas])
if __name__=='__main__':
    for p,d in zip([REGISTRY,SCHEMA],compile_tasks()):
        p.parent.mkdir(exist_ok=True,parents=True)
        p.write_text(json.dumps(d,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
