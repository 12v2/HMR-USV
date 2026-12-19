using System;
using System.IO;
using System.Linq;
using UnityEngine;
namespace HmrUsv
{
    public static class DynamicChecks
    {
        static string Text(string key)=>File.ReadAllText(Path.Combine(Application.dataPath,"..","Configs",key+".json"));
        static void Assert(bool ok,string reason){if(!ok)throw new InvalidDataException("P2d "+reason);}
        static void PredictionChecks(AvoidanceRules p){
            CPATCPAAnalyzer.Compute(new Vector2(10,3),new Vector2(-2,0),5,out float d,out float t,out float hit);
            Assert(d==3 && t==5 && hit==3,"CPA numeric");
            CPATCPAAnalyzer.Compute(new Vector2(10,0),Vector2.zero,3,out d,out t,out hit);
            Assert(d==10 && t==0 && hit==-1,"CPA zero relative speed");
            var a=new ObstacleTrack{obstacle_id="a",model="CV",estimated_velocity=Vector2.up*2,radius=3};
            Assert(ObstacleMotionPredictor.Predict(a,3).predicted_position.y==6,"CV");
            a.model="CTRV";a.turn_rate=90;
            var f=ObstacleMotionPredictor.Predict(a,1);
            Assert((f.predicted_position-Vector2.one*(4/Mathf.PI)).magnitude<.0001f && f.predicted_heading==90,"CTRV");
            a.model="CA";a.estimated_acceleration=Vector2.right;
            Assert(ObstacleMotionPredictor.Predict(a,2).predicted_position==new Vector2(2,4),"CA");
            var tracker=new ObstacleTrackManager();
            bool refused=false;
            try{tracker.Update(new RadarFix{obstacle_id="x",observation_tick=50,observation_timestamp=1,arrival_tick=55},54);}
            catch(InvalidDataException){refused=true;}
            Assert(refused,"future arrival");
            a.model="CV";a.estimated_position=Vector2.down*5;
            Assert(CollisionRiskAssessment.Evaluate(default,3,a,p,false,null).rank==4,"risk");
            Debug.Log("P2d-2 PASS CPA CV CTRV CA causality risk");
        }
        static void LocalChecks(AvoidanceRules rules){
            var m=MissionConfig.Parse(Text("mission"));
            var p=MotionProfiles.Parse(Text("navigation_S01"),m).boats[0];
            var b=m.usvs[0];b.start=Vector3.zero;b.headingDeg=0;
            p.waypoints=new[]{new Waypoint{z=145}};
            var c=new UsvMotionController(b,p,new UniformCurrent(0,0),5,50);
            var self=c.Initial();
            var chart=new StaticChart(200,Array.Empty<Rect>());
            var hull=new ObstacleInflation(new PlannerBoat{length=5.2f,beam=2.6f,safety=1},3,1);
            var local=new LocalCollisionAvoidance(chart,hull,rules);
            var tracks=new System.Collections.Generic.List<ObstacleTrack>();
            var risks=new System.Collections.Generic.List<Risk>();
            void Contact(float x,float z,float vx,float vz){
                var t=new ObstacleTrack{obstacle_id="T"+tracks.Count,estimated_position=new Vector2(x,z),
                    estimated_velocity=new Vector2(vx,vz),radius=3,estimated_heading=90,model="CV"};
                tracks.Add(t);risks.Add(CollisionRiskAssessment.Evaluate(self,3,t,rules,false,null));
            }
            Contact(-18,31,3,0);
            Assert(!local.Safe(self,c,default,tracks),"unsafe crossing accepted");
            var d=local.Choose(self,c,p,tracks,risks,0,false);
            Assert(d.command.enabled && d.safe_candidate && local.Safe(self,c,d.command,tracks),"crossing");
            Contact(15,24,-2,0);
            d=local.Choose(self,c,p,tracks,risks,0,false);
            Assert(d.command.enabled && (!d.safe_candidate?d.command.speedLimit==0:local.Safe(self,c,d.command,tracks)),"multi");
            Contact(0,5,0,0);
            d=local.Choose(self,c,p,tracks,risks,2,false);
            Assert(!d.safe_candidate && d.command.speedLimit==0,"sudden");
            Debug.Log("P2d-3 PASS single multi sudden");
            self.surge=5.6;self.velocity=Vector3.forward*5.6f;self.ground_speed=self.water_speed=5.6;
            var settings=PlannerSettings.Parse(Text("planner_S01"));
            settings.boats[0].goal=new Vector3(0,0,145);
            var agent=new CollisionAvoidanceController(b,p,c,settings,0,hull,chart,rules,new UniformCurrent(0,0),5,9);
            var fixes=new System.Collections.Generic.List<RadarFix>{new RadarFix{obstacle_id="A",position=new Vector2(0,42),length=5,width=2}};
            agent.Decide(ref self,fixes);
            Assert(agent.Event!=null && agent.Event.route?.raw!=null,"online search");
            Debug.Log("P2d-4 replan "+agent.Event.status);
            var old=agent.Controller;
            self.tick=10;
            fixes[0]=new RadarFix{obstacle_id="A",position=new Vector2(0,42),length=5,width=2,observation_tick=10,arrival_tick=10,observation_timestamp=.2};
            agent.Decide(ref self,fixes);
            Assert(agent.Event==null && agent.Controller==old,"cooldown");
            Debug.Log("P2d-4 PASS online replan cooldown");
        }
        static void FleetTest(DynamicConfig cfg,TrafficScene scene,int v){
            var m=MissionConfig.Parse(Text("mission"));m.durationSeconds=50;
            var world=new ScenarioBuilder(Path.Combine(Application.dataPath,".."),scene.map,m);
            world.SetSeed(world.profile.seed+v);
            var p=PlannerSettings.Parse(Text("planner_"+scene.map));
            PlannerMission.Configure(world,m,p);world.Generate();
            var motion=MotionProfiles.Parse(Text("navigation_"+scene.map),m);
            var planner=new PlannerMission(p,world.registry,"qa");
            planner.Prepare(m,motion,world.registry,null);
            var cs=new UsvMotionController[3];
            var now=new MotionState[3];var next=new MotionState[3];
            for(int i=0;i<3;i++){
                cs[i]=new UsvMotionController(m.usvs[i],motion.boats[i],new UniformCurrent(0,0),motion.seed+i,50);
                now[i]=cs[i].Initial();
            }
            using var fleet=new DynamicFleet(cfg,scene,v,m,motion,p,planner,world.registry,cs);
            fleet.CheckInitial(now);
            int events=0,accepted=0,actions=0,turns=0;
            string status="Completed";
            try{
                for(int t=1;t<2500;t++){
                    fleet.Observe(now);
                    if(fleet.DecisionTick(now[0].tick))foreach(var a in fleet.agents){
                        if(a.Event!=null){events++;if(a.Event.status=="Accepted")accepted++;}
                        if(a.Last.command.enabled)actions++;
                        if(a.Last.command.steer)turns++;
                    }
                    if(t==1){
                        Assert(fleet.agents[1].tracks.Any(c=>c.peer),"peer not tracked");
                        Assert(!ReferenceEquals(fleet.agents[0].tracks,fleet.agents[1].tracks),"shared observer");
                    }
                    fleet.Predict(now,next);fleet.traffic.Commit();(now,next)=(next,now);
                }
            }catch(InvalidDataException e){status=e.Message;}
            Debug.Log($"P2d TEST {scene.id} v{v} n={fleet.traffic.items.Length} reached={now.Count(s=>s.arrived)} events={events} accepted={accepted} avoid={actions} turns={turns} {status}");
        }
        [Serializable] public sealed class Line{public Vector2[] points=new Vector2[2500];}
        [Serializable] public sealed class Baseline{public Line[] boats={new Line(),new Line(),new Line()};}
        // Offline counterfactual without traffic input. Never commit this run to a vessel or a mission.
        public static void Reference(){
            var args=Environment.GetCommandLineArgs();
            int idx=Array.IndexOf(args,"-hmrReference");
            if(idx<0 || idx+1>=args.Length)throw new ArgumentException("Specify an empty test directory");
            string dest=StoragePaths.Load().Experiment(args[idx+1]);Directory.CreateDirectory(dest);
            foreach(var key in new[]{"S01","S02","S04"})for(int v=0;v<3;v++){
                var m=MissionConfig.Parse(Text("mission"));m.durationSeconds=50;
                var world=new ScenarioBuilder(Path.Combine(Application.dataPath,".."),key,m);
                world.SetSeed(world.profile.seed+v);
                var p=PlannerSettings.Parse(Text("planner_"+key));
                PlannerMission.Configure(world,m,p);world.Generate();
                var motion=MotionProfiles.Parse(Text("navigation_"+key),m);
                new PlannerMission(p,world.registry,"reference").Prepare(m,motion,world.registry,null);
                var output=new Baseline();
                for(int i=0;i<3;i++){
                    var c=new UsvMotionController(m.usvs[i],motion.boats[i],new UniformCurrent(motion.currentEast,motion.currentNorth),motion.seed+i,50);
                    var state=c.Initial();
                    for(int k=0;k<2500;k++){
                        if(k>0)state=c.Predict(state);
                        output.boats[i].points[k]=MovingPose.Flat(state.position);
                    }
                    Assert(state.arrived,"reference arrival");
                }
                string file=Path.Combine(dest,key+"_"+world.profile.seed+".json");
                using var stream=new StreamWriter(new FileStream(file,FileMode.CreateNew));
                stream.Write(JsonUtility.ToJson(output));
            }
            Debug.Log("P2d reference PASS 9 P2c control rollouts");
        }

