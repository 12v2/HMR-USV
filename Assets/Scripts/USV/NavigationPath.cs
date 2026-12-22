using System;
using System.Collections.Generic;
using System.IO;
using UnityEngine;

namespace HmrUsv
{
    // Ordered, arc-length parameterized reference. No access to targets or map during guidance.
    public sealed class NavigationPath
    {
        [Serializable] public struct Node
        {
            public double x,z,s,yaw,curvature,speed;
            public int waypoint;
            public Vector3 World => new Vector3((float)x,0,(float)z);
        }
        public struct Error
        {
            public double station,cross,heading,speed;
        }
        const double Rad=Math.PI/180;
        readonly MotionProfile p;
        // P2d-R global spline knots are guidance only. The destination remains mandatory.
        public bool TerminalOnly {get;set;}
        public readonly Node[] samples;
        readonly double[] stations;
        public double Length=>samples[samples.Length-1].s;
        static double Norm(double x,double z)=>Math.Sqrt(x*x+z*z);
        static double Wrap(double a)=>Math.Atan2(Math.Sin(a),Math.Cos(a));
        static double Mix(double a,double b,double t)=>a+(b-a)*t;
        InvalidDataException Problem(string reason)=>new InvalidDataException("P2b "+p.id+": "+reason);

        public NavigationPath(BoatConfig boat,MotionProfile profile)
        {
            p=profile;
            int n=p.waypoints.Length;
            var w=new Waypoint[n+1];
            Array.Copy(p.waypoints,0,w,1,n);
            w[0]=new Waypoint{x=boat.start.x,z=boat.start.z,speed=p.commandSpeed};
            stations=new double[n+1];
            var yaw=new double[n+1];
            var chord=new double[n+1];
            var length=new double[n+1];
            yaw[0]=boat.headingDeg*Rad;
            for(int i=1;i<=n;i++){
                double dx=w[i].x-w[i-1].x,dz=w[i].z-w[i-1].z;
                length[i]=Norm(dx,dz);
                if(!(length[i]>=.05 && length[i]<=2000 && w[i].speed>=0 &&
                    w[i].speed<=p.maxSpeed && Math.Abs(w[i].arcDeg)<=180))
                    throw Problem($"invalid W{i}: check spacing, arcDeg and speed");
                if(w[i].speed==0)w[i].speed=p.commandSpeed;
                chord[i]=Math.Atan2(dx,dz);
                if(i>1)yaw[i-1]=chord[i-1]+.5*Wrap(chord[i]-chord[i-1]);
            }
            yaw[n]=chord[n];
            // Explicit circular legs impose tangent continuity on adjacent Hermite legs.
            for(int i=1;i<=n;i++){
                double a=w[i].arcDeg*Rad;
                if(a==0)continue;
                double start=chord[i]-a/2;
                if((i==1 || w[i-1].arcDeg!=0) && Math.Abs(Wrap(start-yaw[i-1]))>1e-5)
                    throw Problem($"arc tangent mismatch at W{i-1}");
                yaw[i-1]=start;yaw[i]=start+a;
            }
            var nodes=new List<Node>();
            for(int i=1;i<=n;i++){
                var a=w[i-1];var b=w[i];
                double turn=b.arcDeg*Rad,L=length[i];
                double ax=L*Math.Sin(yaw[i-1]),az=L*Math.Cos(yaw[i-1]);
                double bx=L*Math.Sin(yaw[i]),bz=L*Math.Cos(yaw[i]);
                double dx=b.x-a.x,dz=b.z-a.z;
                int count=Math.Max(12,(int)Math.Ceiling(5*L));
                for(int j=0;j<=count;j++){
                    double t=(double)j/count;
                    Node q=new Node();
                    if(turn!=0){
                        q.curvature=2*Math.Sin(turn/2)/L;
                        q.yaw=yaw[i-1]+turn*t;
                        double span=2*Math.Sin(turn*t/2)/q.curvature;
                        q.x=a.x+span*Math.Sin(yaw[i-1]+turn*t/2);
                        q.z=a.z+span*Math.Cos(yaw[i-1]+turn*t/2);
                    }else{
                        // Cubic Hermite interpolation. Derivatives give local heading and curvature.
                        double cx=3*dx-2*ax-bx,cz=3*dz-2*az-bz;
                        double ex=ax+bx-2*dx,ez=az+bz-2*dz;
                        q.x=a.x+t*(ax+t*(cx+t*ex));q.z=a.z+t*(az+t*(cz+t*ez));
                        double vx=ax+t*(2*cx+3*t*ex),vz=az+t*(2*cz+3*t*ez);
                        double ds=Norm(vx,vz);
                        if(ds<.001)throw Problem($"cusp near W{i}");
                        q.yaw=Math.Atan2(vx,vz);
                        q.curvature=(vz*(2*cx+6*t*ex)-vx*(2*cz+6*t*ez))/(ds*ds*ds);
                    }
                    double k=Math.Abs(q.curvature);
                    if(k*p.minRadius>1.000001)throw Problem($"minimum radius violated on leg W{i}");
                    q.speed=Mix(a.speed,b.speed,t);
                    if(k>1e-9)q.speed=Math.Min(q.speed,Math.Min(.9*p.maxYawDegPerSec*Rad/k,
                        Math.Sqrt(Math.Min(.6*p.maxAcceleration,p.turnAcceleration)/k)));
                    if(nodes.Count>0){
                        int last=nodes.Count-1;
                        var prev=nodes[last];
                        if(j==0){
                            prev.speed=Math.Min(prev.speed,q.speed);nodes[last]=prev;
                            continue;
                        }
                        q.s=prev.s+Norm(q.x-prev.x,q.z-prev.z);
                    }
                    if(j==count){q.waypoint=i;stations[i]=q.s;}
                    nodes.Add(q);
                }
            }
            samples=nodes.ToArray();
            // Backward braking envelope leaves acceleration available for turning and side slip.
            samples[samples.Length-1].speed=0;
            for(int i=samples.Length-2;i>=0;i--){
                var b=samples[i+1];
                samples[i].speed=Math.Min(samples[i].speed,
                    Math.Sqrt(b.speed*b.speed+.8*p.maxAcceleration*(b.s-samples[i].s)));
            }
        }

