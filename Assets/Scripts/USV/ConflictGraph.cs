using System;
using System.Collections.Generic;
using System.Linq;
using System.IO;
using UnityEngine;

namespace HmrUsv
{
    [Serializable] public sealed class ConflictEdge
    {
        public string candidate,obstacle;
        public float time_s,margin;
    }
    [Serializable] public sealed class Passage
    {
        public string encounter,order;
        public float width,required_pair,required_single,section_z;
        public bool one_way,impossible,waiting_verified;
        public Vector2 wait_position;
        // Channel axis is north/south for S04. Use the connected water interval at this station.
        public static float Width(StaticChart chart,float x,float z,float halfDepth){
            float l=-chart.half,r=chart.half;
            foreach(var b in chart.obstacles){
                if(b.yMax<z-halfDepth || b.yMin>z+halfDepth)continue;
                if(b.xMax<x)l=Mathf.Max(l,b.xMax);
                else if(b.xMin>x)r=Mathf.Min(r,b.xMin);
                else return 0;
            }
            return r-l;
        }
        public static Passage Assess(StaticChart chart,ObstacleInflation h,float incoming,float buffer,Vector2 start,Vector2 end,string id){
            var p=new Passage{encounter=id,order="ParallelEligible",required_single=h.minimumWidth,
                required_pair=h.sweptRadius+h.radius+buffer+2*incoming+buffer,width=chart.half*2};
            int n=Mathf.Max(1,Mathf.CeilToInt(Mathf.Abs(end.y-start.y)));
            for(int i=0;i<=n;i++){
                var at=Vector2.Lerp(start,end,(float)i/n);
                float w=Width(chart,at.x,at.y,h.sweptRadius+.5f);
                if(w<p.width){p.width=w;p.section_z=at.y;}
            }
            p.impossible=p.width<=p.required_single;
            p.one_way=p.width<=p.required_pair;
            if(p.one_way)p.order=p.impossible?"NoFeasiblePassage":"IncomingFirst";
            return p;
        }
    }
    public sealed class Intent
    {
        public string sender;
        public int tick;
        public Vector2[] points;
        public float envelope;
    }
    [Serializable] public sealed class ConflictGraph
    {
        public List<ConflictEdge> edges=new List<ConflictEdge>();
        public Passage passage;
        public int priority,candidates,feasible;
        public string selected;
        public string[] received;
        public Vector2[] proposed;
    }

