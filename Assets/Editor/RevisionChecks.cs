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
        [MenuItem("HMR-USV/Advanced/P2d-R Experiment")]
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
        // Isolated controller test only. No scene, sensor, interlock or archive writes.
        [MenuItem("HMR-USV/Advanced/F2 - Hold and release check %#F9")]
        public static void CheckRelease(){
            if(EditorApplication.isPlayingOrWillChangePlaymode)return;
            var boat=JsonUtility.FromJson<MissionConfig>(Text("mission")).usvs[0];
            var profiles=JsonUtility.FromJson<MotionProfiles>(Text("navigation_S01"));
            var planning=JsonUtility.FromJson<PlannerSettings>(Text("planner_S01"));
            var rules=JsonUtility.FromJson<DynamicConfig>(Text("dynamic_traffic")).rules;
            var p=profiles.boats[0];
            boat.start=Vector3.zero;boat.headingDeg=0;
            p.initialSpeed=p.commandSpeed=0.85;
            p.waypoints=new[]{new Waypoint{z=32,speed=p.commandSpeed}};
            var chart=new StaticChart(100,Array.Empty<Rect>());
            var hull=new ObstacleInflation(planning.boats[0],3,1);
            var current=new UniformCurrent(0,0);
            var control=new UsvMotionController(boat,p,current,profiles.seed,50);
            var agent=new CollisionAvoidanceController(boat,p,control,planning,0,hull,chart,rules,current,profiles.seed,17);
            agent.EnableRevision(RevisionSettings.Load(Root,"Oracle","Ideal"));
            var state=control.Initial();
            var peer=new Intent{sender="USV_02",envelope=hull.sweptRadius,
                points=new Vector2[Mathf.CeilToInt(rules.lookahead*10)+1]};
            var intents=new List<Intent>{peer};
            var fixes=new List<RadarFix>();
            int held=0,released=-1,moving=-1,run=0;
            float startZ=0;
            // For two seconds the peer intends to stay ahead. It then advertises
            // a receding path; its position is continuous and it never disappears.
            for(int t=0;t<300;t++){
                if(t==100)startZ=state.position.z;
                if(t%(50/rules.decisionHz)==0){
                    peer.tick=t;
                    for(int k=0;k<peer.points.Length;k++)
                        peer.points[k]=new Vector2(0,2*hull.sweptRadius+1.3f+
                            (t<100?0:2*((t-100)/50f+k*.1f)));
                    agent.Resolve(ref state,fixes,intents);
                    Check(agent.Last.safe_candidate,"F2 unsafe candidate "+t);
                    if(t<100 && agent.Last.navigation_status=="SafetyHold")held++;
                    if(t>=100 && released<0 && !agent.Last.command.enabled)released=t;
                }
                state=agent.Controller.Predict(state,agent.Last.command,true);
                if(t==99)Check(state.ground_speed<.1 && held>0,"F2 no measured hold");
                if(t>=100){
                    run=state.ground_speed>=.5?run+1:0;
                    if(run==100 && moving<0)moving=t+2-run;
                }
            }
            float advance=state.position.z-startZ;
            Check(released>=100 && moving>=released && advance>1,"F2 no sustained release");
            // Closing contact: waiting is unsafe. A clear stern allows a checked retreat,
            // whereas a second peer immediately astern must veto that same manoeuvre.
            state=control.Initial();
            peer.tick=0;
            for(int k=0;k<peer.points.Length;k++)peer.points[k]=new Vector2(0,2*hull.sweptRadius+9-k*.14f);
            var opt=RevisionSettings.Load(Root,"Oracle","Ideal");
            Decision Trial(){
                var test=new CooperativeRollout(chart,hull,rules,opt,boat.id,false,new RevisionTracker());
                return test.Choose(state,control,p,new List<ObstacleTrack>(),default,intents,false,true);
            }
            var retreat=Trial();
            Check(retreat.safe_candidate && retreat.command.speedLimit<0,"F2-R no checked retreat");
            var reverse=state;
            for(int k=0;k<70;k++)reverse=control.Predict(reverse,retreat.command,true);
            Check(reverse.surge<0 && reverse.z<0,"F2-R no astern motion");
            var progress=control.Initial();
            for(int k=0;k<350;k++)progress=control.Predict(progress,default,true);
            double station=control.Path.Measure(progress).station;
            for(int k=0;k<100;k++)progress=control.Predict(progress,retreat.command,true);
            double after=control.Path.Measure(progress).station;
            Check(after<station-1 && Math.Abs(after-progress.z)<.01,"F2-R stale path station");
            var braking=control.Predict(reverse,new AvoidanceCommand{enabled=true},true);
            Check(braking.surge>reverse.surge && braking.surge-reverse.surge<=p.maxAcceleration/50+1e-6,
                "F2-R discontinuous stop");
            var stern=new Intent{sender="USV_03",tick=0,envelope=hull.sweptRadius,
                points=new Vector2[peer.points.Length]};
            for(int k=0;k<stern.points.Length;k++)stern.points[k]=new Vector2(0,-2*hull.sweptRadius-.5f);
            intents.Add(stern);
            var blocked=Trial();
            Check(!blocked.safe_candidate && blocked.command.speedLimit>=0,"F2-R failed closed stern test");
            // Same controller, same leg. Keep the last search station through a retreat.
            var local=new CooperativeRollout(chart,hull,rules,opt,boat.id,false,new RevisionTracker());
            var returning=control.Initial();
            for(int k=0;k<350;k++)returning=control.Predict(returning,default,true);
            double checkpoint=control.Path.Measure(returning).station;
            peer.tick=returning.tick;
            for(int k=0;k<peer.points.Length;k++)peer.points[k]+=Vector2.up*returning.position.z;
            var away=local.Choose(returning,control,p,new List<ObstacleTrack>(),default,
                new List<Intent>{peer},false,true,4);
            Check(away.safe_candidate && away.command.speedLimit<0,"no checked search retreat");
            for(int k=0;k<10;k++)returning=control.Predict(returning,away.command,true);
            peer.tick=returning.tick;
            for(int k=0;k<peer.points.Length;k++)peer.points[k]-=Vector2.up*.28f;
            var heldPocket=local.Choose(returning,control,p,new List<ObstacleTrack>(),default,
                new List<Intent>{peer},true,true,4);
            Check(away.avoidance_action.StartsWith("YieldPocket") && heldPocket.safe_candidate &&
                heldPocket.avoidance_action==away.avoidance_action,"rolling horizon released checked pocket");
            for(int k=0;k<40;k++)returning=control.Predict(returning,heldPocket.command,true);
            bool rejoined=false,transit=false;
            for(int k=0;k<80;k++){
                var d=local.Choose(returning,control,p,new List<ObstacleTrack>(),default,
                    new List<Intent>(),true,true,4);
                Check(d.safe_candidate,"unverified rejoin");
                transit|=d.navigation_status=="Rejoining";
                var e=control.Path.Measure(returning);
                if(transit && !d.command.enabled && Math.Abs(e.cross)<=p.waypointTolerance &&
                   e.station>=checkpoint-p.waypointTolerance){rejoined=true;break;}
                for(int j=0;j<10;j++)returning=control.Predict(returning,d.command,true);
            }
            Check(rejoined,$"search leg not reacquired, transit={transit}, station={control.Path.Measure(returning).station:F2}");
            Debug.Log($"SEARCH_REJOIN_OK held={heldPocket.avoidance_action} checkpoint={checkpoint:F2} returned={control.Path.Measure(returning).station:F2}");
            Debug.Log($"F2R_RETREAT_OK fixture_only {retreat.avoidance_action} stern_blocked={blocked.reason} station={station:F2}->{after:F2}");
            Debug.Log($"F2_RELEASE_OK fixture_only held_decisions={held} cleared_tick=100 released_tick={released} moving_tick={moving} forward_m={advance:F3}");
        }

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