        public void Preflight(ObjectRegistry map)
        {
            float r=map.hull_radius_m+map.clearance_m;
            for(int i=1;i<samples.Length;i++){
                var a=samples[i-1].World;var b=samples[i].World;
                if(!WaterwayMap.Inside(WaterwayMap.Box(b,Vector3.one*(2*r)),map.area_m*.5f))
                    throw Problem($"outside waterway at {samples[i].s:F2} m");
                foreach(var o in map.objects)
                    if(o.Blocks && WaterwayMap.Swept(a,b,o.Footprint,r))
                        throw Problem($"planned path blocked by {o.object_id} ({o.object_type}) at {samples[i].s:F2} m");
            }
        }

        static double Fraction(Node a,Node b,double x,double z)
        {
            return Math.Clamp(((x-a.x)*(b.x-a.x)+(z-a.z)*(b.z-a.z))/((b.s-a.s)*(b.s-a.s)),0,1);
        }

        // Projection stays on the current branch even when a route crosses itself.
        public Error Measure(MotionState s)
        {
            var a=samples[s.pathSegment];var b=samples[s.pathSegment+1];
            double t=Fraction(a,b,s.x,s.z);
            double yaw=a.yaw+Wrap(b.yaw-a.yaw)*t;
            return new Error{station=Mix(a.s,b.s,t),heading=Wrap(yaw-s.yaw),
                cross=(s.x-Mix(a.x,b.x,t))*Math.Cos(yaw)-(s.z-Mix(a.z,b.z,t))*Math.Sin(yaw),
                speed=Mix(a.speed,b.speed,t)};
        }