    // Agent-local, finite-horizon candidate graph. Vertices are actions and observed tracks / broadcast intentions.
    public sealed class CooperativeRollout
    {
        readonly StaticChart chart;
        readonly ObstacleInflation hull;
        readonly AvoidanceRules rules;
        readonly RevisionSettings options;
        readonly string id;
        readonly bool restricted;
        readonly RevisionTracker filter;
        readonly int steps;
        public ConflictGraph graph;
        public Intent published;
        sealed class Tube
        {
            public string id;
            public Vector2[] center;
            public float[] distance;
        }
        readonly List<Tube> tubes=new List<Tube>();
        sealed class Leg
        {
            public string name;
            public AvoidanceCommand cmd;
            public int turn,release,brake;
            public bool holdAfterBraking;
            public bool Astern=>cmd.speedLimit<0;
            public float bias;
            public AvoidanceCommand At(int t){
                var a=cmd;
                // Rolling the horizon past a planned stop must not inject a new
                // departure. Only a fresh, validated decision can release a pocket.
                if(t>=release && !holdAfterBraking)return default;
                if(Astern && t>=brake)return new AvoidanceCommand{enabled=true,speedLimit=0};
                if(t>=turn){
                    if(a.rejoin)a.steer=false;
                    else a.headingDeg=a.parallelDeg;
                }
                return a;
            }
        }
        Leg active;
        NavigationPath interrupted;
        double resumeStation;
        float routeYaw;
        // Only the search leg uses a persistent checkpoint. Never bind it to a new path.
        bool NeedsReturn(MotionState s,UsvMotionController c,MotionProfile p){
            if(interrupted==null)return false;
            var e=c.Path.Measure(s);
            if(interrupted!=c.Path || s.arrived || (s.surge>0 && active?.Astern!=true &&
                e.station>=resumeStation &&
                Math.Abs(e.cross)<=p.waypointTolerance && Math.Abs(e.heading)<=p.waypointTolerance/p.minLookahead)){
                interrupted=null;return false;
            }
            return true;
        }
        int anchor;
        public CooperativeRollout(StaticChart chart,ObstacleInflation h,AvoidanceRules rules,RevisionSettings options,
            string id,bool restricted,RevisionTracker filter){
            this.chart=chart;hull=h;this.rules=rules;this.options=options;this.id=id;this.restricted=restricted;
            this.filter=filter;steps=Mathf.CeilToInt(rules.lookahead*10);
        }
        void Build(MotionState s,List<ObstacleTrack> tracks,List<Intent> intents){
            tubes.Clear();
            var origin=MovingPose.Flat(s.position);
            graph=new ConflictGraph{priority=intents.Count,received=intents.Select(i=>i.sender).ToArray()};
            foreach(var o in tracks){
                if(o.peer && intents.Any(x=>x.sender==o.obstacle_id))continue;
                var tube=new Tube{id=o.obstacle_id,center=new Vector2[steps+1],distance=new float[steps+1]};
                float residual=filter.Innovation(o.obstacle_id);
                for(int k=0;k<=steps;k++){
                    var f=RevisionForecast.At(o,k*.1f,residual);
                    tube.center[k]=f.predicted_position;
                    float extra=options.extraMargin+Mathf.Min(1.6f,.21f*Mathf.Sqrt(f.predicted_covariance))+(float)o.observation_age*.35f;
                    tube.distance[k]=o.peer?hull.sweptRadius+o.radius+1.6f+.15f:
                        hull.radius+o.radius+rules.buffer+extra;
                }
                tubes.Add(tube);
                var delta=tube.center[0]-origin;
                if(restricted && delta.y>0 && Mathf.Abs(delta.x)<15 && o.estimated_velocity.y<-.3f){
                    var p=Passage.Assess(chart,hull,o.radius,rules.buffer,origin,new Vector2(origin.x,tube.center[0].y),o.obstacle_id);
                    if(graph.passage==null || p.width<graph.passage.width)graph.passage=p;
                }
            }
            foreach(var intent in intents){
                if(intent.tick!=s.tick || intent.points.Length!=steps+1)throw new InvalidDataException("Stale intention");
                tubes.Add(new Tube{id="Intent/"+intent.sender,center=intent.points,
                    distance=Enumerable.Repeat(hull.sweptRadius+intent.envelope+.2f,steps+1).ToArray()});
            }
        }
        sealed class Option
        {
            public Leg leg;
            public Vector2[] path;
            public float score,reserve; public bool chartFree;
            public bool valid;
            public int offset;
        }

