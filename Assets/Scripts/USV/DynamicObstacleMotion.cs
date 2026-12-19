using System;
using System.IO;
using UnityEngine;

namespace HmrUsv
{
    // Simulator side only. The observation API never returns this object.
    public sealed class DynamicObstacleMotion
    {
        readonly TrafficSpec spec;
        readonly DynamicType type;
        readonly Vector2 current;
        readonly System.Random random;
        float course,speed;
        int waypoint;
        bool atBerth;
        double leaveAt;
        public bool AtBerth=>atBerth;
        public string Berth=>spec.berthId;
        public int Circuit{get;private set;}
        public string BerthEvent{get;private set;}
        void Voyage(MovingPose a,MovingPose next){
            var nodes=spec.points;
            if(nodes==null || nodes.Length<2 || spec.legSpeeds?.Length!=nodes.Length ||
                spec.legSpeeds[waypoint]<=0 || spec.routeTolerance<=0)throw new InvalidDataException("Invalid scheduled voyage");
            bool end=waypoint==nodes.Length-1;
            bool berth=end && !string.IsNullOrEmpty(spec.berthId);
            var delta=nodes[waypoint]-a.position;
            if(atBerth){
                speed=0;course=a.heading;
                if(!spec.repeatRoute || next.simulation_timestamp<leaveAt)return;
                atBerth=false;BerthEvent="departing";waypoint=0;Circuit++;delta=nodes[0]-a.position;berth=false;
            }else if(!berth && delta.magnitude<Mathf.Max(spec.routeTolerance,a.velocity.magnitude*1.35f)){
                if(end && !spec.repeatRoute){speed=0;course=a.heading;return;}
                if(++waypoint==nodes.Length){waypoint=0;Circuit++;}
                delta=nodes[waypoint]-a.position;
                berth=waypoint==nodes.Length-1 && !string.IsNullOrEmpty(spec.berthId);
            }
            if(next.simulation_tick%75==1)weave=(float)(random.NextDouble()-.5)*4;
            float swell=spec.roughness*Mathf.Sin((float)next.simulation_timestamp*1.27f);
            course=Mathf.Atan2(delta.x,delta.y)*Mathf.Rad2Deg+weave+swell*3;
            speed=spec.legSpeeds[waypoint]*(1-.11f*spec.roughness+.05f*swell);
            if(Mathf.Abs(Mathf.DeltaAngle(a.heading,course))>38)speed=Mathf.Min(.75f,speed);
            if(berth){
                speed=Mathf.Min(speed,Mathf.Sqrt(1.65f*type.acceleration*Mathf.Max(0,delta.magnitude-1)));
                if(delta.magnitude<=1.25f){
                    speed=0;course=a.heading;
                    if(a.velocity.magnitude<.025f){atBerth=true;leaveAt=next.simulation_timestamp+spec.berthSeconds;BerthEvent="moored";}
                }
            }
            if(YieldTo!=null)speed=0;
        }
        public string Mode=>spec.mode;
        public DynamicObstacleMotion(TrafficSpec spec,DynamicType t,Vector2 flow,int seed,float heading,float speed){
            this.spec=spec;type=t;current=flow;random=new System.Random(seed);
            course=heading;this.speed=speed;
        }
        public int RouteIndex=>waypoint;
        public string YieldTo {get;private set;}
        float weave;
        // Scripted environment traffic only. Neither the USV planner nor its tracks see this state.
        public void SetTrafficPriority(DynamicObstacle[] vehicles,int self){
            YieldTo=null;
            if(Mode!="HarborRoute" && Mode!="Voyage")return;
            var a=vehicles[self];
            for(int j=0;j<self;j++){
                var b=vehicles[j];
                if(b.state.velocity.sqrMagnitude<.05f)continue;
                var d=b.state.position-a.state.position;
                var v=b.state.velocity-MovingPose.Direction(a.state.heading)*spec.speed;
                float time=-Vector2.Dot(d,v)/Mathf.Max(.01f,v.sqrMagnitude);
                if(time>0 && time<7 && (d+v*time).magnitude<a.type.Radius+b.type.Radius+3){
                    YieldTo=b.object_id;break;
                }
            }
        }
        public MovingPose Step(MovingPose a){
            const float dt=.02f;
            var s=a;s.simulation_tick++;s.simulation_timestamp=s.simulation_tick/50.0;
            BerthEvent=null;
            switch(Mode){
                case "Voyage":Voyage(a,s);break;
                case "HarborRoute":{
                    if(spec.points==null || spec.points.Length==0)throw new InvalidDataException("Missing harbor itinerary");
                    var delta=spec.points[waypoint]-a.position;
                    if(delta.magnitude<Mathf.Max(2,a.velocity.magnitude*1.25f) && waypoint+1<spec.points.Length)
                        delta=spec.points[++waypoint]-a.position;
                    if(s.simulation_tick%75==1)weave=(float)(random.NextDouble()-.5)*6;
                    course=Mathf.Atan2(delta.x,delta.y)*Mathf.Rad2Deg+weave;
                    speed=s.simulation_timestamp<spec.changeAt?spec.speed:spec.newSpeed;
                    if(waypoint==spec.points.Length-1)
                        speed=Mathf.Min(speed,Mathf.Sqrt(2*type.acceleration*Mathf.Max(0,delta.magnitude-1.5f)));
                    if(YieldTo!=null)speed=0;
                    if(delta.magnitude<1.6f){speed=0;course=a.heading;}
                    break;
                }
                case "StraightMotion":break;
                case "ConstantTurn":course+=spec.turnDeg*dt;break;
                case "WaypointMotion":
                    if(spec.points==null || spec.points.Length==0)throw new InvalidDataException("Missing traffic waypoints");
                    var d=spec.points[waypoint]-a.position;
                    if(d.magnitude<2 && waypoint+1<spec.points.Length)d=spec.points[++waypoint]-a.position;
                    if(d.magnitude<2)speed=0;else course=Mathf.Atan2(d.x,d.y)*Mathf.Rad2Deg;
                    break;
                case "VariableSpeed":
                    if(s.simulation_timestamp>=spec.changeAt){speed=spec.newSpeed;course=spec.newHeading;}
                    break;
                case "RandomManeuver":
                    if(s.simulation_tick%150==0){
                        course+=(float)(random.NextDouble()-.5)*55;
                        speed=spec.speed*(float)(.65+.6*random.NextDouble());
                    }
                    break;
                case "DriftMotion":course=Mathf.Atan2(current.x,current.y)*Mathf.Rad2Deg;speed=current.magnitude;break;
                case "Stationary":speed=0;break;
                default:throw new InvalidDataException("Unknown motion "+Mode);
            }
            s.heading=Mathf.MoveTowardsAngle(a.heading,course,type.maxTurnDeg*dt);
            float v=Mathf.MoveTowards(a.velocity.magnitude,Mathf.Clamp(speed,0,type.maxSpeed),type.acceleration*dt);
            s.velocity=MovingPose.Direction(s.heading)*v;
            s.angular_velocity=Mathf.DeltaAngle(a.heading,s.heading)*50;
            s.acceleration=(s.velocity-a.velocity)*50;
            s.position+=(s.velocity+a.velocity)*(.5f*dt);
            return s;
        }
    }
}