        public static void Regression(){
            PlannerChecks.Run();
            var p=DynamicConfig.Parse(Text("dynamic_traffic"));
            PredictionChecks(p.rules);LocalChecks(p.rules);
            var methods=typeof(CollisionAvoidanceController).GetMethods().Where(x=>x.Name=="Decide").ToArray();
            Assert(methods.Length==1 && methods[0].GetParameters().Length==2 &&
                methods[0].GetParameters()[1].ParameterType==typeof(System.Collections.Generic.List<RadarFix>),"sensor-only decision API");
            var m=MissionConfig.Parse(Text("mission"));var b=m.usvs[0];b.start=Vector3.zero;b.headingDeg=0;
            var profile=MotionProfiles.Parse(Text("navigation_S01"),m).boats[0];
            profile.waypoints=new[]{new Waypoint{z=145}};
            var flow=new UniformCurrent(0,0);
            var c=new UsvMotionController(b,profile,flow,2,50);
            var hull=new ObstacleInflation(new PlannerBoat{length=5.2f,beam=2.6f,safety=1},3,1);
            var chart=new StaticChart(200,Array.Empty<Rect>());
            var local=new LocalCollisionAvoidance(chart,hull,p.rules);
            var own=c.Initial();
            var peer=new ObstacleTrack{obstacle_id="USV_02",peer=true,model="CV",
                estimated_position=new Vector2(0,40),estimated_velocity=Vector2.down*2,radius=3};
            var peers=new System.Collections.Generic.List<ObstacleTrack>{peer};
            Assert(!local.Safe(own,c,default,peers),"peer conflict was not detected");
            var blocked=new StaticChart(200,new[]{new Rect(-5,10,10,5)});
            Assert(!new LocalCollisionAvoidance(blocked,hull,p.rules).Safe(own,c,default,new System.Collections.Generic.List<ObstacleTrack>()),"static interlock");
            var rules=PlannerSettings.Parse(Text("planner_S01"));rules.boats[0].goal=new Vector3(0,0,145);
            var pilot=new CollisionAvoidanceController(b,profile,c,rules,0,hull,chart,p.rules,flow,5,9);
            own.surge=5.6;own.velocity=Vector3.forward*5.6f;own.ground_speed=own.water_speed=5.6;
            var contact=new RadarFix{obstacle_id="USV_02",peer=true,position=new Vector2(0,42),length=5,width=2};
            var snapshot=new System.Collections.Generic.List<RadarFix>{contact};
            pilot.Decide(ref own,snapshot);
            Assert(pilot.Event!=null && pilot.Event.status=="Accepted","expected a validated replan");
            var track=new ObstacleTrackManager();
            bool rejected=false;
            contact.observation_tick=5;contact.observation_timestamp=.1;contact.arrival_tick=5;
            try{track.Update(contact,4);}catch(InvalidDataException){rejected=true;}
            Assert(rejected,"future observation");
            Assert(Math.Abs(DynamicObstacleManager.Sweep(Vector2.left*10,Vector2.right*10))<1e-5,"tunneling");
            Debug.Log("P2d regression PASS dynamic peers, static veto, replan, observation boundary");
        }