        Option Test(MotionState s,UsvMotionController c,Leg leg,int offset=0){
            graph.candidates++;
            var path=new Vector2[steps+1];path[0]=MovingPose.Flat(s.position);
            float[] margins=Enumerable.Repeat(999f,tubes.Count).ToArray();
            float[] times=new float[tubes.Count];
            bool ok=true;
            float start=(float)c.Path.Measure(s).station;
            int k=0;
            void Block(string obstacle){
                graph.edges.Add(new ConflictEdge{candidate=leg.name,obstacle=obstacle,time_s=.1f*k});ok=false;
            }
            try{
                for(k=1;k<=steps;k++){
                    for(int j=0;j<5;j++)s=c.Predict(s,leg.At(offset+(k-1)*5+j),true);
                    path[k]=MovingPose.Flat(s.position);
                    if(!chart.Free(MovingPose.World(path[k-1]),s.position,hull.sweptRadius+.12f)){
                        Block("Chart");break;
                    }
                    for(int i=0;i<tubes.Count;i++){
                        var t=tubes[i];
                        float m=DynamicObstacleManager.Sweep(path[k-1]-t.center[k-1],path[k]-t.center[k])-t.distance[k];
                        if(m<margins[i]){margins[i]=m;times[i]=k*.1f;}
                    }
                }
            }catch(InvalidDataException){Block("PathLimit");}
            if(k<=steps)for(int i=k;i<=steps;i++)path[i]=path[k-1];
            bool possible=ok && graph.passage?.one_way!=true;
            float reserve=100;
            for(int i=0;i<tubes.Count;i++)if(margins[i]<=0){
                reserve=Mathf.Min(reserve,times[i]+.65f*margins[i]);
                if(tubes[i].id.StartsWith("Intent/"))possible=false;
                graph.edges.Add(new ConflictEdge{candidate=leg.name,obstacle=tubes[i].id,time_s=times[i],margin=margins[i]});ok=false;
            }
            if(graph.passage?.one_way==true){
                var p=graph.passage;
                if(leg.name!="Wait" || p.impossible || path.Any(v=>v.y+hull.sweptRadius>=p.section_z))
                    Block("OneWay");
                if(ok && s.ground_speed<.03){p.wait_position=path[steps];p.waiting_verified=true;}
                else ok=false;
            }
            if((leg.name=="Wait" || (leg.Astern && leg.brake<leg.release)) && ok && s.ground_speed>=.03)ok=false;
            if(ok)graph.feasible++;
            var e=c.Path.Measure(s);
            float cost=leg.bias+.38f*(float)Math.Abs(e.cross)-((float)e.station-start)
                +Mathf.Max(0,2-(margins.Length==0?3:margins.Min()))*.8f;
            return new Option{leg=leg,path=path,score=cost,reserve=reserve,chartFree=possible,valid=ok,offset=offset};
        }

        public bool CheckNew(MotionState s,UsvMotionController c){
            var option=Test(s,c,new Leg{name="Replan"});
            if(!option.valid)return false;
            active=null;interrupted=null;Publish(option,s.tick);return true;
        }
        void Publish(Option chosen,int tick){
            graph.selected=chosen.leg.name;
            graph.proposed=chosen.path.Where((v,k)=>k%10==0).ToArray();
            published=new Intent{sender=id,tick=tick,envelope=hull.sweptRadius,points=chosen.path};
        }

