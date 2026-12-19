using System;
using System.Linq;
using System.IO;
using UnityEngine;

namespace HmrUsv {
    // Role code receives anonymous measurements, never simulation identities.
    internal sealed partial class RoleChannel {
        [Serializable] class Cue {
            public float x,z,vx,vz;
            public int sample;
            public string candidate,result;
        }
        [Serializable] class Event {
            public string mission_id,scenario_id,usv_id,role_id,task_id,event_id,parent_event_id,
                correlation_id,protocol_id,local_track_id,source_type,event_type,completion_status,action;
            public int simulation_tick,frame_id,measurement_tick,rgb_tick;
            public float estimated_range,relative_heading,gimbal;
            public long timestamp_ns;
            public Cue observation;
            public int[] candidate_bbox;
            public string bbox_source;
        }
        internal struct Hit {public Vector2 pos,vel;public int sample;}
        sealed class Agent {
            public string state="INITIALIZE",correlation="",parent="",local="";
            public int serial,started,observations,misses,stage,lastUpdate,requestTick,lastReportTick=-10000,completedTick=-10000;
            public Vector2 lastReportedPos;
            public float yaw,range,bearing,approachYaw;
            public bool valid,hasCue,handoff;
            public string ackParent="";
            public Cue cue;
            public StreamWriter log;
            public int[] box;
            public void Accept(Packet p,int tick){
                var data=JsonUtility.FromJson<Cue>(p.payload);
                if(data.sample>tick || !float.IsFinite(data.x+data.z+data.vx+data.vz))throw new InvalidDataException("Noncausal cue");
                if(p.message_type=="HANDOFF_ACK"||p.message_type=="HANDOFF_FAILED"){
                    if(p.correlation_id==correlation){state=p.message_type=="HANDOFF_ACK"?"RETURN_TO_PATROL":"HANDOFF_FAILED";completedTick=tick;}
                    return;
                }
                if(p.message_type=="HANDOFF_REQUEST"){handoff=true;ackParent=p.message_id;return;}
                if(p.message_type=="RECOGNITION_REQUEST" && stage>0 && stage<5)return;
                if(p.message_type=="RECOGNITION_REQUEST"||p.message_type=="TRACKING_REQUEST"){
                    misses=observations=0;valid=false;local="";
                }
                if(hasCue && p.message_type=="CANDIDATE_DISCOVERED")return;
                parent=p.message_id;correlation=p.correlation_id;cue=data;hasCue=true;
                if(p.message_type=="RECOGNITION_REQUEST"){stage=1;state="RECEIVE_REQUEST";requestTick=tick;}
                if(p.message_type=="TRACKING_REQUEST"){stage=1;state="RECEIVE_TRACK_REQUEST";requestTick=tick;}
                if(p.message_type=="REACQUISITION_REQUEST"){stage=4;state="RESEARCH";requestTick=tick;}
            }
        }
        PortOptions opt;
        readonly Agent[] tasks={new Agent(),new Agent(),new Agent()};
        public bool Port=>opt!=null;
        public string Status(int i)=>tasks[i].state;
        public bool TrackingMeasurement=>tasks.Any(a=>a.valid &&
            (a.state=="ACQUIRE_TARGET"||a.state=="REACQUIRE"||a.state=="MAINTAIN_DISTANCE"||a.state=="TRACKING"));
        public bool HasLink(int i,int j,int tick)=>peers[i].inbox.Values.Any(x=>x.sender==peers[j].id && x.expiry_timestamp_ns>TimeNs(tick));
        public int Messages(int i)=>peers[i].inbox.Count;
        public int[] Box(int i)=>tasks[i].box;
        public Vector2? Marker(int i)=>tasks[i].valid?new Vector2(tasks[i].cue.x,tasks[i].cue.z):(Vector2?)null;
        public void Activate(PortOptions options,string root){
            opt=options;
            for(int i=0;i<3;i++){
                if(!peers[i].role.controller_observations.Contains("anonymous_radar"))throw new InvalidDataException("Radar not permitted");
                tasks[i].state=peers[i].role.role_id=="environment_search"?"PLAN_SEARCH":"STANDBY";
                tasks[i].log=new StreamWriter(Path.Combine(root,peers[i].id,"TaskEvents.jsonl")){AutoFlush=true};
            }
        }
        void SendTask(int i,string dest,string type,int tick,string utc,int frame,string result){
            var a=tasks[i];var ep=peers[i];var dst=peers.Single(x=>x.role.role_id==dest);
            if(!ep.role.allowed_actions.Contains(type)||!dst.role.allowed_messages.Contains(type))throw new InvalidDataException("Task ACL "+type);
            a.cue.result=result;
            string payload=JsonUtility.ToJson(a.cue);
            string id=mid+"/"+ep.id+"/task/"+(++a.serial);
            if(a.correlation=="")a.correlation=id;
            Transport(ep,dst,tick,utc,frame,id,payload,type,a.correlation,a.parent,"rule_based_estimate");
            a.parent=id;
        }
        public void Look(int i,int t,BoatConfig b,Camera camera){
            var a=tasks[i];float yaw=b.camera.yawDeg;
            if(b.role=="environment_search"){
                yaw-=opt.sweepDeg*Mathf.Cos(2*Mathf.PI*t/(50*opt.periodSeconds));
                if(a.stage==4)yaw=a.bearing;
            }else if(a.hasCue)yaw=Mathf.Clamp(a.bearing+(b.role=="target_recognition"?6*Mathf.Sin(t*.018f):0),-85,85);
            a.yaw=t==0?yaw:Mathf.MoveTowardsAngle(a.yaw,yaw,0.65f);
            camera.transform.localRotation=Quaternion.Euler(b.camera.pitchDeg,a.yaw,0);
        }
        public AvoidanceCommand Guide(int i,int t,float heading,AvoidanceCommand safety){
            var a=tasks[i];
            if(!Port || safety.enabled || !a.valid || t-a.lastUpdate>22 || (opt.guideMaxTick>0 && t>opt.guideMaxTick))return safety;
            string r=peers[i].role.role_id;
            if(r=="environment_search" || a.stage!=2)return safety;
            return new AvoidanceCommand{enabled=true,steer=true,speedLimit=a.range<opt.approachRange?.6f:2.3f,
                headingDeg=a.approachYaw+Mathf.Clamp(Mathf.DeltaAngle(a.approachYaw,heading+a.bearing),-8,8)};
        }
        public void Sense(int i,int t,string utc,BoatConfig b,BoatLog log,Hit[] hits,string action){
            var a=tasks[i];var ep=peers[i];var r=ep.role.role_id;
            bool search=r=="environment_search",recognize=r=="target_recognition";
            int frame=log.Counts.rgb;
            if((frame==0 && opt.Images) || t%10!=0)return;
            if(recognize && a.stage==5 && t-a.completedTick>=opt.recognitionResetTicks){
                a.stage=0;a.state="STANDBY";a.hasCue=false;a.valid=false;a.local="";a.box=null;a.parent="";a.correlation="";
            }
            bool rescan=search && a.stage==1 && t-a.lastReportTick>=opt.searchReportCooldownTicks;
            if(a.hasCue){
                var estimate=new Vector2(a.cue.x,a.cue.z)-log.Measured;
                a.bearing=Mathf.DeltaAngle(log.Yaw,Mathf.Atan2(estimate.x,estimate.y)*Mathf.Rad2Deg);
            }
            var self=log.Measured;float heading=log.Yaw;
            Vector2 predicted=Vector2.zero;
            if(a.hasCue && !rescan)predicted=new Vector2(a.cue.x,a.cue.z)+new Vector2(a.cue.vx,a.cue.vz)*((t-a.cue.sample)*.02f);
            float best=float.MaxValue;
            Hit? match=null;
            foreach(var h in hits){
                var d=h.pos-self;
                if(h.sample>t||d.magnitude>opt.range||h.vel.magnitude<.45f)continue;
                float az=Mathf.Atan2(d.x,d.y)*Mathf.Rad2Deg;
                if(Mathf.Abs(Mathf.DeltaAngle(az,heading+a.yaw))>opt.scanArc*.5f)continue;
                if(rescan && Vector2.Distance(h.pos,a.lastReportedPos)<=opt.associationGate)continue;
                float score=a.hasCue && !rescan?(predicted-h.pos).magnitude:d.magnitude;
                if(a.hasCue && !rescan && score>opt.associationGate)continue;
                if(score<best){best=score;match=h;}
            }
            bool newContact=false;
            a.valid=match.HasValue && (search||a.stage>0);
            a.box=null;
            if(a.valid){
                var h=match.Value;
                var d=h.pos-self;a.range=d.magnitude;
                a.bearing=Mathf.DeltaAngle(heading,Mathf.Atan2(d.x,d.y)*Mathf.Rad2Deg);
                if(rescan){newContact=true;a.parent="";a.correlation="";a.local=ep.id+"-L"+t;}
                a.cue=new Cue{x=h.pos.x,z=h.pos.y,vx=h.vel.x,vz=h.vel.y,sample=h.sample,candidate=a.hasCue&&!rescan?a.cue.candidate:"cue-"+t};
                a.hasCue=true;a.lastUpdate=t;
                // Bound the complete approach relative to the first measured course. Do not add another turn every tick.
                if(a.local==""){a.approachYaw=heading;a.local=ep.id+"-L"+t;}
                var cam=b.camera;
                Quaternion camWorldRot=log.Attitude*Quaternion.Euler(cam.pitchDeg,a.yaw,0);
                Vector3 camPos=new Vector3(self.x,log.Altitude,self.y)+log.Attitude*cam.localPosition;
                Vector3 worldDelta=new Vector3(h.pos.x,1.5f,h.pos.y)-camPos;
                Vector3 localDir=Quaternion.Inverse(camWorldRot)*worldDelta;
                if(localDir.z>1f){
                    float f=0.5f*cam.height/Mathf.Tan(cam.verticalFovDeg*Mathf.Deg2Rad*0.5f);
                    int x=(int)(cam.width*0.5f+f*(localDir.x/localDir.z));
                    int y=(int)(cam.height*0.5f-f*(localDir.y/localDir.z));
                    int pad=Mathf.CeilToInt(f*7f/Mathf.Max(5f,localDir.z));
                    if(x>=0&&x<cam.width&&y>=0&&y<cam.height){
                        int x0=Math.Max(0,x-pad),y0=Math.Max(0,y-pad);
                        int x1=Math.Min(cam.width,x+pad),y1=Math.Min(cam.height,y+pad);
                        if(x0<x1&&y0<y1)a.box=new[]{x0,y0,x1,y1};
                    }
                }
                a.observations++;a.misses=0;
            }else if(a.hasCue)a.misses++;
            if(search){
                if(a.stage==0 && t>0)a.state="PATROL";
                if(a.valid && (a.stage==0 || newContact)){
                    a.stage=1;a.state="REPORT_CANDIDATE";a.parent="";a.correlation="";
                    a.lastReportTick=t;a.lastReportedPos=new Vector2(a.cue.x,a.cue.z);
                    SendTask(i,"target_recognition","CANDIDATE_DISCOVERED",t,utc,frame,"moving_contact");
                    SendTask(i,"target_recognition","RECOGNITION_REQUEST",t,utc,frame,"unclassified");
                }else if(a.stage==1)a.state="CONTINUE_SEARCH";
                if(a.stage==4 && a.valid){a.stage=1;a.state="REDISCOVERED";
                    a.lastReportTick=t;a.lastReportedPos=new Vector2(a.cue.x,a.cue.z);
                    SendTask(i,"target_recognition","RECOGNITION_REQUEST",t,utc,frame,"recheck");}
            }else if(recognize && a.stage>0 && a.stage<5){
                if(a.valid && a.stage==1){a.stage=2;a.started=t;a.state="APPROACH_CANDIDATE";}
                if(a.stage==2 && t-a.started>=80)a.state="CHANGE_VIEWPOINT";
                if(a.stage==2 && t-a.started>=160)a.state="OBSERVE_TARGET";
                if(a.stage==2 && a.valid && a.box!=null && t-a.started>=220){
                    a.stage=5;a.completedTick=t;a.state="REQUEST_TRACKING";
                    SendTask(i,"environment_search","RECOGNITION_RESPONSE",t,utc,frame,"moving_contact_type_unknown");
                    SendTask(i,"target_tracking","HANDOFF_REQUEST",t,utc,frame,"track_unclassified_contact");
                    SendTask(i,"target_tracking","TRACKING_REQUEST",t,utc,frame,"track_unclassified_contact");
                }else if(t-a.requestTick>450){
                    a.stage=5;a.completedTick=t;a.state="FAILED";
                    SendTask(i,"environment_search","RECOGNITION_RESPONSE",t,utc,frame,"insufficient_evidence");
                }
            }else if(!recognize && !search && a.stage>0){
                if(a.handoff && (a.valid||t-a.requestTick>=50)){
                    a.parent=a.ackParent;a.handoff=false;
                    SendTask(i,"target_recognition",a.valid?"HANDOFF_ACK":"HANDOFF_FAILED",t,utc,frame,a.valid?"local_measurement":"no_association");
                }
                if(a.valid){
                    a.state=a.stage==3?"REACQUIRE":a.stage==1?"ACQUIRE_TARGET":a.range<opt.approachRange?"MAINTAIN_DISTANCE":"TRACKING";
                    a.stage=2;
                    if(t%50==0)SendTask(i,"environment_search","TRACKING_UPDATE",t,utc,frame,"local_measurement");
                }else if(a.misses>=5 && a.stage!=3){
                    a.state="TEMPORARILY_LOST";a.stage=3;
                    SendTask(i,"environment_search","TRACKING_LOST",t,utc,frame,"no_association");
                    SendTask(i,"environment_search","REACQUISITION_REQUEST",t,utc,frame,"recheck");
                }else if(a.misses>30)a.state="TRACK_FAILED";
            }
            a.log.WriteLine(JsonUtility.ToJson(new Event{mission_id=mid,scenario_id=scenario,usv_id=ep.id,role_id=r,
                task_id=mid+"/port",event_id=ep.id+"/"+t,parent_event_id=a.parent,correlation_id=a.correlation,
                protocol_id=opt.protocol_id,source_type="simulated_radar_rule",event_type=a.state,
                completion_status=a.state.Contains("FAILED")?"failed":"observed",action=action,simulation_tick=t,frame_id=frame,
                measurement_tick=a.valid?a.cue.sample:-1,rgb_tick=frame>0?(frame-1)*(hz/b.camera.hz):-1,timestamp_ns=TimeNs(t),local_track_id=a.local,observation=a.valid?a.cue:null,estimated_range=a.range,
                relative_heading=a.bearing,gimbal=a.yaw,candidate_bbox=a.box,bbox_source="bearing_gate_unverified"}));
        }
    }
}
