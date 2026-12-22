using System;
using System.IO;
using UnityEngine;

namespace HmrUsv
{
    // Computes values only. UsvPlatform.Commit is the sole writer of the hull transform.
    public sealed class UsvMotionController
    {
        const double Rad=Math.PI/180;
        readonly BoatConfig boat;
        readonly MotionProfile p;
        readonly IWaterCurrent flow;
        readonly System.Random rng;
        readonly double dt;
        public NavigationPath Path {get;}
        public UsvMotionController(BoatConfig boat, MotionProfile profile, IWaterCurrent flow, int seed, int hz)
        {
            this.boat=boat; p=profile; this.flow=flow; dt=1.0/hz;
            rng=new System.Random(seed);
            if(p.mode=="Waypoint" && p.minLookahead>0)Path=new NavigationPath(boat,p);
        }

        static double Clamp(double x,double limit)=>Math.Min(limit,Math.Max(-limit,x));
        static double Norm(double x,double y)=>Math.Sqrt(x*x+y*y);
        double Noise(double sigma)=>sigma==0?0:sigma*Math.Sqrt(-2*Math.Log(1-rng.NextDouble()))*
            Math.Cos(2*Math.PI*rng.NextDouble());

        static Quaternion Attitude(BoatConfig b,double time,float yaw)
        {
            double phase=time*(2*Math.PI)/b.motionPeriodSeconds;
            return Quaternion.Euler(b.pitchDeg*(float)Math.Sin(phase+.9),yaw,b.rollDeg*(float)Math.Sin(phase+.4));
        }

        static Vector3 Gyro(Quaternion before,Quaternion after,Quaternion body,double period)
        {
            Quaternion q=after*Quaternion.Inverse(before);
            Vector3 axis=new Vector3(q.x,q.y,q.z)*(q.w<0?-1:1);
            float len=axis.magnitude;
            float angle=len>1e-7f?2f*Mathf.Atan2(len,Mathf.Abs(q.w))/len:2f;
            return Quaternion.Inverse(body)*(axis*(angle/(float)period));
        }

        // Retain the previous analytic heave and centered IMU derivative for v4 runs.
        public static MotionState Legacy(BoatConfig b,int tick,int hz)
        {
            double time=(double)tick/hz, rate=2*Math.PI/b.motionPeriodSeconds;
            double phase=time*(2*Math.PI)/b.motionPeriodSeconds;
            var travel=Quaternion.Euler(0,b.headingDeg,0)*Vector3.forward*b.speedMetersPerSecond;
            // Retain the original float intermediate for byte-compatible v4 acceleration.
            float heave=b.heaveMeters*(float)Math.Sin(phase);
            var pos=b.start+travel*(float)time+Vector3.up*heave;
            var q=Attitude(b,time,b.headingDeg);
            var omega=Gyro(Attitude(b,time-.5/hz,b.headingDeg),Attitude(b,time+.5/hz,b.headingDeg),Quaternion.identity,1.0/hz);
            return new MotionState{
                tick=tick,x=pos.x,z=pos.z,yaw=b.headingDeg*Rad,position=pos,attitude=q,
                surge=b.speedMetersPerSecond,ground_speed=b.speedMetersPerSecond,water_speed=b.speedMetersPerSecond,
                velocity=travel+Vector3.up*(float)(b.heaveMeters*rate*Math.Cos(phase)),
                acceleration=Vector3.up*(float)(-heave*rate*rate),
                legacy=true,legacyWorldGyro=omega,gyro_body=Quaternion.Inverse(q)*omega
            };
        }

        public MotionState Initial()
        {
            var a=Legacy(boat,0,50);
            a.legacy=false;
            a.surge=p.initialSpeed;
            a.command_speed=p.commandSpeed;
            SetVelocity(ref a,0);
            Path?.UpdateProgress(ref a);
            a.gyro_body=Gyro(Attitude(boat,-dt,boat.headingDeg),a.attitude,a.attitude,dt);
            return a;
        }

        void SetVelocity(ref MotionState s,double time)
        {
            (s.current_east,s.current_north)=flow.At(s.x,s.z,time);
            double sn=Math.Sin(s.yaw),cs=Math.Cos(s.yaw);
            double east=s.surge*sn+s.sway*cs+s.current_east;
            double north=s.surge*cs-s.sway*sn+s.current_north;
            s.water_speed=Norm(s.surge,s.sway);
            s.ground_speed=Norm(east,north);
            double w=2*Math.PI/boat.motionPeriodSeconds;
            s.velocity=new Vector3((float)east,(float)(boat.heaveMeters*w*Math.Cos(time*w)),(float)north);
        }

        void Guidance(ref MotionState s)
        {
            if(Path!=null){Path.Guide(ref s);return;}
            s.command_speed=p.commandSpeed;
            s.command_rate=0;
            if(p.mode=="Straight")return;
            if(p.mode=="Turning"){ s.command_rate=p.turnDegPerSec*Rad; return; }
            double desired=p.headingDeg*Rad;
            if(p.mode=="Waypoint"){
                while(s.waypoint<p.waypoints.Length){
                    Waypoint w=p.waypoints[s.waypoint];
                    double dx=w.x-s.x,dz=w.z-s.z,dist=Norm(dx,dz);
                    if(dist<=p.waypointTolerance){s.waypoint++; continue;}
                    desired=Math.Atan2(dx,dz);
                    if(s.waypoint==p.waypoints.Length-1)
                        s.command_speed=Math.Min(s.command_speed,Math.Sqrt(1.4*p.maxAcceleration*dist));
                    break;
                }
                if(s.waypoint==p.waypoints.Length){s.arrived=true;s.command_speed=0;return;}
            }
            double error=desired-s.yaw;
            s.command_rate=p.headingGain*Math.Atan2(Math.Sin(error),Math.Cos(error));
        }

