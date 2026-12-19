using System;
using System.Linq;
using System.IO;
using UnityEngine;
using UnityEditor;
using System.Collections.Generic;

namespace HmrUsv
{
    public sealed class RevisionChecks:EditorWindow
    {
        enum Encounter{ D01,D02,D03,D04,D05,D06,D07,D08 }
        enum Safety{ Autonomous,Oracle }
        enum Sensor{ Ideal,Realistic }
        Encounter scenario=Encounter.D04;
        Safety safety;
        Sensor sensor;
        [MenuItem("HMR-USV/P2d-R Experiment")]
        static void Open()=>GetWindow<RevisionChecks>("P2d-R");
        void OnGUI(){
            scenario=(Encounter)EditorGUILayout.EnumPopup("Encounter",scenario);
            safety=(Safety)EditorGUILayout.EnumPopup("Safety",safety);
            sensor=(Sensor)EditorGUILayout.EnumPopup("Observation",sensor);
            if(GUILayout.Button("Apply for next MainOcean Play")){
                string key=$"P2dr_{scenario}_{safety}_{sensor}";
                EditorPrefs.SetString("HMR-USV.profile."+Application.dataPath,key);
                Debug.Log("Next Play "+key);
            }
            EditorGUILayout.HelpBox("Autonomous logs violations without intervention. Oracle stops on the first unsafe candidate.",MessageType.Info);
        }

