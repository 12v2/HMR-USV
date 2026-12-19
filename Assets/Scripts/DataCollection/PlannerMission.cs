using System;
using System.IO;
using System.Linq;
using UnityEngine;

namespace HmrUsv
{
    public sealed class PlannerMission
    {
        [Serializable] class Header
        {
            public string mission_id,scenario_id;
            public int simulation_tick,layout_seed;
        }
        [Serializable] class Plans:Header
        {
            public GlobalRoute[] boats;
            public PlannerSettings settings;
        }
        [Serializable] class Statistics:Header
        {
            public PlannerStats[] boats;
            public string algorithm="AStar8 / Hermite / Pure Pursuit";
        }
        [Serializable] class Validation:Header
        {
            public string status,reason;
            public int rollout_steps;
            public double validation_ms;
            public Check[] boats;
        }
        [Serializable] class Check
        {
            public string usv_id,status,reason;
            public int stop_tick=-1;
            public bool full_route_checked;
        }
        readonly Plans plans=new Plans();
        readonly Statistics stats=new Statistics();
        readonly Validation gate=new Validation();
        readonly StaticChart chart;

        // Extra charted obstacles are optional P2c-only scenario pieces. P1 performs placement checks.
        public static void Configure(ScenarioBuilder world,MissionConfig config,PlannerSettings p)
        {
            if(world.profile.id!=p.scenario)throw new InvalidDataException("P2c scenario mismatch");
            if(p.chartFixtures==null || p.chartFixtures.Length==0)return;
            world.profile.pieces=world.profile.pieces.Concat(p.chartFixtures).ToArray();
            config.search.minObstacles=config.search.maxObstacles=world.profile.pieces.Length+world.profile.scatterCount;
        }

        public PlannerMission(PlannerSettings settings,ObjectRegistry map,string mission)
        {
            foreach(var h in new Header[]{plans,stats,gate}){
                h.mission_id=mission;h.scenario_id=map.scenario_id;h.simulation_tick=0;h.layout_seed=map.seed;
            }
            plans.settings=settings;
            // Whitelist charted, stationary obstacle footprints. Never copy target geometry or IDs.
            chart=new StaticChart(map.area_m/2,map.objects.Where(o=>o.kind=="obstacle" &&
                o.Blocks && (o.motion_state=="stationary" || o.motion_state=="region")).Select(o=>o.Footprint).ToArray());
        }

        public bool Prepare(MissionConfig m,MotionProfiles motion,ObjectRegistry map,string directory)
        {
            var settings=plans.settings;
            plans.boats=new GlobalRoute[3];stats.boats=new PlannerStats[3];gate.boats=new Check[3];
            gate.status="Feasible";
            for(int i=0;i<3;i++){
                var route=GlobalPathPlanner.Plan(chart,m.usvs[i],motion.boats[i],settings.boats[i],
                    settings,map.hull_radius_m,map.clearance_m);
                plans.boats[i]=route;
                var s=stats.boats[i]=route.stats;
                gate.boats[i]=new Check{usv_id=s.usv_id,status=s.status,reason=s.reason};
                if(s.status!="Feasible" && gate.status=="Feasible"){
                    gate.status=s.status;gate.reason=s.usv_id+" "+s.reason;
                }
            }
            var timer=System.Diagnostics.Stopwatch.StartNew();
            if(gate.status=="Feasible"){
                try{Validate(m,motion,map);}
                catch(InvalidDataException e){
                    gate.status="CollisionPrecheckFailed";gate.reason=e.Message;
                }
            }
            gate.validation_ms=timer.Elapsed.TotalMilliseconds;
            if(gate.status!="Feasible"){
                foreach(var c in gate.boats)if(c.status=="Feasible"){
                    c.status="RejectedByFleetGate";c.reason=gate.reason;
                }
            }else gate.reason="All three stopped within the time budget";
            if(directory!=null){
                void Save(string name,object data)=>File.WriteAllText(Path.Combine(directory,name+".json"),JsonUtility.ToJson(data));
                Save("planned_global_path",plans);Save("planner_statistics",stats);Save("path_validation",gate);
            }
            if(gate.status!="Feasible")throw new InvalidDataException("P2c "+gate.status+": "+gate.reason);
            return true;
        }