        public void UpdateProgress(ref MotionState s)
        {
            // A controlled retreat may traverse earlier segments. Walk neighbours
            // only; never jump to a different branch at a self-intersection.
            if(TerminalOnly && s.surge<0){
                while(s.pathSegment>0 &&
                    Fraction(samples[s.pathSegment],samples[s.pathSegment+1],s.x,s.z)<=1e-9 &&
                    Fraction(samples[s.pathSegment-1],samples[s.pathSegment],s.x,s.z)<1-1e-9)
                    s.pathSegment--;
            }
            while(s.pathSegment<samples.Length-2 &&
                Fraction(samples[s.pathSegment],samples[s.pathSegment+1],s.x,s.z)>=1-1e-9)
                s.pathSegment++;
            var e=Measure(s);
            if(TerminalOnly){
                var goal=p.waypoints[p.waypoints.Length-1];
                if(Norm(goal.x-s.x,goal.z-s.z)<=p.waypointTolerance && Length-e.station<=p.waypointTolerance*1.1)
                    s.waypoint=p.waypoints.Length;
            }
            while(!TerminalOnly && s.waypoint<p.waypoints.Length){
                var w=p.waypoints[s.waypoint];
                double left=stations[s.waypoint+1]-e.station;
                if(left < -p.waypointTolerance)throw Problem($"missed W{s.waypoint+1} at tick {s.tick}");
                if(left>p.waypointTolerance*1.1 || Norm(w.x-s.x,w.z-s.z)>p.waypointTolerance)break;
                s.waypoint++;
            }
            var end=samples[samples.Length-1];
            double distance=Norm(end.x-s.x,end.z-s.z);
            s.arrived=s.waypoint==p.waypoints.Length && distance<=p.waypointTolerance && s.ground_speed<.03;
            if(e.station>=Length-1e-6 && distance>p.waypointTolerance)
                throw Problem($"terminal overshoot at tick {s.tick}");
        }

        public void Guide(ref MotionState s,double transitLimit=0)
        {
            s.command_rate=s.command_speed=0;
            if(s.arrived)return;
            var e=Measure(s);
            double left=Length-e.station;
            if(left<=Math.Min(.1,.25*p.waypointTolerance) && s.waypoint==p.waypoints.Length)return;
            s.command_speed=e.speed;
            double preview=Math.Max(p.minLookahead,p.lookaheadSeconds*s.ground_speed);
            double aim=Math.Min(Length,e.station+preview);
            int j=s.pathSegment+1;
            while(samples[j].s<aim)j++;
            var a=samples[j-1];var b=samples[j];
            double t=(aim-a.s)/(b.s-a.s);
            double dx=Mix(a.x,b.x,t)-s.x,dz=Mix(a.z,b.z,t)-s.z;
            double bearing=Math.Atan2(dx,dz);
            double beta=Math.Atan2(s.sway,Math.Max(.1,s.surge));
            double alpha=Wrap(bearing-s.yaw-beta);
            // Pure pursuit. Bound terminal gain to avoid chasing the endpoint at low speed.
            double k=2*Math.Sin(alpha)/Math.Max(Norm(dx,dz),.5*p.minLookahead);
            if(transitLimit>0 && TerminalOnly && left>p.minLookahead){
                // Transit only while returning. Taper back to the leg speed before the goal;
                // apply the same lateral acceleration and yaw envelopes as the spline.
                double cap=Math.Min(transitLimit,Math.Sqrt(e.speed*e.speed+
                    .8*p.maxAcceleration*(left-p.minLookahead)));
                double curvature=Math.Max(Math.Abs(k),Math.Abs(samples[s.pathSegment].curvature));
                if(curvature>1e-9)cap=Math.Min(cap,Math.Min(.9*p.maxYawDegPerSec*Rad/curvature,
                    Math.Sqrt(Math.Min(.6*p.maxAcceleration,p.turnAcceleration)/curvature)));
                s.command_speed=Math.Max(e.speed,cap);
            }
            s.command_rate=Math.Clamp(k*s.ground_speed,-p.maxYawDegPerSec*Rad,p.maxYawDegPerSec*Rad);
        }
    }
}
