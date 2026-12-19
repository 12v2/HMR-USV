using System;
using System.IO;
using System.Linq;
using System.Collections.Generic;
using UnityEngine;

namespace HmrUsv
{
    public static class PlannerChecks
    {
        static void Assert(bool ok,string why){if(!ok)throw new InvalidDataException("P2c "+why);}
        static void Cases(ScenarioBuilder world,PlannerSettings settings,MissionConfig m,MotionProfiles motion)
        {
            // Explicit controlled overlays, never added to real captured configurations.
            float half=world.registry.area_m/2;
            var source=world.registry.objects.Where(o=>o.Blocks && o.kind=="obstacle").Select(o=>o.Footprint);
            var boat=m.usvs[1];var profile=motion.boats[1];
            var request=settings.boats[1];
            Vector3 start=boat.start,goal=request.goal;
            float length=request.length;
            Rect[] Gate(float width)=>new[]{Rect.MinMaxRect(-half,-130,-width/2,-110),
                Rect.MinMaxRect(width/2,-130,half,-110),Rect.MinMaxRect(-half,-half,-18,-130),
                Rect.MinMaxRect(18,-half,half,-130),Rect.MinMaxRect(-18,-half,18,-199)};
            void Case(string label,string expected,Rect[] extra,bool blocked=false){
                var chart=new StaticChart(half,source.Concat(extra).ToArray());
                var r=GlobalPathPlanner.Plan(chart,boat,profile,request,settings,3,1);
                var s=r.stats;
                Assert(s.status==expected || (s.status=="NoFeasiblePath" && s.reason==expected),
                    label+" expected "+expected+" but got "+s.status+" "+s.reason);
                if(expected=="Feasible"){
                    Assert(s.direct_blocked==blocked && s.max_curvature*profile.minRadius<=1.00001 &&
                        s.max_curvature_step<=settings.maxCurvatureStep && r.raw.Length>1,label+" shape");
                    Assert(PathSmoother.Clear(new NavigationPath(boat,profile),chart,s.hull.sweptRadius),label+" sweep");
                }else Assert(r.smooth==null,label+" illegal fallback");
                Debug.Log($"P2c CASE {world.profile.id} {world.profile.seed} {label} {s.status} {s.reason}");
            }
            request.goal=new Vector3(0,0,-54);
            var single=new Rect(-2,-126,4,6);
            Case("direct","Feasible",Array.Empty<Rect>());
            Case("single","Feasible",new[]{single},true);
            Case("multi","Feasible",new[]{new Rect(-2,-149,4,6),new Rect(-2,-107,4,6),
                new Rect(-17,-130,5,5),new Rect(12,-130,5,5)},true);
            Case("narrow","Feasible",Gate(12));
            Case("too_narrow","ChannelTooNarrow",Gate(7));
            Case("closed","DisconnectedChart",Gate(0));
            request.length=11;
            Case("larger_hull","ChannelTooNarrow",Gate(12));
            request.length=length;
            Case("blocked_start","StartBlocked",new[]{new Rect(-1,-191,2,2)});
            Case("blocked_goal","GoalBlocked",new[]{new Rect(-1,-55,2,2)});
            boat.start=new Vector3(2,0,-182);request.goal=new Vector3(-2,0,-71);
            Case("behind","Feasible",new[]{new Rect(-3,-121,6,3)},true);
            Case("other_endpoints","Feasible",Array.Empty<Rect>());
            var radius=profile.minRadius;profile.minRadius=10000;
            Case("no_turn","SmoothingFailed",new[]{single});
            profile.minRadius=radius;
            int timeout=settings.timeoutMs;settings.timeoutMs=0;
            Case("timeout","PlanningTimeout",Array.Empty<Rect>());
            settings.timeoutMs=timeout;
            request.goal=goal;boat.start=start;
        }

        [Serializable] sealed class ArchivedPlans{
            public GlobalRoute[] boats=Array.Empty<GlobalRoute>();
            public string scenario_id="";
            public int layout_seed=0;
        }
        // Optional archived 42-second QA batch. Run only after new plans are fixed.
        static string GetArchive(){
            var args=Environment.GetCommandLineArgs();
            int k=Array.IndexOf(args,"-hmrCompare");
            return k>=0 && k+1<args.Length?StoragePaths.Load().Collection(args[k+1]):"";
        }