        static string Arg(string key,string fallback){
            var args=Environment.GetCommandLineArgs();int n=Array.IndexOf(args,key);
            return n<0?fallback:args[n+1];
        }
        static string Root=>Path.Combine(Application.dataPath,"..");
        static string Text(string name)=>File.ReadAllText(Path.Combine(Root,"Configs",name+".json"));
        static void Check(bool ok,string message){if(!ok)throw new InvalidDataException("REV "+message);}
        public static void Regression(){
            DynamicChecks.Regression();
            Cases();
            var p=RevisionSettings.Load(Root,"Autonomous","Realistic");
            var rules=DynamicConfig.Parse(Text("dynamic_traffic")).rules;
            p.dropProbability=p.occlusionProbability=0;
            p.delayTicks=0;
            var radar=new ObservationStream(1,43,p,rules);
            var observer=new MotionState();
            var results=new List<RadarFix>();
            radar.Sense(observer,"hidden",Vector2.up*12,Vector2.zero,0,5,2,false);
            radar.Sense(observer,"behind",Vector2.down*40,Vector2.zero,0,5,2,false);
            radar.Sense(observer,"far",Vector2.up*110,Vector2.zero,0,5,2,false);
            radar.Deliver(0,results);
            Check(results.Count==2 && radar.ledger[1].outcome=="OutsideView" &&
                radar.ledger[0].sigma<radar.ledger[2].sigma && radar.SampleAt(5) &&
                !new ObservationStream(0,1,p,rules).SampleAt(5),"view and sampling");
            var tracker=new RevisionTracker();
            var tracks=new List<ObstacleTrack>();
            tracker.Update(0,results,tracks,50);
            tracks.Clear();results.Clear();
            tracker.Update(10,results,tracks,50);
            Check(tracks.Count==2 && tracks[0].observation_age==.2,"coast");
            tracks.Clear();tracker.Update(51,results,tracks,50);
            Check(tracks.Count==0,"stale expiry");
            bool rejected=false;
            try{tracker.Update(59,new List<RadarFix>{new RadarFix{obstacle_id="L",observation_tick=50,
                arrival_tick=60,observation_timestamp=1}},tracks,50);}catch(InvalidDataException){rejected=true;}
            Check(rejected,"future arrival");
            foreach(string model in new[]{"CV","CTRV","CA"}){
                tracker=new RevisionTracker();
                for(int k=0;k<=40;k++){
                    int tick=10*k;
                    var fix=new RadarFix{obstacle_id="L",observation_tick=tick,arrival_tick=tick,
                        observation_timestamp=tick/50.0,heading=model=="CTRV"?k*3:0,
                        velocity=Vector2.up*(model=="CA"?1+k*.3f:4),position=Vector2.up*(.8f*k)};
                    tracks.Clear();results.Clear();results.Add(fix);
                    tracker.Update(tick,results,tracks,50);
                    tracker.Calibrate(tick,results,tracks,rules.horizons);
                }
                Check(tracks.Single().model==model,"switch "+model);
                var shortTerm=tracker.Calibrated(tracks[0],1);
                Check(shortTerm.predicted_covariance>0,"calibration");
                var far=RevisionForecast.At(tracks[0],20);
                if(model=="CA")Check(far.predicted_velocity.magnitude<15,"bounded impulse");
            }
            // True physical contact, not only the buffer test from Cases.
            var h=new ObstacleInflation(new PlannerBoat{length=5,beam=2,safety=1},3,1);
            var world=new ObjectRegistry{area_m=400};
            using var traffic=new DynamicObstacleManager(Array.Empty<DynamicObstacle>(),world);
            var monitor=new SafetyAudit(p,world,new[]{h,h,h},rules.buffer);
            var now=new MotionState[3];now[2].position=Vector3.left*40;now[1].position=Vector3.right*5;
            monitor.Evaluate(now,now,traffic);
            Check(monitor.contacts==1 && monitor.intercepts==0,"physical contact");
            Debug.Log("REV regression PASS FOV rate noise coast expiry causality switches calibration physical contact");
        }
        static void Cases(){
            var h=new ObstacleInflation(new PlannerBoat{length=5,beam=2,safety=1},3,1);
            foreach(int w in new[]{7,10,22}){
                var ch=new StaticChart(w*.5f,Array.Empty<Rect>());
                var a=Passage.Assess(ch,h,3,1.1f,Vector2.zero,Vector2.up,"test");
                Check(a.impossible==(w==7) && a.one_way==(w<22),"channel envelope");
            }
            var rules=DynamicConfig.Parse(Text("dynamic_traffic")).rules;
            foreach(string mode in new[]{"Autonomous","Oracle"}){
                var cfg=RevisionSettings.Load(Root,mode,"Realistic");
                var world=new ObjectRegistry{area_m=400};
                using var traffic=new DynamicObstacleManager(Array.Empty<DynamicObstacle>(),world);
                var monitor=new SafetyAudit(cfg,world,new[]{h,h,h},rules.buffer);
                var pose=new MotionState[3];pose[2].position=Vector3.left*20;pose[1].position=Vector3.right*7;
                bool veto=false;
                try{monitor.Evaluate(pose,pose,traffic);}catch(InvalidDataException){veto=true;}
                Check(veto==cfg.Oracle && monitor.infringements==1 && monitor.contacts==0,"shield");
                var radar=new ObservationStream(1,35,cfg,rules);
                var fixes=new List<RadarFix>();
                var filter=new RevisionTracker();
                var tracks=new List<ObstacleTrack>();
                for(int t=0;t<2500;t+=5){
                    radar.Sense(new MotionState{tick=t},"private",Vector2.up*50,Vector2.zero,0,5,2,false);
                    if(t%10!=0)continue;
                    fixes.Clear();tracks.Clear();radar.Deliver(t,fixes);filter.Update(t,fixes,tracks,cfg.coastTicks);
                    Check(fixes.All(f=>f.arrival_tick<=t && f.observation_tick<=f.arrival_tick && f.obstacle_id!="private"),"leak");
                }
                foreach(string kind in new[]{"Occluded","Dropped","Delivered"})Check(radar.ledger.Any(a=>a.outcome==kind),kind);
                Check(radar.ledger.Any(a=>a.reappeared),"reappearance");
            }
            var mission=MissionConfig.Parse(Text("mission"));
            var b=mission.usvs[0];b.start=Vector3.zero;b.headingDeg=0;
            var profile=MotionProfiles.Parse(Text("navigation_S01"),mission).boats[0];
            profile.waypoints=new[]{new Waypoint{z=90}};
            var c=new UsvMotionController(b,profile,new UniformCurrent(0,0),1,50);
            var chart=new StaticChart(100,new[]{new Rect(-100,25,95,5),new Rect(5,25,95,5)});
            var options=RevisionSettings.Load(Root,"Autonomous","Ideal");
            var policy=new CooperativeRollout(chart,h,rules,options,b.id,true,new RevisionTracker());
            var plots=new List<ObstacleTrack>{new ObstacleTrack{estimated_position=Vector2.up*60,
                estimated_velocity=Vector2.down*2,radius=3,model="CV",obstacle_id="contact"}};
            var intents=new List<Intent>();
            var decision=policy.Choose(c.Initial(),c,profile,plots,default,intents,false);
            Check(decision.avoidance_action=="Wait" && policy.graph.passage.waiting_verified,"one-way safe wait");
            intents.Add(new Intent{sender="B",points=Enumerable.Range(0,141).Select(i=>Vector2.up*(i*.25f-13)).ToArray(),envelope=4});
            decision=policy.Choose(c.Initial(),c,profile,plots,default,intents,false);
            Check(!decision.safe_candidate && !policy.graph.passage.waiting_verified && decision.reason=="NoFeasiblePassage","wait blocks peer");
            Debug.Log("REV PASS channel, safety split, anonymous observations, latency, loss, occlusion, reappearance");
        }
        public static void Run(){
            Cases();
            var cfg=DynamicConfig.Parse(Text("dynamic_traffic"));
            string keys=Arg("-hmrSet","D02 D04 D07 D08 D01 D03 D05 D06");
            foreach(string key in keys.Split(' '))for(int i=0;i<3;i++){
                var scene=cfg.scenarios.Single(x=>x.id==key);
                var m=MissionConfig.Parse(Text("mission"));m.durationSeconds=50;
                var world=new ScenarioBuilder(Root,scene.map,m);
                world.SetSeed(world.profile.seed+i);
                var plan=PlannerSettings.Parse(Text("planner_"+scene.map));
                PlannerMission.Configure(world,m,plan);world.Generate();
                var motion=MotionProfiles.Parse(Text("navigation_"+scene.map),m);
                var planner=new PlannerMission(plan,world.registry,"qa-"+Guid.NewGuid().ToString("N"));
                planner.Prepare(m,motion,world.registry,null);
                var cs=m.usvs.Select((b,k)=>new UsvMotionController(b,motion.boats[k],new UniformCurrent(0,0),motion.seed+k,50)).ToArray();
                var now=cs.Select(c=>c.Initial()).ToArray();var next=new MotionState[3];
                using var f=new DynamicFleet(cfg,scene,i,m,motion,plan,planner,world.registry,cs);
                f.EnableRevision(RevisionSettings.Load(Root,Arg("-hmrSafety","Autonomous"),Arg("-hmrObservations","Ideal")));
                f.CheckInitial(now);
                int replans=0,replaced=0;
                string error="";
                f.audit.Publish=v=>{if(error=="")error=$"{v.subject}/{v.other}@{v.candidate_tick}";};
                try{
                    for(int t=1;t<2500;t++){
                        f.Observe(now);
                        if(f.DecisionTick(t-1))foreach(var agent in f.agents){
                            if(agent.Event!=null){replans++;if(agent.Event.status=="Accepted")replaced++;}
                        }
                        if(t%100==1 && Arg("-trace","")=="1")
                            Debug.Log($"TRACE {key}{i} {t} "+string.Join(" ",now.Select((s,j)=>$"{s.x:F1},{s.z:F1}:{f.agents[j].Last.avoidance_action}")));
                        f.Predict(now,next);f.traffic.Commit();(now,next)=(next,now);
                    }
                }catch(InvalidDataException e){error+=" "+e.Message;}
                Debug.Log($"REV {key}{i} done={now.Count(s=>s.arrived)} gap={f.audit.minimum:F3} infringements={f.audit.infringements} contacts={f.audit.contacts} replan={replaced}/{replans} {error} "+string.Join(" ",now.Select((s,j)=>$"{s.x:F1},{s.z:F1}:{f.agents[j].Last.avoidance_action}")));
            }
        }
    }
}