        public Decision Choose(MotionState s,UsvMotionController c,MotionProfile profile,List<ObstacleTrack> tracks,
            Risk worst,List<Intent> intents,bool returning,bool roleLeg=false,float searchTransit=0){
            Build(s,tracks,intents);
            bool search=roleLeg && searchTransit>0 && !restricted && !options.Degraded && c.Path.TerminalOnly;
            bool returningToLeg=search && NeedsReturn(s,c,profile);
            var best=Test(s,c,new Leg{name=returning?"Resume":"Follow"});
            if(active!=null && s.tick-anchor<active.release){
                var held=Test(s,c,active,s.tick-anchor);
                if(held.valid && (!best.valid || (s.tick-anchor<active.turn &&
                    (!active.holdAfterBraking || tubes.Count>0))))best=held;
            }
            if(!best.valid){
                var escape=best;
                float speed=(float)profile.commandSpeed;
                float yaw=(float)(s.yaw+c.Path.Measure(s).heading)*Mathf.Rad2Deg;
                void Offer(Leg leg){
                    var x=Test(s,c,leg);
                    if(x.chartFree && (!escape.chartFree || x.reserve>escape.reserve))escape=x;
                    if(x.valid && (!best.valid || x.score<best.score))best=x;
                }
                foreach(float f in new[]{.78f,.5f,.26f,0f}){
                    Offer(new Leg{name=f==0?"Wait":"Slow"+Mathf.RoundToInt(100*f),release=steps*5,
                        cmd=new AvoidanceCommand{enabled=true,speedLimit=speed*f}});
                }
                if(graph.passage?.one_way!=true && !s.arrived && c.Path.Length-c.Path.Measure(s).station>12){
                    foreach(float angle in new[]{22f,-22f,38f,-38f,56f,-56f})
                    foreach(int seconds in new[]{3,5}){
                        Offer(new Leg{name=(angle>0?"Starboard":"Port")+Mathf.Abs(angle)+"_"+seconds,
                            bias=Mathf.Abs(angle)*.055f+(angle<0?.35f:0),turn=seconds*50,release=(seconds+3)*50,
                            cmd=new AvoidanceCommand{enabled=true,steer=true,speedLimit=speed,headingDeg=yaw+angle,parallelDeg=yaw}});
                    }
                }
                // A stationary hold can itself lie in the approaching contact's swept tube.
                // Full-circle contacts only. Never introduce an unverified reverse in the
                // least-risk fallback. Recheck every 5 Hz update including during braking.
                if(!best.valid && roleLeg && !options.Degraded && !restricted && !s.arrived &&
                   graph.passage?.one_way!=true && c.Path.TerminalOnly && tubes.Count>0){
                    float astern=(float)(.6*profile.maxSpeed);
                    int horizon=steps*5;
                    int stopTicks=Mathf.CeilToInt(50*(astern/(float)profile.maxAcceleration+1.5f));
                    float bow=(float)s.yaw*Mathf.Rad2Deg;
                    // Hold the pre-encounter tangent, not a new turn relative to the
                    // changing bow on every retry. The stern moves opposite to the bow.
                    float axis=returningToLeg?routeYaw:yaw;
                    // A short stop directly ahead of a closing vessel can turn into repeated
                    // withdrawals. Try one lateral arc with countersteer and a complete stop.
                    // Only on the first encounter, and never if there is no crossing threat.
                    var origin=MovingPose.Flat(s.position);
                    if(search && !returningToLeg && horizon>stopTicks &&
                       tubes.Any(t=>(t.center[0]-origin).magnitude>t.distance[0] &&
                           DynamicObstacleManager.Sweep(t.center[0]-origin,t.center[steps]-origin)<=t.distance[steps])){
                        int brake=horizon-stopTicks;
                        int arc=Mathf.CeilToInt(50*(float)(Math.PI*.5*profile.minRadius/astern+
                            astern/(2*profile.maxAcceleration)+profile.steeringSeconds));
                        if(arc<brake){
                            foreach(float sign in new[]{rules.preferStarboard?-1f:1f,rules.preferStarboard?1f:-1f}){
                                var pocket=Test(s,c,new Leg{name=sign<0?"YieldPocketRight":"YieldPocketLeft",
                                    turn=arc,release=horizon,brake=brake,holdAfterBraking=true,
                                    cmd=new AvoidanceCommand{enabled=true,steer=true,speedLimit=-astern,
                                        headingDeg=axis+sign*110,parallelDeg=axis}});
                                if(pocket.valid){best=pocket;break;}
                            }
                        }
                    }
                    foreach(int duration in new[]{200,350,horizon-stopTicks,horizon}){
                        if(best.valid)break;
                        if(duration<=0 || (duration<horizon && duration+stopTicks>horizon))continue;
                        foreach(float angle in new[]{0f,35f,-35f,65f,-65f}){
                            float target=(search?axis:bow)+angle;
                            float bias=.01f*Mathf.Abs(angle)+duration*.004f;
                            if(search){
                                // Prefer a starboard passing pocket when enabled and safe.
                                // Straight backing into the lane remains a fallback.
                                float side=rules.preferStarboard?1:-1;
                                bias+=Mathf.Abs(angle+side*65f)*.12f;
                            }
                            var back=new Leg{name=(duration==horizon?"Withdraw":"YieldBack")+angle+"_"+duration,
                                turn=Math.Min(duration,75),release=horizon,brake=duration,
                                bias=bias,
                                cmd=new AvoidanceCommand{enabled=true,steer=true,speedLimit=-astern,
                                    headingDeg=target,parallelDeg=target}};
                            var x=Test(s,c,back);
                            if(x.valid && (!best.valid || x.score<best.score))best=x;
                        }
                        // Prefer a verified stopping place to a rolling escape.
                        if(best.valid)break;
                    }
                }
                if(!best.valid){
                    best=Test(s,c,new Leg{name="EmergencyBrake",release=steps*5,
                        cmd=new AvoidanceCommand{enabled=true,speedLimit=0}});
                    // Braking in a traffic lane can bring impact forward. Keep this failure visible
                    // even when the least-risk command buys time to observe the other maneuver.
                    if(escape.chartFree && (!best.chartFree || escape.reserve>best.reserve+.4f))best=escape;
                }
            }
            if(search && best.valid && best.leg.Astern && interrupted==null){
                var error=c.Path.Measure(s);
                interrupted=c.Path;
                resumeStation=error.station;
                routeYaw=(float)(s.yaw+error.heading)*Mathf.Rad2Deg;
            }
            // Recheck each transit speed against the full horizon. No new goal is assigned.
            if(returningToLeg && !s.arrived && graph.passage?.one_way!=true &&
               !best.leg.At(best.offset).steer && s.surge>=-.03 &&
               c.Path.Length-c.Path.Measure(s).station>profile.minLookahead){
                var goal=MovingPose.Flat(c.Path.samples[c.Path.samples.Length-1].World);
                float cost=Vector2.Distance(goal,MovingPose.Flat(s.position));
                // Compare a direct return and short, offset approaches that merge
                // back into pure pursuit after passing the occupied part of the leg.
                foreach(float fraction in new[]{1f,.65f,.4f}){
                    float cap=searchTransit*fraction;
                    if(cap<=profile.commandSpeed)break;
                    foreach(int turn in new[]{0,150,300}){
                        foreach(int angle in (turn==0?new[]{0}:new[]{0,-20,20,-40,40})){
                            var leg=new Leg{name="Rejoin"+Mathf.RoundToInt(fraction*100)+"_"+turn+"_"+angle,
                                turn=turn,release=steps*5,cmd=new AvoidanceCommand{enabled=true,rejoin=true,
                                    speedLimit=cap,steer=turn>0,headingDeg=routeYaw+angle}};
                            var x=Test(s,c,leg);
                            if(!x.valid)continue;
                            float score=Vector2.Distance(goal,x.path[steps])+.12f*Vector2.Distance(goal,x.path[steps/2]);
                            if(score>=cost)continue;
                            best=x;cost=score;
                        }
                        if(cost<profile.waypointTolerance)break;
                    }
                    if(cost<profile.waypointTolerance)break;
                }
            }
            active=best.leg.cmd.steer && !best.leg.cmd.rejoin?best.leg:null;anchor=s.tick-best.offset;
            Publish(best,s.tick);
            var cmd=best.leg.At(best.offset);
            if(!best.valid && graph.passage?.one_way!=true && best.leg.name!="EmergencyBrake"){
                graph.selected="Escape";
            }
            bool wait=cmd.enabled && cmd.speedLimit==0;
            return new Decision{avoidance_action=graph.selected,command=cmd,most_dangerous=worst.obstacle_id,
                rule=worst.encounter,safe_candidate=best.valid,reason=!best.valid?
                    (graph.passage?.one_way==true?"NoFeasiblePassage":"NoSafeRollout"):
                    cmd.rejoin?"ResumeSearchLeg":wait?"Yield":cmd.speedLimit<0?"UnsafeHoldRetreat":cmd.enabled?"ConflictGraph":"ClearRollout",
                navigation_status=!best.valid && roleLeg?"NoSafeRollout":cmd.rejoin?"Rejoining":wait?"SafetyHold":cmd.speedLimit<0?"YieldingAstern":cmd.enabled?"Avoiding":s.arrived?"Completed":"Following"};
        }
    }
}