        public GlobalRoute[] Routes=>plans.boats;

        // Reject intersecting corridors even for asynchronous passage. No agent or route exchange.
        static void Separate(GlobalRoute a,GlobalRoute b)
        {
            float r=a.stats.hull.sweptRadius+b.stats.hull.sweptRadius;
            // Enclose consecutive short blocks of the second sampled route by conservative rectangles.
            for(int k=0;k<b.smooth.Length-1;k+=5){
                var lo=b.smooth[k].World;var hi=lo;
                for(int u=k+1;u<=Math.Min(k+5,b.smooth.Length-1);u++){
                    var p=b.smooth[u].World;lo=Vector3.Min(lo,p);hi=Vector3.Max(hi,p);
                }
                var rect=Rect.MinMaxRect(lo.x,lo.z,hi.x,hi.z);
                for(int j=1;j<a.smooth.Length;j++)
                    if(WaterwayMap.Swept(a.smooth[j-1].World,a.smooth[j].World,rect,r))
                        throw new InvalidDataException("Shared unsafe corridor: "+a.usv_id+" / "+b.usv_id);
            }
        }

        // Offline simulator veto. Rehearse with fresh instances of the existing controller.
        // Private objects can veto the mission, never influence A*, its retries or waypoints.
        void Validate(MissionConfig m,MotionProfiles motion,ObjectRegistry map)
        {
            var all=new StaticChart(map.area_m/2,map.objects.Where(o=>o.Blocks).Select(o=>o.Footprint).ToArray());
            var controllers=new UsvMotionController[3];var now=new MotionState[3];var next=new MotionState[3];
            var current=new UniformCurrent(motion.currentEast,motion.currentNorth);
            for(int i=0;i<3;i++){
                var c=controllers[i]=new UsvMotionController(m.usvs[i],motion.boats[i],current,motion.seed+i,50);
                now[i]=c.Initial();
                if(!PathSmoother.Clear(c.Path,all,stats.boats[i].hull.sweptRadius))
                    throw new InvalidDataException(m.usvs[i].id+" simulation safety veto");
                gate.boats[i].full_route_checked=true;
                for(int j=0;j<i;j++)Separate(plans.boats[i],plans.boats[j]);
            }
            for(int step=1;step<Math.Ceiling(m.durationSeconds*50);step++){
                for(int i=0;i<3;i++){
                    next[i]=controllers[i].Predict(now[i]);
                    if(next[i].arrived && gate.boats[i].stop_tick<0)gate.boats[i].stop_tick=step;
                }
                CheckStep(map,now,next);
                (now,next)=(next,now);
                gate.rollout_steps=step;
            }
            for(int i=0;i<3;i++){
                if(!now[i].arrived)throw new InvalidDataException(m.usvs[i].id+" cannot stop before mission deadline");
                stats.boats[i].eta_s=gate.boats[i].stop_tick/50.0;
            }
        }

        public void CheckStep(ObjectRegistry map,MotionState[] before,MotionState[] after)
        {
            UsvMotionController.CheckStep(map,before,after,"P2c");
            for(int i=0;i<3;i++){
                float r=stats.boats[i].hull.sweptRadius;
                var a=before[i].position;var b=after[i].position;
                if(!WaterwayMap.Inside(WaterwayMap.Box(b,Vector3.one*(2*r)),map.area_m/2))
                    throw new InvalidDataException(stats.boats[i].usv_id+" outside inflated waterway");
                foreach(var o in map.objects)if(o.Blocks && WaterwayMap.Swept(a,b,o.Footprint,r))
                    throw new InvalidDataException(stats.boats[i].usv_id+" swept envelope blocked at "+after[i].tick);
                for(int j=0;j<i;j++){
                    var v=a-before[j].position;var d=b-after[j].position-v;
                    v.y=d.y=0;
                    float t=d.sqrMagnitude>0?Mathf.Clamp01(-Vector3.Dot(v,d)/d.sqrMagnitude):0;
                    if((v+d*t).magnitude<=r+stats.boats[j].hull.sweptRadius)
                        throw new InvalidDataException("Inflated hull conflict at "+after[i].tick);
                }
            }
        }
    }
}