        public static void Run(){
            var config=DynamicConfig.Parse(Text("dynamic_traffic"));
            PredictionChecks(config.rules);
            LocalChecks(config.rules);
            int count=0;
            foreach(var scene in config.scenarios)for(int v=0;v<3;v++){
                var m=MissionConfig.Parse(Text("mission"));m.durationSeconds=50;
                var world=new ScenarioBuilder(Path.Combine(Application.dataPath,".."),scene.map,m);
                world.SetSeed(world.profile.seed+v);
                var p=PlannerSettings.Parse(Text("planner_"+scene.map));
                PlannerMission.Configure(world,m,p);world.Generate();
                var a=DynamicObstacleSpawner.Create(config,scene,world.profile.seed,v);
                var b=DynamicObstacleSpawner.Create(config,scene,world.profile.seed,v);
                Assert(a.Length==a.Select(o=>o.object_id).Distinct().Count(),"ID");
                try{
                    using var manager=new DynamicObstacleManager(a,world.registry);
                    using var repeat=new DynamicObstacleManager(b,world.registry);
                    for(int t=1;t<=2500;t++){
                        manager.Prepare();manager.Commit();repeat.Prepare();repeat.Commit();
                        for(int j=0;j<a.Length;j++)Assert(a[j].state.simulation_tick==t &&
                            a[j].state.position==b[j].state.position && a[j].state.velocity.magnitude<=a[j].type.maxSpeed+.001f,"motion seed");
                    }
                    count++;
                }catch(Exception e){Debug.Log("P2d spawn FAIL "+scene.id+v+" "+e.Message);}
            }
            foreach(var scene in config.scenarios)for(int v=0;v<3;v++)FleetTest(config,scene,v);
            Assert(count==24,"traffic count "+count);
            Debug.Log("P2d-1 PASS 24 layouts replayed");
        }
    }
}
