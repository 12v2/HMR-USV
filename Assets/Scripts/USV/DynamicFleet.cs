using System;
using System.Linq;
using System.Collections.Generic;
using System.IO;
using UnityEngine;

namespace HmrUsv
{
    public sealed class DynamicFleet:IDisposable
    {
        public readonly DynamicObstacleManager traffic;
        public readonly CollisionAvoidanceController[] agents=new CollisionAvoidanceController[3];
        public readonly List<RadarFix>[] fixes=new List<RadarFix>[3];
        public readonly AvoidanceRules rules;
        public readonly TrafficScene scene;
        public readonly float[] radii=new float[3];
        readonly PlannerSettings settings;
        public RevisionSettings revision {get;private set;}
        public SafetyAudit audit {get;private set;}
        public readonly ObservationStream[] streams=new ObservationStream[3];
        public void EnableRevision(RevisionSettings p){
            revision=p;
            audit=new SafetyAudit(p,world,planner.Routes.Select(r=>r.stats.hull).ToArray(),rules.buffer);
            for(int i=0;i<3;i++){
                streams[i]=new ObservationStream(i,unchecked(world.seed*37+i),p,rules);
                agents[i].EnableRevision(p);
            }
        }
        readonly ObjectRegistry world;
        readonly PlannerMission planner;
        public bool DecisionTick(int tick)=>tick%(50/rules.decisionHz)==0;
        public DynamicFleet(DynamicConfig config,TrafficScene scene,int variant,MissionConfig m,MotionProfiles motion,
            PlannerSettings settings,PlannerMission planner,ObjectRegistry map,UsvMotionController[] controllers,
            Transform parent=null,Transform model=null){
            this.settings=settings;this.scene=scene;this.planner=planner;world=map;rules=config.rules;
            var chart=new StaticChart(map.area_m/2,map.objects.Where(o=>o.kind=="obstacle" && o.Blocks &&
                (o.motion_state=="stationary" || o.motion_state=="region")).Select(o=>o.Footprint).ToArray());
            var flow=new UniformCurrent(motion.currentEast,motion.currentNorth);
            for(int i=0;i<3;i++){
                var hull=planner.Routes[i].stats.hull;
                radii[i]=hull.radius;
                agents[i]=new CollisionAvoidanceController(m.usvs[i],motion.boats[i],controllers[i],
                    settings,i,hull,chart,rules,flow,motion.seed+i,unchecked(map.seed*37+i));
                fixes[i]=new List<RadarFix>();
            }
            traffic=new DynamicObstacleManager(DynamicObstacleSpawner.Create(config,scene,map.seed,variant),map,parent,model);
        }

        // All observers sample the same committed epoch before any navigation changes.
        public void Observe(MotionState[] now){
            if(revision!=null && revision.Degraded){
                for(int i=0;i<3;i++){
                    var stream=streams[i];if(!stream.SampleAt(now[i].tick))continue;
                    foreach(var o in traffic.items)stream.Sense(now[i],o.object_id,o.state.position,o.state.velocity,
                        o.state.heading,o.type.length,o.type.width,false);
                    for(int j=0;j<3;j++)if(i!=j){
                        var b=settings.boats[j];
                        stream.Sense(now[i],b.id,MovingPose.Flat(now[j].position),MovingPose.Flat(now[j].velocity),
                            (float)now[j].yaw*Mathf.Rad2Deg,b.length,b.beam,true);
                    }
                }
            }
            if(!DecisionTick(now[0].tick))return;
            for(int i=0;i<3;i++){
                var sensor=agents[i].sensor;
                fixes[i].Clear();
                if(revision!=null && revision.Degraded){streams[i].Deliver(now[i].tick,fixes[i]);continue;}
                foreach(var o in traffic.items)
                    sensor.Measure(fixes[i],now[i],o.object_id,o.state.position,o.state.velocity,o.state.heading,
                        o.type.length,o.type.width,false);
                for(int j=0;j<3;j++)if(i!=j){
                    var t=settings.boats[j];
                    sensor.Measure(fixes[i],now[i],t.id,MovingPose.Flat(now[j].position),MovingPose.Flat(now[j].velocity),
                        (float)now[j].yaw*Mathf.Rad2Deg,t.length,t.beam,true);
                }
            }
            if(revision!=null){
                // Time-slotted broadcast of locally predicted proposals, with a rotating first slot.
                var received=new List<Intent>();
                for(int slot=0;slot<3;slot++){
                    int i=(slot+now[0].tick/500)%3;
                    agents[i].Resolve(ref now[i],fixes[i],received);
                    if(taskChannel!=null)agents[i].ContinueMission(ref now[i],taskChannel,i,taskSensors[i]);
                    received.Add(agents[i].rollout.published);
                }
                return;
            }
            for(int i=0;i<3;i++)agents[i].Decide(ref now[i],fixes[i]);
        }

        public void CheckInitial(MotionState[] s)=>traffic.Check(s,s,radii,rules.buffer);

        internal RoleChannel taskChannel;
        internal BoatLog[] taskSensors;
        public void Predict(MotionState[] before,MotionState[] after){
            for(int i=0;i<3;i++)
                after[i]=agents[i].Controller.Predict(before[i],taskChannel==null || agents[i].OnRoleLeg?agents[i].Last.command:
                    taskChannel.Guide(i,before[i].tick,taskSensors[i].Yaw,agents[i].Last.command));
            // Only the simulator interlock sees the next ground truth. No decision retry with this data.
            if(audit!=null){
                traffic.Prepare();audit.Evaluate(before,after,traffic);return;
            }
            planner.CheckStep(world,before,after);
            traffic.Prepare();
            traffic.Check(before,after,radii,rules.buffer);
        }
        public void Dispose()=>traffic.Dispose();
    }
}
