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
            public string navigation_activity,view_policy,track_phase;
            public float view_pitch_deg,vertical_fov_deg;
            public int observation_age_ticks,sector_cells_sampled,sector_cells_total,assigned_cell;
            public double horizontal_speed_m_s;
            public long timestamp_ns;
            public Cue observation;
            public int[] candidate_bbox;
            public string bbox_source;
        }
        internal struct Hit {public Vector2 pos,vel;public int sample;}
        sealed class Agent {
            public Hit[] context;
            public string state="INITIALIZE",correlation="",parent="",local="";
            public int serial,started,observations,misses,stage,lastUpdate,requestTick,lastReportTick=-10000,completedTick=-10000;
            public Vector2 lastReportedPos;
            public float yaw,range,bearing,approachYaw,pitch,fov;
            public int assigned=-1,sampled;
            public int[] visits;
            public string viewPolicy="nominal";
            public Vector3 exposureOrigin;
            public Quaternion exposureRotation;
            public float exposureFov;
            public bool valid,hasCue,handoff;
            public string ackParent="",ackChain="",lastHandoff="";
            public int ackTick,requestSent=-1;
            public Cue cue;
            // Recent anonymous reports prioritize distinct contacts. Track memory is separate from packet IDs.
            public readonly Cue[] reports=new Cue[8];
            public int reportIndex;
            public Cue priorFix;
            public string priorLocal="";
            public float priorApproach;
            public bool Recent(Hit h,int memory,float gate){
                foreach(var c in reports){
                    if(c==null || h.sample<c.sample || h.sample-c.sample>memory)continue;
                    if((Forecast(c,h.sample)-h.pos).sqrMagnitude<=gate*gate)return true;
                }
                return false;
            }
            public bool SameTrack(Hit h,int ageLimit){
                if(priorFix==null || priorLocal=="" || h.sample<=priorFix.sample ||
                   h.sample-priorFix.sample>ageLimit)return false;
                float error=Vector2.Distance(Forecast(priorFix,h.sample),h.pos);
                float change=Vector2.Distance(h.vel,new Vector2(priorFix.vx,priorFix.vz));
                return error<=3f+.02f*(h.sample-priorFix.sample) && change<=1.5f;
            }
            public StreamWriter log;
            public int[] box;
            public void Accept(Packet p,int tick){
                var data=JsonUtility.FromJson<Cue>(p.payload);
                if(data.sample>tick || !float.IsFinite(data.x+data.z+data.vx+data.vz))throw new InvalidDataException("Noncausal cue");
                if(p.message_type=="HANDOFF_ACK"||p.message_type=="HANDOFF_FAILED"){
                    if(p.correlation_id==correlation){state=p.message_type=="HANDOFF_ACK"?"RETURN_TO_PATROL":"HANDOFF_FAILED";completedTick=tick;}
                    return;
                }
                // HANDOFF_REQUEST and TRACKING_REQUEST can arrive in either order.
                // A request starts its own association. Never acknowledge an older measurement.
                if(p.message_type=="HANDOFF_REQUEST" || p.message_type=="TRACKING_REQUEST"){
                    if(p.send_tick<requestSent || p.correlation_id==lastHandoff)return;
                    if(p.correlation_id!=correlation){
                        if(handoff)throw new InvalidDataException("Overlapping handoffs before acknowledgement");
                        if(stage==2 && local!="" && hasCue){
                            priorFix=cue;priorLocal=local;priorApproach=approachYaw;
                        }else{priorFix=null;priorLocal="";}
                        parent=p.message_id;correlation=p.correlation_id;cue=data;hasCue=true;
                        requestSent=p.send_tick;requestTick=tick;misses=observations=0;
                        stage=1;state="RECEIVE_TRACK_REQUEST";local="";valid=false;box=null;
                    }
                    if(p.message_type=="HANDOFF_REQUEST"){
                        handoff=true;ackParent=p.message_id;ackChain=p.correlation_id;ackTick=tick;
                    }
                    return;
                }
                if(p.message_type=="RECOGNITION_RESPONSE" || p.message_type=="TRACKING_UPDATE" ||
                   p.message_type=="TRACKING_LOST")return; // journal only, do not replace the active search cue
                if(p.message_type=="RECOGNITION_REQUEST" && stage>0 && stage<5)return;
                if(p.message_type=="RECOGNITION_REQUEST"){
                    misses=observations=0;valid=false;local="";
                }
                if(hasCue && p.message_type=="CANDIDATE_DISCOVERED")return;
                parent=p.message_id;correlation=p.correlation_id;cue=data;hasCue=true;
                if(p.message_type=="RECOGNITION_REQUEST"){stage=1;state="RECEIVE_REQUEST";requestTick=tick;}
                if(p.message_type=="REACQUISITION_REQUEST"){
                    stage=4;state="RESEARCH";requestTick=tick;local="";valid=false;box=null;observations=0;
                }
            }
        }
        PortOptions opt;
        SeaRegion region;
        internal bool Continuing=>Port && opt.continuousNavigation;
        internal struct Leg {
            public string reason;
            public Vector3 goal;
            public float speed;
        }

        // Only the assigned region, onboard GPS/IMU and recent anonymous fixes enter the leg request.
        internal bool NextLeg(int i,int tick,BoatLog sensor,int leg,int attempt,out Leg next){
            next=default;
            var a=tasks[i];
            string role=peers[i].role.role_id;
            bool search=role=="environment_search",track=role=="target_tracking";
            var pos=sensor.Measured;
            float yaw=sensor.Yaw;
            var center=new Vector2(region.x,region.y);
            float span=opt.legMeters;
            float side=(leg%2==0?1:-1);
            float desired=yaw+side*(search?18:9);
            float speed=search?opt.searchSpeed:opt.observeSpeed;
            string reason=search?"SearchSweep":"Patrol";
            if(Active && search && a.assigned>=0){
                var offset=Cell(a.assigned)-pos;
                desired=Mathf.Atan2(offset.x,offset.y)*Mathf.Rad2Deg;
                span=Mathf.Clamp(offset.magnitude,15,opt.legMeters);
                reason="SectorPatrol";
            }
            bool coast=Active && track && a.stage==2 && a.hasCue && tick-a.cue.sample<=opt.coastTicks;
            if(!search && a.hasCue && ((a.valid && tick-a.lastUpdate<=22)||coast) &&
               (opt.guideMaxTick<=0 || tick<=opt.guideMaxTick)){
                var v=new Vector2(a.cue.vx,a.cue.vz);
                var delta=new Vector2(a.cue.x,a.cue.z)+v*((tick-a.cue.sample)*.02f+2)-pos;
                float range=delta.magnitude;
                var radial=delta.normalized;
                var lateral=new Vector2(radial.y,-radial.x);
                float error=range-(Active && !track?opt.inspectionRange:opt.approachRange);
                // Match target velocity plus bounded range correction; recognition also seeks parallax.
                var direction=v+radial*Mathf.Clamp(error*.22f,-speed,speed);
                if(!track)direction+=side*lateral*speed*(Active?.85f:.55f);
                if(Active && track && Mathf.Abs(error)<3f)direction=v;
                if(direction.sqrMagnitude>.01f)desired=Mathf.Atan2(direction.x,direction.y)*Mathf.Rad2Deg;
                speed=Mathf.Clamp(direction.magnitude,.65f,opt.observeSpeed);
                reason=track?"FollowContact":"RecognitionPass";
            }
            float turn=Mathf.Clamp(Mathf.DeltaAngle(yaw,desired),-20,20);
            // Try alternative headings on either side of a blocked leg. The planner validates every proposal.
            if(attempt==1)turn=0;
            if(attempt==2)turn=turn>0?-18:18;
            if(attempt==3){turn=side*12;span*=.65f;}
            float angle=(yaw+turn)*Mathf.Deg2Rad;
            var goal=pos+span*new Vector2(Mathf.Sin(angle),Mathf.Cos(angle));
            if(Mathf.Abs(goal.x-center.x)>region.width*.5f || Mathf.Abs(goal.y-center.y)>region.height*.5f){
                float home=Mathf.Atan2(center.x-pos.x,center.y-pos.y)*Mathf.Rad2Deg;
                float sign=Mathf.Sign(Mathf.DeltaAngle(yaw,home));
                angle=(yaw+sign*(attempt%2==0?27:18))*Mathf.Deg2Rad;
                goal=pos+span*new Vector2(Mathf.Sin(angle),Mathf.Cos(angle));
                reason="ReturnSweep";
            }
            if(Active && search && (Mathf.Abs(goal.x-center.x)>region.width*.5f ||
                Mathf.Abs(goal.y-center.y)>region.height*.5f))return false;
            next=new Leg{goal=MovingPose.World(goal),speed=speed,reason=reason};
            return true;
        }
        readonly Agent[] tasks={new Agent(),new Agent(),new Agent()};
        public bool Port=>opt!=null;
        public string Status(int i)=>tasks[i].state;
        public bool TrackingMeasurement=>tasks.Any(a=>a.valid &&
            (a.state=="ACQUIRE_TARGET"||a.state=="REACQUIRE"||a.state=="MAINTAIN_DISTANCE"||a.state=="TRACKING"));
        public bool HasLink(int i,int j,int tick)=>peers[i].inbox.Values.Any(x=>x.sender==peers[j].id && x.expiry_timestamp_ns>TimeNs(tick));
        public int Messages(int i)=>peers[i].inbox.Count;
        public int[] Box(int i)=>tasks[i].box;
        public Vector2? Marker(int i)=>tasks[i].valid?new Vector2(tasks[i].cue.x,tasks[i].cue.z):(Vector2?)null;
        public void Activate(PortOptions options,string root,SeaRegion area){
            region=area;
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
        internal bool Active=>Continuing && opt.activeObservation && !opt.Baseline;

        // The noisy GPS fix measures the antenna. Both mounts are expressed in hull coordinates.
        static Vector3 Lens(BoatConfig b,BoatLog log)=>
            new Vector3(log.Measured.x,log.Altitude,log.Measured.y)+log.Attitude*(b.camera.localPosition-b.gps.localPosition);
        static Vector2 Forecast(Cue c,int tick)=>new Vector2(c.x,c.z)+new Vector2(c.vx,c.vz)*((tick-c.sample)*.02f);

        void Aim(Agent a,int t,BoatConfig b,BoatLog log,ref float yaw,ref float pitch,ref float fov){
            bool inspect=b.role=="target_recognition";
            int age=t-a.cue.sample;
            if(age<0 || age>opt.lostTicks || (!inspect && (a.stage==0 || a.stage==6)))return;
            var aim=Forecast(a.cue,t);
            var delta=new Vector3(aim.x,inspect?3.8f:(opt.visual!=null?3.4f:2f),aim.y)-Lens(b,log);
            var d=Quaternion.Inverse(log.Attitude)*delta;
            float range=Mathf.Max(1,new Vector2(d.x,d.z).magnitude);
            float az=Mathf.Atan2(d.x,d.z)*Mathf.Rad2Deg;
            a.viewPolicy=inspect?"frame_contact":"keep_contact";
            if(!inspect && a.stage!=1 && age>=opt.coastTicks){
                // Widen the bearing sweep around the last measurement, never query the actor.
                float s=(float)(age-opt.coastTicks)/(opt.lostTicks-opt.coastTicks);
                az+=Mathf.Sin((age-opt.coastTicks)*.045f)*Mathf.Lerp(4,28,s);
                a.viewPolicy="reacquisition_sweep";
            }else if(inspect){
                // Physical displacement changes aspect. The gimbal keeps a framing margin.
                float size=Mathf.Max(opt.framingHeight,opt.framingWidth*b.camera.height/b.camera.width);
                float need=2*Mathf.Atan2(size*.5f,range)*Mathf.Rad2Deg;
                fov=Mathf.Clamp(need,fov,Mathf.Max(opt.recognitionMaxFov,fov));
                if(a.stage==2 && t-a.started>=80 && t-a.started<160)
                    az+=Mathf.Clamp((fov-need)*.15f,0,3)*Mathf.Sin((t-a.started-80)*.03927f);
            }
            if(!inspect && opt.visual!=null && age<opt.coastTicks){
                // Anonymous observations only. Protect the primary contact first.
                var p=opt.visual;
                fov=Mathf.Clamp(Mathf.Max(2*Mathf.Atan2(opt.framingHeight*.72f,range)*Mathf.Rad2Deg,
                                           Mathf.Lerp(66,p.trackingFov,Mathf.InverseLerp(18,42,range))),
                                p.trackingFov,p.trackingMaxFov);
                float half=Mathf.Atan(Mathf.Tan(.5f*fov*Mathf.Deg2Rad)*b.camera.width/b.camera.height)*Mathf.Rad2Deg;
                float limit=Mathf.Clamp(half-6-Mathf.Atan2(opt.framingWidth*.55f,range)*Mathf.Rad2Deg,0,p.contextDegrees);
                float left=0,right=0;
                var eye=Lens(b,log);
                if(a.context!=null)foreach(var h in a.context){
                    if(h.sample>t || t-h.sample>opt.coastTicks)continue;
                    var at=h.pos+h.vel*((t-h.sample)*.02f);
                    var rel=Quaternion.Inverse(log.Attitude)*(new Vector3(at.x,eye.y,at.y)-eye);
                    float bearing=Mathf.DeltaAngle(az,Mathf.Atan2(rel.x,rel.z)*Mathf.Rad2Deg);
                    if(rel.magnitude>opt.range || Mathf.Abs(bearing)>half+limit)continue;
                    float margin=Mathf.Atan2(opt.framingWidth*.55f,rel.magnitude)*Mathf.Rad2Deg;
                    left=Mathf.Min(left,bearing-margin);right=Mathf.Max(right,bearing+margin);
                }
                az+=Mathf.Clamp((Mathf.Max(0,right-half+4)-Mathf.Max(0,-left-half+4))*.85f,-limit,limit);
            }
            pitch=Mathf.Clamp(-Mathf.Atan2(d.y,range)*Mathf.Rad2Deg,-12,16);
            yaw=Mathf.Clamp(az,-120,120);
        }

        public void Look(int i,int t,BoatConfig b,Camera camera,BoatLog log){
            var a=tasks[i];float yaw=b.camera.yawDeg;
            float pitch=b.camera.pitchDeg,fov=b.camera.verticalFovDeg;
            bool wide=opt.visual!=null && b.role=="target_tracking";
            if(wide)fov=opt.visual.trackingFov;
            a.viewPolicy="nominal";
            if(b.role=="environment_search"){
                yaw-=opt.sweepDeg*Mathf.Cos(2*Mathf.PI*t/(50*opt.periodSeconds));
                if(Active){
                    a.viewPolicy="sector_scan";
                    if(a.assigned>=0 && t>0){
                        var d=Cell(a.assigned)-log.Measured;
                        float az=Mathf.DeltaAngle(log.Yaw,Mathf.Atan2(d.x,d.y)*Mathf.Rad2Deg);
                        yaw=Mathf.Clamp(.76f*yaw+.24f*Mathf.Clamp(az,-90,90),-95,95);
                    }
                }
                if(a.stage==4)yaw=a.bearing;
            }else if(Active){
                if(a.hasCue)Aim(a,t,b,log,ref yaw,ref pitch,ref fov);
            }else if(a.hasCue)yaw=Mathf.Clamp(a.bearing+(b.role=="target_recognition"?6*Mathf.Sin(t*.018f):0),-85,85);
            if(capturePlan!=null)DirectView(i,t,b,ref yaw,ref fov);
            a.yaw=t==0?yaw:capturePlan!=null?Mathf.MoveTowards(a.yaw,yaw,capturePlan.panDegPerSec/hz):wide?Mathf.MoveTowards(a.yaw,yaw,1.05f):Mathf.MoveTowardsAngle(a.yaw,yaw,0.65f);
            a.pitch=t==0?pitch:Mathf.MoveTowards(a.pitch,pitch,.25f);
            a.fov=t==0?fov:Mathf.MoveTowards(a.fov,fov,.35f);
            camera.fieldOfView=a.fov;
            camera.transform.localRotation=Quaternion.Euler(a.pitch,a.yaw,0);
        }
        Vector2 Cell(int k){
            int n=opt.coverageGrid;
            int row=k/n,col=k%n;
            if(row%2==1)col=n-1-col;
            return new Vector2(region.x+region.width*((col+.5f)/n-.5f),
                               region.y+region.height*((row+.5f)/n-.5f));
        }

        // Use only the measured pose and commanded camera geometry. This is a footprint,
        // not evidence of unobstructed water; the independent visibility log stays offline.
        public void Exposure(int i,int tick,BoatConfig b,BoatLog log,string utc){
            if(!Active || tick%(hz/b.camera.hz)!=0)return;
            var a=tasks[i];
            a.exposureOrigin=Lens(b,log);
            a.exposureRotation=log.Attitude*Quaternion.Euler(a.pitch,a.yaw,0);
            a.exposureFov=a.fov;
            if(b.role!="environment_search"){RecordView(i,tick,log,utc);return;}
            if(a.visits==null)a.visits=new int[opt.coverageGrid*opt.coverageGrid];
            var rotation=Quaternion.Inverse(a.exposureRotation);
            float tan=Mathf.Tan(a.fov*.5f*Mathf.Deg2Rad);
            for(int k=0;k<a.visits.Length;k++){
                Vector3 d=rotation*(MovingPose.World(Cell(k))-a.exposureOrigin);
                if(d.z<=0 || d.magnitude>opt.range || Mathf.Abs(d.y)>tan*d.z ||
                   Mathf.Abs(d.x)>tan*d.z*b.camera.width/b.camera.height)continue;
                if(a.visits[k]++==0)a.sampled++;
            }
            a.assigned=PriorityCell(a,log.Measured,log.Yaw);
            RecordView(i,tick,log,utc);
        }
        int PriorityCell(Agent a,Vector2 position,float yaw){
            // Prefer unseen cells on reachable bearings. Alternate row order on ties.
            int best=-1;
            float score=float.PositiveInfinity;
            for(int k=0;k<a.visits.Length;k++){
                var d=Cell(k)-position;
                float error=Mathf.Abs(Mathf.DeltaAngle(yaw,Mathf.Atan2(d.x,d.y)*Mathf.Rad2Deg));
                if(d.magnitude<opt.legMeters*.5f)continue;
                float cost=(a.visits[k]==0?0:180+Mathf.Min(60,a.visits[k]))+
                    .42f*error+Mathf.Abs(d.magnitude-opt.legMeters)+k*.01f;
                if(cost<score){score=cost;best=k;}
            }
            return best;
        }

        // Return true once per lost episode, for the peer notification.
        static bool Gap(Agent a,int now,PortOptions settings){
            int age=now-a.cue.sample;
            if(a.stage==6 || age>settings.lostTicks){a.stage=6;a.state="TRACK_FAILED";}
            else if(a.stage==1){
                // Waiting for initial association is not a loss of an established track.
                if(now-(a.handoff?a.ackTick:a.requestTick)>=settings.acquireTicks){a.stage=6;a.state="TRACK_FAILED";}
                else a.state="RECEIVE_TRACK_REQUEST";
            }
            else if(age>=settings.coastTicks && a.stage!=3){
                a.stage=3;a.state="TEMPORARILY_LOST";return true;
            }else a.state=a.stage==3?"SEARCH_LAST_BEARING":a.stage==1?"RECEIVE_TRACK_REQUEST":"PREDICT_CONTACT";
            return false;
        }
        static void Confirm(Agent a,float range,bool active){
            bool resumed=active && a.stage==1 && a.local==a.priorLocal && a.local!="";
            a.state=a.stage==3?"REACQUIRE":a.stage==1 && !resumed?"ACQUIRE_TARGET":a.range<range?"MAINTAIN_DISTANCE":"TRACKING";
            a.stage=2;
        }
        string Phase(Agent a,int t){
            if(a.stage==0)return "standby";
            if(a.stage==6)return "expired";
            if(a.valid)return a.state=="REACQUIRE"?"reacquired":"measured";
            if(a.stage==1)return "acquiring";
            return t-a.cue.sample>=opt.coastTicks?"search":"coast";
        }

        internal bool RefreshLeg(int i,int tick,int elapsed){
            if(!Active || elapsed<(capturePlan!=null && peers[i].role.role_id=="target_recognition"?capturePlan.inspectRefreshTicks:opt.pursuitRefreshTicks))return false;
            var a=tasks[i];
            return peers[i].role.role_id!="environment_search" && a.stage==2 && a.valid &&
                   tick-a.cue.sample<=opt.coastTicks && (opt.guideMaxTick<=0 || tick<=opt.guideMaxTick);
        }

        public AvoidanceCommand Guide(int i,int t,float heading,AvoidanceCommand safety){
            var a=tasks[i];
            if(!Port || safety.enabled || !a.valid || t-a.lastUpdate>22 || (opt.guideMaxTick>0 && t>opt.guideMaxTick))return safety;
            string r=peers[i].role.role_id;
            if(r=="environment_search" || a.stage!=2)return safety;
            // On active missions the certified path owns steering, including the approach.
            // A new bearing is handled by the gimbal and the next validated role leg.
            return new AvoidanceCommand{enabled=true,steer=!Active,speedLimit=a.range<opt.approachRange?.6f:2.3f,
                headingDeg=a.approachYaw+Mathf.Clamp(Mathf.DeltaAngle(a.approachYaw,heading+a.bearing),-8,8)};
        }
        public void Sense(int i,int t,string utc,BoatConfig b,BoatLog log,Hit[] hits,string action,double horizontalSpeed){
            var a=tasks[i];var ep=peers[i];var r=ep.role.role_id;
            bool search=r=="environment_search",recognize=r=="target_recognition";
            int frame=log.Counts.rgb;
            if((frame==0 && opt.Images) || t%10!=0)return;
            if(opt.visual!=null && r=="target_tracking")a.context=hits;
            if(recognize && a.stage==5 && t-a.completedTick>=opt.recognitionResetTicks){
                a.stage=0;a.state="STANDBY";a.hasCue=false;a.valid=false;a.local="";a.box=null;a.parent="";a.correlation="";
            }
            bool rescan=search && a.stage==1 && t-a.lastReportTick>=(capturePlan?.reportIntervalTicks??opt.searchReportCooldownTicks);
            if(a.hasCue){
                var estimate=new Vector2(a.cue.x,a.cue.z)-log.Measured;
                a.bearing=Mathf.DeltaAngle(log.Yaw,Mathf.Atan2(estimate.x,estimate.y)*Mathf.Rad2Deg);
            }
            var self=log.Measured;float heading=log.Yaw;
            Vector2 predicted=Vector2.zero;
            if(a.hasCue && !rescan)predicted=Forecast(a.cue,t);
            bool tracking=!search && !recognize;
            bool expired=Active && tracking && a.hasCue && (a.stage==6 || t-a.cue.sample>opt.lostTicks);
            float best=float.MaxValue;
            Hit? match=null;
            foreach(var h in hits){
                var d=h.pos-self;
                if(h.sample>t||d.magnitude>opt.range||(!tracking || !Active || !a.hasCue) && h.vel.magnitude<.45f)continue;
                if(Active && (expired || t-h.sample>opt.coastTicks ||
                    (!search && a.hasCue && (h.sample<a.cue.sample || (a.observations>0 && h.sample==a.cue.sample)))))continue;
                float az=Mathf.Atan2(d.x,d.y)*Mathf.Rad2Deg;
                if(Mathf.Abs(Mathf.DeltaAngle(az,heading+a.yaw))>opt.scanArc*.5f)continue;
                if(rescan && Vector2.Distance(h.pos,a.lastReportedPos)<=opt.associationGate)continue;
                float score=a.hasCue && !rescan?(predicted-h.pos).magnitude:d.magnitude;
                if(Active && !search && a.hasCue){
                    // Match at measurement time, not delivery time. Penalize incompatible velocities.
                    float age=(h.sample-a.cue.sample)*.02f;
                    float gate=Mathf.Min(opt.associationGate,4f+age*1.5f);
                    float offset=Vector2.Distance(Forecast(a.cue,h.sample),h.pos);
                    if(offset>gate)continue;
                    score=offset+.45f*Vector2.Distance(h.vel,new Vector2(a.cue.vx,a.cue.vz));
                }
                if(a.hasCue && !rescan && score>opt.associationGate)continue;
                // Alternate distant and nearby candidates among eligible anonymous returns.
                if(capturePlan!=null && rescan && a.reportIndex%2==1)score=opt.range-d.magnitude;
                if(Active && rescan && a.Recent(h,opt.reportMemoryTicks,opt.associationGate))
                    score+=opt.range;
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
                if(Active && tracking && a.stage==1 && a.SameTrack(h,opt.coastTicks)){
                    a.local=a.priorLocal;a.approachYaw=a.priorApproach;
                }
                if(a.local==""){a.approachYaw=heading;a.local=ep.id+"-L"+t;}
                var cam=b.camera;
                Quaternion camWorldRot=Active?a.exposureRotation:log.Attitude*Quaternion.Euler(cam.pitchDeg,a.yaw,0);
                Vector3 camPos=Active?a.exposureOrigin:new Vector3(self.x,log.Altitude,self.y)+log.Attitude*cam.localPosition;
                int rgbTick=frame>0?(frame-1)*(hz/b.camera.hz):t;
                var atExposure=Active?h.pos+h.vel*((rgbTick-h.sample)*.02f):h.pos;
                Vector3 worldDelta=new Vector3(atExposure.x,1.5f,atExposure.y)-camPos;
                Vector3 localDir=Quaternion.Inverse(camWorldRot)*worldDelta;
                if(localDir.z>1f){
                    float f=0.5f*cam.height/Mathf.Tan((Active?a.exposureFov:cam.verticalFovDeg)*Mathf.Deg2Rad*0.5f);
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
                    if(Active)a.reports[a.reportIndex++%a.reports.Length]=a.cue;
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
                if(a.stage==2 && a.valid && a.box!=null && t-a.started>=(capturePlan?.inspectTicks??220)){
                    a.stage=5;a.completedTick=t;a.state="REQUEST_TRACKING";
                    SendTask(i,"environment_search","RECOGNITION_RESPONSE",t,utc,frame,"moving_contact_type_unknown");
                    SendTask(i,"target_tracking","HANDOFF_REQUEST",t,utc,frame,"track_unclassified_contact");
                    SendTask(i,"target_tracking","TRACKING_REQUEST",t,utc,frame,"track_unclassified_contact");
                }else if(t-a.requestTick>450){
                    a.stage=5;a.completedTick=t;a.state="FAILED";
                    SendTask(i,"environment_search","RECOGNITION_RESPONSE",t,utc,frame,"insufficient_evidence");
                }
            }else if(!recognize && !search && a.stage>0){
                if(a.handoff){
                    if(a.correlation!=a.ackChain)throw new InvalidDataException("Handoff correlation changed");
                    bool confirmed=a.valid && a.cue.sample>=a.requestSent;
                    if(confirmed || t-a.ackTick>=(Active?opt.acquireTicks:50)){
                        a.parent=a.ackParent;a.handoff=false;a.lastHandoff=a.ackChain;
                        SendTask(i,"target_recognition",confirmed?"HANDOFF_ACK":"HANDOFF_FAILED",t,utc,frame,
                            confirmed?"local_measurement":"no_association");
                    }
                }
                if(a.valid){
                    Confirm(a,opt.approachRange,Active);
                    if(t%50==0)SendTask(i,"environment_search","TRACKING_UPDATE",t,utc,frame,"local_measurement");
                }else if(Active?Gap(a,t,opt):a.misses>=5 && a.stage!=3){
                    if(!Active){a.state="TEMPORARILY_LOST";a.stage=3;}
                    SendTask(i,"environment_search","TRACKING_LOST",t,utc,frame,"no_association");
                    SendTask(i,"environment_search","REACQUISITION_REQUEST",t,utc,frame,"recheck");
                }else if(!Active && a.misses>30)a.state="TRACK_FAILED";
            }
            a.log.WriteLine(JsonUtility.ToJson(new Event{mission_id=mid,scenario_id=scenario,usv_id=ep.id,role_id=r,
                task_id=mid+"/port",event_id=ep.id+"/"+t,parent_event_id=a.parent,correlation_id=a.correlation,
                protocol_id=opt.protocol_id,source_type="simulated_radar_rule",event_type=a.state,
                // Evaluation-only telemetry; never part of Cue or a control input.
                view_policy=a.viewPolicy,view_pitch_deg=a.pitch,vertical_fov_deg=a.fov,
                track_phase=Active && !search && !recognize?Phase(a,t):"",
                observation_age_ticks=a.hasCue?t-a.cue.sample:-1,
                sector_cells_sampled=a.sampled,sector_cells_total=a.visits?.Length??0,assigned_cell=a.assigned,
                horizontal_speed_m_s=horizontalSpeed,navigation_activity=horizontalSpeed<.03?"stationary":"underway",
                completion_status=a.state.Contains("FAILED")?"failed":"observed",action=action,simulation_tick=t,frame_id=frame,
                measurement_tick=a.valid?a.cue.sample:-1,rgb_tick=frame>0?(frame-1)*(hz/b.camera.hz):-1,timestamp_ns=TimeNs(t),local_track_id=a.local,observation=a.valid?a.cue:null,estimated_range=a.range,
                relative_heading=a.bearing,gimbal=a.yaw,candidate_bbox=a.box,bbox_source="bearing_gate_unverified"}));
        }
    }
}
