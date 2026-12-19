using System;
using System.IO;
using UnityEngine;

namespace HmrUsv
{
    public static class NavigationChecks
    {
        static void Check(bool ok,string reason){
            if(!ok)throw new InvalidDataException("P2b "+reason);
        }
        static void Reject(Action test,string expected){
            try{test();}
            catch(InvalidDataException e) when(e.Message.Contains(expected)){
                Debug.Log("P2b expected rejection "+e.Message);
                return;
            }
            throw new Exception("Expected rejection "+expected);
        }
        public static void Run(){
            MotionChecks.Run();
            string root=Path.GetFullPath(Path.Combine(Application.dataPath,".."));
            foreach(var key in new[]{"S01","S02","S04"}){
                var m=MissionConfig.Parse(File.ReadAllText(Path.Combine(root,MissionConfig.RelativePath)));
                var world=new ScenarioBuilder(root,key,m);
                world.Generate();
                var profiles=MotionProfiles.Parse(File.ReadAllText(Path.Combine(root,"Configs","navigation_"+key+".json")),m);
                var boats=profiles.boats;
                var map=world.registry;
                var steps=(int)(m.durationSeconds*m.simulationHz);
                var recorded=new MotionState[steps,3];
                for(int pass=0;pass<2;pass++){
                    var c=new UsvMotionController[3];
                    var now=new MotionState[3];var next=new MotionState[3];
                    var peak=new double[3];var stopped=new int[3];
                    bool slowing=false,positive=false,negative=false;
                    for(int i=0;i<3;i++){
                        c[i]=new UsvMotionController(m.usvs[i],boats[i],new UniformCurrent(profiles.currentEast,profiles.currentNorth),profiles.seed+i,50);
                        c[i].Path.Preflight(map);
                        now[i]=c[i].Initial();
                        if(key=="S01" && i==1){
                            var samples=c[i].Path.samples;
                            Check(Math.Abs(samples[1].curvature-.025)<1e-8,"arc radius");
                        }
                    }
                    for(int t=1;t<steps;t++){
                        for(int i=0;i<3;i++){
                            var s=next[i]=c[i].Predict(now[i]);var p=boats[i];
                            var e=c[i].Path.Measure(s);
                            peak[i]=Math.Max(peak[i],Math.Abs(e.cross));
                            if(s.arrived && stopped[i]==0)stopped[i]=t;
                            if(stopped[i]>0)Check(s.arrived,"unstable stop");
                            Check(Math.Abs(s.yaw_rate)*p.minRadius<=s.water_speed+1e-5 &&
                                Math.Abs(s.yaw_rate)<=p.maxYawDegPerSec*Math.PI/180+1e-6 &&
                                new Vector2(s.acceleration.x,s.acceleration.z).magnitude<=p.maxAcceleration+.001 &&
                                s.water_speed<=p.maxSpeed+1e-5,"dynamics");
                            if(key=="S01" && i==0){
                                positive|=s.yaw_rate>.1;negative|=s.yaw_rate<-.1;
                                slowing|=s.surge_accel<-.2 && e.station<37 && s.surge>3 && s.waypoint==0;
                            }
                            if(pass==0)recorded[t,i]=s;
                            else{
                                var r=recorded[t,i];
                                Check(s.x==r.x && s.z==r.z && s.yaw==r.yaw && s.waypoint==r.waypoint &&
                                    s.ground_speed==r.ground_speed && s.arrived==r.arrived,"repeat");
                            }
                        }
                        UsvMotionController.CheckStep(map,now,next,"P2b");
                        (now,next)=(next,now);
                    }
                    for(int i=0;i<3;i++){
                        Debug.Log($"P2b {key} {i+1} peak={peak[i]} W={now[i].waypoint} stop={stopped[i]/50.0} x={now[i].x} z={now[i].z} slow={slowing}");
                        Check(stopped[i]>0 && now[i].waypoint==boats[i].waypoints.Length && peak[i]<1.5,"accuracy or termination");
                    }
                    if(key=="S01")Check(positive && negative && slowing,"S turn and braking");
                    if(pass==1 && key=="S04"){
                        var catalog=JsonUtility.FromJson<MaritimeCatalog>(world.catalogJson);
                        foreach(var type in catalog.types)if(type.type=="channel_buoy" || type.type=="warning_buoy"){
                            var pose=recorded[500,0];
                            var item=new MaritimeObject{object_id=type.type,object_type=type.type,position=pose.position,
                                size=type.size,navigation=type.policy};
                            map.objects.Add(item);
                            Reject(()=>c[0].Path.Preflight(map),type.type);
                            Reject(()=>UsvMotionController.CheckStep(map,new[]{recorded[499,0]},new[]{pose},"P2b"),type.type);
                            map.objects.Remove(item);
                        }
                        var p=boats[1];
                        p.waypoints=new[]{new Waypoint{x=0,z=-185},new Waypoint{x=2,z=-185}};
                        Reject(()=>new NavigationPath(m.usvs[1],p),"minimum radius");
                        p.waypoints=new[]{new Waypoint{x=24,z=-100}};
                        Reject(()=>new NavigationPath(m.usvs[1],p).Preflight(map),"pier");
                        p.waypoints=new[]{new Waypoint{x=48,z=-50}};
                        Reject(()=>new NavigationPath(m.usvs[1],p).Preflight(map),"blocked");
                        p.waypoints=new[]{new Waypoint{x=-46,z=-115}};
                        Reject(()=>new NavigationPath(m.usvs[1],p).Preflight(map),"shoreline");
                        foreach(int count in new[]{1,64}){
                            p.waypoints=new Waypoint[count];
                            for(int n=0;n<count;n++)p.waypoints[n]=new Waypoint{x=0,z=-190+3*(n+1)};
                            var follow=new UsvMotionController(m.usvs[1],p,new UniformCurrent(0,0),profiles.seed,50);
                            follow.Path.Preflight(map);
                            var v=follow.Initial();
                            for(int t=1;t<steps;t++)v=follow.Predict(v);
                            Check(v.waypoint==count && v.arrived,"variable waypoint count");
                            Debug.Log($"P2b {count} waypoint stop PASS");
                        }
                    }
                }
                Debug.Log("P2b "+key+" repeat PASS");
            }
        }
    }
}
