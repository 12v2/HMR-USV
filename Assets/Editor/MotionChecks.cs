using System;
using System.IO;
using UnityEngine;

namespace HmrUsv
{
    public static class MotionChecks
    {
        static void Check(bool ok,string msg){if(!ok)throw new InvalidDataException("P2A "+msg);}
        static void Near(double x,double y,double tol,string msg)=>Check(Math.Abs(x-y)<=tol,msg+" "+x+" vs "+y);
        static void Blocked(Action a){
            try{a();}catch(InvalidDataException){return;}
            throw new Exception("P2A expected rejection");
        }
        public static void Run()
        {
            ScenarioChecks.Run();
            string root=Path.GetFullPath(Path.Combine(Application.dataPath,".."));
            var m=MissionConfig.Parse(File.ReadAllText(Path.Combine(root,MissionConfig.RelativePath)));
            var json=File.ReadAllText(Path.Combine(root,"Configs","motion_profiles.json"));
            var world=new ScenarioBuilder(root,"S01",m);
            world.Generate();
            var profiles=MotionProfiles.Parse(json,m);
            var b=MissionConfig.Parse(File.ReadAllText(Path.Combine(root,MissionConfig.RelativePath))).usvs[0];
            b.start=Vector3.zero;b.heaveMeters=b.pitchDeg=b.rollDeg=0;
            var p=MotionProfiles.Parse(json,m).boats[0];
            p.mode="Straight";p.initialSpeed=p.commandSpeed=5;
            UsvMotionController Make()=>new UsvMotionController(b,p,new UniformCurrent(0,0),7,50);
            var c=Make();
            var s=c.Initial();
            for(int k=1;k<=1000;k++){
                s=c.Predict(s);
                Near(s.z,.1*k,1e-5,"constant");
                Near((s.position-UsvMotionController.Legacy(b,k,50).position).magnitude,0,2e-5,"legacy");
            }
            Debug.Log("P2A straight 20 s and legacy PASS");
            p.commandSpeed=0;
            for(int k=0;k<150;k++){
                s=c.Predict(s);
                Check(s.surge_accel<=0 && -s.surge_accel<=p.maxAcceleration+1e-8,"braking limit");
            }
            Near(s.surge,0,1e-6,"stop");
            p.commandSpeed=4;
            for(int k=0;k<100;k++){
                s=c.Predict(s);
                Check(s.surge_accel>=0 && s.surge_accel<=p.maxAcceleration+1e-8,"acceleration limit");
            }
            Near(s.surge,4,1e-6,"accelerated");
            Debug.Log("P2A acceleration and braking PASS");
            p.mode="Turning"; p.turnSlip=0; p.initialSpeed=4;
            c=Make();s=c.Initial();
            for(int k=0;k<600;k++)s=c.Predict(s);
            var start=s;
            for(int k=0;k<1800;k++){
                s=c.Predict(s);
                Near(s.yaw_rate,Math.PI/18,1e-7,"angular rate");
                Near(s.gyro_body.y,s.yaw_rate,1e-4,"body yaw");
                Near(s.acceleration.magnitude,4*Math.PI/18,1e-4,"centripetal acceleration");
            }
            var closure=(s.position-start.position).magnitude;
            Near(closure,0,.001,"circle closure");
            p.turnDegPerSec=500;p.minRadius=20;
            for(int k=0;k<300;k++){
                s=c.Predict(s);
                Check(Math.Abs(s.yaw_rate)<=.2000001,"radius bound");
            }
            Near(s.water_speed/s.yaw_rate,20,1e-5,"minimum radius");
            Debug.Log("P2A constant yaw / gyro / minimum radius PASS closure_m="+closure);
            p.mode="HeadingHold";b.headingDeg=350;p.headingDeg=10;
            c=Make();s=c.Initial();
            for(int k=0;k<1200;k++)s=c.Predict(s);
            Near(s.yaw*180/Math.PI,370,.002,"heading wrap");
            Debug.Log("P2A heading hold PASS");
            p.mode="Straight"; b.headingDeg=0;
            c=new UsvMotionController(b,p,new UniformCurrent(1,-.5),7,50);s=c.Initial();
            for(int k=0;k<500;k++)s=c.Predict(s);
            Near(s.x,10,1e-4,"east flow");Near(s.z,35,1e-4,"north flow");Near(s.water_speed,4,1e-5,"water speed");
            p.accelerationNoise=.1;p.yawNoiseDegPerSec=.2;
            c=Make();var d=Make();s=c.Initial();var replica=d.Initial();
            for(int k=0;k<100;k++){s=c.Predict(s);replica=d.Predict(replica);}
            Check(s.yaw==replica.yaw && s.yaw!=0,"noise replay");
            Debug.Log("P2A current and seeded noise PASS");
            var map=new ObjectRegistry{area_m=400,hull_radius_m=3,clearance_m=1};
            MotionState At(float x,float z)=>new MotionState{position=new Vector3(x,0,z)};
            var old=new[]{At(-10,0),At(10,0)};
            var proposed=new[]{At(10,0),At(-10,0)};
            Blocked(()=>UsvMotionController.CheckStep(map,old,proposed));
            map.objects.Add(new MaritimeObject{position=Vector3.zero,size=Vector3.one,navigation="blocked"});
            Blocked(()=>UsvMotionController.CheckStep(map,new[]{old[0]},new[]{proposed[0]}));
            Blocked(()=>UsvMotionController.CheckStep(map,new[]{old[0]},new[]{At(-199,0)}));
            Debug.Log("P2A safety PASS");
            var controls=new UsvMotionController[3];
            var now=new MotionState[3];var next=new MotionState[3];
            for(int i=0;i<3;i++){
                controls[i]=new UsvMotionController(m.usvs[i],profiles.boats[i],
                    new UniformCurrent(profiles.currentEast,profiles.currentNorth),profiles.seed+i,50);
                now[i]=controls[i].Initial();
            }
            double peakSway=0;
            for(int k=1;k<3800;k++){
                for(int i=0;i<3;i++){
                    var v=next[i]=controls[i].Predict(now[i]);
                    var q=profiles.boats[i];
                    peakSway=Math.Max(peakSway,Math.Abs(v.sway));
                    Check(v.water_speed<=q.maxSpeed+1e-6 && Math.Abs(v.yaw_rate)<=q.maxYawDegPerSec*Math.PI/180+1e-6,"limits");
                    Check(Math.Abs(v.yaw_rate)*q.minRadius<=v.water_speed+1e-6,"radius");
                    Check(Math.Sqrt(v.acceleration.x*v.acceleration.x+v.acceleration.z*v.acceleration.z)<=q.maxAcceleration+.001,"planar acceleration");
                }
                UsvMotionController.CheckStep(world.registry,now,next);
                (now,next)=(next,now);
            }
            for(int i=0;i<3;i++)Debug.Log($"P2A {i+1} x={now[i].x} z={now[i].z} yaw={now[i].yaw} wp={now[i].waypoint}");
            Check(peakSway>0 && now[2].arrived && now[2].water_speed<.01,"waypoint stop");
            Debug.Log("P2A three vessels / waypoints PASS");
        }
    }
}