        public MotionState Predict(MotionState prev)=>Predict(prev,default,false);

        // P2d samples the same dynamics without consuming the live noise stream.
        public MotionState Predict(MotionState prev,AvoidanceCommand command,bool preview=false)
        {
            var s=prev;
            s.tick++;
            double time=s.tick*dt;
            if(command.enabled && command.rejoin && Path?.TerminalOnly==true)
                Path.Guide(ref s,command.speedLimit);
            else Guidance(ref s);
            if(command.enabled && !s.arrived){
                // Only an explicit signed steering command on a terminal-only route may request astern.
                s.command_speed=command.steer && command.speedLimit<0 && Path?.TerminalOnly==true
                    ? Math.Max(-.6*p.maxSpeed,command.speedLimit)
                    : Math.Min(s.command_speed,Math.Max(0,command.speedLimit));
                if(command.steer){
                    double e=command.headingDeg*Rad-prev.yaw;
                    s.command_rate=p.headingGain*Math.Atan2(Math.Sin(e),Math.Cos(e));
                }
            }
            double wanted=s.command_rate+(s.arrived || preview?0:Noise(p.yawNoiseDegPerSec)*Rad);
            double rate=prev.yaw_rate+(wanted-prev.yaw_rate)*(1-Math.Exp(-dt/p.steeringSeconds));
            // Reserve at least 25% of the acceleration budget for changing body velocity.
            double cap=Math.Min(p.maxYawDegPerSec*Rad,prev.water_speed/p.minRadius);
            if(prev.water_speed>0)cap=Math.Min(cap,.75*p.maxAcceleration/prev.water_speed);
            rate=Clamp(rate,cap);
            double budget=dt*(p.maxAcceleration-prev.water_speed*Math.Abs(rate));
            double du=s.command_speed-prev.surge+(s.arrived || preview?0:Noise(p.accelerationNoise)*dt);
            double dv=(-p.turnSlip*prev.surge*rate/p.swayDamping-prev.sway)*(1-Math.Exp(-p.swayDamping*dt));
            double delta=Norm(du,dv);
            double gain=delta>budget?budget/delta:1;
            // Brake through zero under the same acceleration budget, also on release.
            s.surge=prev.surge<0 || s.command_speed<0 ? prev.surge+du*gain : Math.Max(0,prev.surge+du*gain);
            s.sway=prev.sway+dv*gain;
            double speed=Norm(s.surge,s.sway);
            if(speed>p.maxSpeed){s.surge*=p.maxSpeed/speed; s.sway*=p.maxSpeed/speed;}
            s.yaw_rate=Clamp(rate,Norm(s.surge,s.sway)/p.minRadius);
            s.surge_accel=(s.surge-prev.surge)/dt;
            s.yaw=prev.yaw+s.yaw_rate*dt;
            SetVelocity(ref s,time);
            s.x+=.5*dt*((double)prev.velocity.x+s.velocity.x);
            s.z+=.5*dt*((double)prev.velocity.z+s.velocity.z);
            s.position=new Vector3((float)s.x,boat.start.y+boat.heaveMeters*(float)Math.Sin(time*2*Math.PI/boat.motionPeriodSeconds),(float)s.z);
            s.attitude=Attitude(boat,time,(float)(s.yaw/Rad%360));
            s.gyro_body=Gyro(prev.attitude,s.attitude,s.attitude,dt);
            s.acceleration=(s.velocity-prev.velocity)/(float)dt;
            Path?.UpdateProgress(ref s);
            return s;
        }

        // Fail closed before committing any vessel. No route search or steering from scene truth.
        public static void CheckStep(ObjectRegistry map,MotionState[] from,MotionState[] next,string phase="P2a")
        {
            float margin=map.hull_radius_m+map.clearance_m;
            for(int i=0;i<next.Length;i++){
                Vector3 a=from[i].position,b=next[i].position;
                string key=$"{phase} tick {next[i].tick} USV_{i+1:00}";
                if(!float.IsFinite(b.x+b.y+b.z+next[i].velocity.sqrMagnitude+next[i].acceleration.sqrMagnitude) ||
                   !WaterwayMap.Inside(WaterwayMap.Box(b,Vector3.one*(2*margin)),map.area_m*.5f))
                    throw new InvalidDataException(key+" outside waterway or nonfinite");
                foreach(var o in map.objects)
                    if(o.Blocks && WaterwayMap.Swept(a,b,o.Footprint,margin))
                        throw new InvalidDataException(key+" blocked by "+o.object_id);
                for(int j=0;j<i;j++){
                    Vector3 start=a-from[j].position,end=b-next[j].position;
                    start.y=end.y=0;
                    var delta=end-start;
                    float t=delta.sqrMagnitude>0?Mathf.Clamp01(-Vector3.Dot(start,delta)/delta.sqrMagnitude):0;
                    if((start+t*delta).magnitude<=2*margin)
                        throw new InvalidDataException(key+" conflicts with USV_"+(j+1).ToString("00"));
                }
            }
        }
    }
}