        static void Compare(PlannerMission fresh,string key,int seed){
            string archive=GetArchive();
            if(string.IsNullOrEmpty(archive))return;
            int matches=0;
            foreach(var f in Directory.GetFiles(Path.Combine(archive,key),"planned_global_path.json",SearchOption.AllDirectories)){
                var old=JsonUtility.FromJson<ArchivedPlans>(File.ReadAllText(f));
                if(old.layout_seed!=seed || old.scenario_id!=key)continue;
                for(int i=0;i<3;i++){
                    var x=old.boats[i];var y=fresh.Routes[i];
                    Assert(x.usv_id==y.usv_id && x.raw.SequenceEqual(y.raw) && x.smooth.Length==y.smooth.Length,
                        "archived path topology changed "+key+seed+" "+i+" "+x.raw.Length+"/"+y.raw.Length+" "+x.smooth.Length+"/"+y.smooth.Length);
                    for(int j=0;j<y.smooth.Length;j++){
                        var a=x.smooth[j];var b=y.smooth[j];
                        Assert(Math.Abs(a.x-b.x)+Math.Abs(a.z-b.z)+Math.Abs(a.s-b.s)+Math.Abs(a.speed-b.speed)+
                            Math.Abs(a.yaw-b.yaw)+Math.Abs(a.curvature-b.curvature)<1e-8 && a.waypoint==b.waypoint,
                            "archived spline changed "+key+seed+" "+i+" "+j);
                    }
                }
                matches++;
            }
            Assert(matches>0,"missing archive");
            Debug.Log($"P2c COMPARE {key} {seed} raw and smooth match");
        }

        public static void Run(){
            NavigationChecks.Run();
            string root=Path.GetFullPath(Path.Combine(Application.dataPath,".."));
            string Text(string key)=>File.ReadAllText(Path.Combine(root,"Configs",key+".json"));
            foreach(var key in new[]{"S01","S02","S04"})for(int seed=0;seed<3;seed++){
                MissionConfig Mission()=>MissionConfig.Parse(Text("mission"));
                var m=Mission();
                var settings=PlannerSettings.Parse(Text("planner_"+key));
                var world=new ScenarioBuilder(root,key,m);
                world.SetSeed(world.profile.seed+seed);
                world.Generate();
                Cases(world,settings,m,MotionProfiles.Parse(Text("navigation_"+key),m));
                foreach(int duration in new[]{42,76}){
                    m=Mission();m.durationSeconds=duration;
                    var motion=MotionProfiles.Parse(Text("navigation_"+key),m);
                    world=new ScenarioBuilder(root,key,m);
                    world.SetSeed(world.profile.seed+seed);
                    PlannerMission.Configure(world,m,settings);
                    world.Generate();
                    var plan=new PlannerMission(settings,world.registry,"check");
                    plan.Prepare(m,motion,world.registry,null);
                    if(duration==42)Compare(plan,key,world.profile.seed);
                    Assert(plan.Routes.Any(r=>r.stats.direct_blocked),"no detour");
                    // Repeat from scratch without any hidden targets, then compare both route representations.
                    world.registry.objects.RemoveAll(o=>o.kind=="target");
                    var other=new PlannerMission(settings,world.registry,"check");
                    var second=MotionProfiles.Parse(Text("navigation_"+key),m);
                    foreach(var b in second.boats)b.waypoints=new[]{new Waypoint{x=-999,z=999}};
                    other.Prepare(m,second,world.registry,null);
                    for(int i=0;i<3;i++)
                        Assert(JsonUtility.ToJson(plan.Routes[i])==JsonUtility.ToJson(other.Routes[i]),"leak or replay drift");
                    Debug.Log($"P2c FLEET {key} {world.profile.seed} {duration}s replay PASS");
                }
            }
            var collision=MissionConfig.Parse(Text("mission"));
            var cfg=PlannerSettings.Parse(Text("planner_S01"));
            var map=new ScenarioBuilder(root,"S01",collision);map.Generate();
            cfg.boats[0].goal=cfg.boats[1].goal=new Vector3(-24,0,-50);
            var invalid=new PlannerMission(cfg,map.registry,"test");
            try{
                invalid.Prepare(collision,MotionProfiles.Parse(Text("navigation_S01"),collision),map.registry,null);
                throw new Exception("Unsafe shared route accepted");
            }catch(InvalidDataException e) when(e.Message.Contains("Shared unsafe corridor")){
                Debug.Log("P2c peer conflict rejection PASS");
            }
            Debug.Log("P2c checks PASS");
        }
    }
}
