using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using UnityEngine;

namespace HmrUsv
{
    [Serializable] public class ReplanEvent
    {
        public string replanning_reason,status,detail;
        public int previous_version,new_version;
        public double latency_ms;
        public NavigationPath.Node[] proposed_path;
        public GlobalRoute route;
    }

    // P2e can consume these immutable-at-publication notices. No command authority or networking.
    public interface IPeerEncounterSink {void Notify(string observer,int tick,Risk risk,Decision decision);}

    public sealed class CollisionAvoidanceController
    {
        public readonly List<ObstacleTrack> tracks=new List<ObstacleTrack>();
        public readonly List<Risk> risks=new List<Risk>();
        public readonly ContactSensor sensor;
        readonly ObstacleTrackManager tracker=new ObstacleTrackManager();
        readonly Dictionary<string,string> previous=new Dictionary<string,string>();
        readonly BoatConfig boat;
        readonly PlannerSettings planning;
        PlannerBoat request;
        readonly ObstacleInflation hull;
        readonly AvoidanceRules rules;
        readonly LocalCollisionAvoidance local;
        readonly StaticChart chart;
        readonly IWaterCurrent current;
        readonly int seed;
        readonly bool restricted;
        readonly MotionProfile baseline;
        readonly UsvMotionController original;
        int version,nextReplan,blockedSince=-1,clearSince=-1;
        bool avoiding;
        public Decision Last {get;private set;}
        public ReplanEvent Event {get;private set;}
        public UsvMotionController Controller {get;private set;}
        public MotionProfile Profile {get;private set;}
        public IPeerEncounterSink PeerSink {get;set;}
        public CollisionAvoidanceController(BoatConfig boat,MotionProfile profile,UsvMotionController controller,
            PlannerSettings planning,int index,ObstacleInflation hull,StaticChart chart,AvoidanceRules rules,
            IWaterCurrent flow,int seed,int sensorSeed){
            this.boat=boat;this.planning=planning;this.hull=hull;this.rules=rules;this.chart=chart;
            this.seed=seed;current=flow;restricted=planning.scenario=="S04";
            request=planning.boats[index];sensor=new ContactSensor(sensorSeed,rules);
            original=Controller=controller;baseline=Profile=profile;
            local=new LocalCollisionAvoidance(chart,hull,rules);
        }

        public CooperativeRollout rollout {get;private set;}
        public RevisionTracker filter {get;private set;}
        RevisionSettings revision;
        public void EnableRevision(RevisionSettings p){
            revision=p;Controller.Path.TerminalOnly=true;
            filter=new RevisionTracker();
            rollout=new CooperativeRollout(chart,hull,rules,p,boat.id,restricted,filter);
        }
        public void Resolve(ref MotionState state,List<RadarFix> fixes,List<Intent> received){
            Event=null;tracks.Clear();risks.Clear();
            filter.Update(state.tick,fixes,tracks,revision.Degraded?revision.coastTicks:0);
            filter.Calibrate(state.tick,fixes,tracks,rules.horizons);
            Risk worst=default;
            foreach(var o in tracks){
                previous.TryGetValue(o.obstacle_id,out var old);
                var r=CollisionRiskAssessment.Evaluate(state,hull.radius,o,rules,restricted,old,true);
                previous[o.obstacle_id]=r.risk_level;
                if(worst.obstacle_id==null || r.rank>worst.rank ||
                    (r.rank==worst.rank && r.predicted_margin<worst.predicted_margin))worst=r;
                risks.Add(r);
            }
            var action=rollout.Choose(state,Controller,Profile,tracks,worst,received,avoiding,OnRoleLeg,
                OnRoleLeg && boat.role=="environment_search" ? (float)baseline.commandSpeed : 0);
            if(!action.command.enabled || action.command.speedLimit!=0)blockedSince=-1;
            else if(blockedSince<0)blockedSince=state.tick;
            bool stuck=blockedSince>=0 && state.tick-blockedSince>=rules.blockedSeconds*50;
            if(!state.arrived && state.tick>=nextReplan && (!action.safe_candidate || stuck) &&
                rollout.graph.passage?.one_way!=true && Replace(ref state,stuck?"PersistentBlock":"NoSafeRollout",false)){
                action.command=default;action.avoidance_action="Replan";action.navigation_status="Rerouted";
                action.reason=Event.replanning_reason;action.safe_candidate=true;blockedSince=-1;
            }
            avoiding=action.command.enabled;action.path_version=version;Last=action;
            foreach(var risk in risks)if(risk.obstacle_id.StartsWith("USV_",StringComparison.Ordinal))
                PeerSink?.Notify(boat.id,state.tick,risk,Last);
        }

        public void Decide(ref MotionState state,List<RadarFix> fixes){
            Event=null;tracks.Clear();risks.Clear();int worst=-1;bool maneuver=false;
            foreach(var f in fixes){
                var o=tracker.Update(f,state.tick);
                previous.TryGetValue(o.obstacle_id,out var old);
                var r=CollisionRiskAssessment.Evaluate(state,hull.radius,o,rules,restricted,old);
                previous[o.obstacle_id]=r.risk_level;
                if(worst<0 || r.rank>risks[worst].rank ||
                    (r.rank==risks[worst].rank && r.predicted_margin<risks[worst].predicted_margin))worst=tracks.Count;
                maneuver|=o.maneuver && r.rank>=2;
                tracks.Add(o);risks.Add(r);
            }
            var action=local.Choose(state,Controller,Profile,tracks,risks,worst,avoiding);
            bool conflict=action.command.enabled;
            if(!conflict)blockedSince=-1;else if(blockedSince<0)blockedSince=state.tick;
            bool high=worst>=0 && risks[worst].rank>=3;
            bool blocked=blockedSince>=0 && state.tick-blockedSince>=rules.blockedSeconds*50;
            string cause=!action.safe_candidate?"NoSafeRollout":maneuver?"Maneuver":blocked?
                (restricted?"ChannelBlocked":"PersistentBlock"):high?"HighRisk":null;
            if(conflict || high)clearSince=-1;else if(clearSince<0)clearSince=state.tick;
            if(!state.arrived && state.tick>=nextReplan){
                if(cause!=null && worst>=0){
                    if(Replace(ref state,cause,false)){
                        action.command=default;action.avoidance_action="Replan";action.navigation_status="Rerouted";
                        action.reason=cause;action.safe_candidate=true;blockedSince=-1;
                    }
                }else if(Controller!=original && clearSince>=0 && state.tick-clearSince>=rules.cooldown*50){
                    if(Replace(ref state,"RestoreOriginal",true)){
                        action.command=default;action.avoidance_action="Resume";action.reason="OriginalRouteClear";
                        action.navigation_status="Following";action.safe_candidate=true;
                    }
                }
            }
            if(state.arrived && action.safe_candidate)action.navigation_status="Completed";
            avoiding=action.command.enabled;
            action.path_version=version;Last=action;
            foreach(var risk in risks)if(risk.obstacle_id.StartsWith("USV_",StringComparison.Ordinal))
                PeerSink?.Notify(boat.id,state.tick,risk,Last);
        }

        int nextLegTick,legIndex,lastLegTick;
        public bool OnRoleLeg=>legIndex>0;
        internal void ContinueMission(ref MotionState s,RoleChannel channel,int index,BoatLog measurements){
            if(!channel.Continuing || s.tick<nextLegTick || Event!=null || !Last.safe_candidate ||
                Last.command.enabled || rollout.graph.passage?.one_way==true)return;
            // Hand over before the braking envelope reaches zero. Keep the accepted route on any rejection.
            bool refresh=OnRoleLeg && channel.RefreshLeg(index,s.tick,s.tick-lastLegTick);
            if(!refresh && !s.arrived && Controller.Path.Length-Controller.Path.Measure(s).station>3)return;
            nextLegTick=s.tick+50;
            var action=Last;
            for(int attempt=0;attempt<4;attempt++){
                if(!channel.NextLeg(index,s.tick,measurements,legIndex,attempt,out var leg))continue;
                var candidate=JsonUtility.FromJson<PlannerBoat>(JsonUtility.ToJson(request));
                candidate.goal=leg.goal;
                if(!Replace(ref s,leg.reason,false,candidate,leg.speed))continue;
                request=candidate;lastLegTick=s.tick;
                legIndex++;blockedSince=-1;avoiding=false;
                action.command=default;action.avoidance_action="Replan";action.navigation_status="Following";
                action.reason=leg.reason;action.path_version=version;Last=action;
                return;
            }
            if(s.arrived){
                action.navigation_status="RouteHold";action.reason=Event?.status??"NoFeasibleLeg";
                Last=action;
            }
        }

        // Called only at a decision boundary. No transform writes and no access to actor programs.
        bool Replace(ref MotionState s,string reason,bool restore,PlannerBoat leg=null,float cruise=0){
            if(leg==null)nextReplan=s.tick+Mathf.CeilToInt(rules.cooldown*50);
            Event=new ReplanEvent{replanning_reason=reason,previous_version=version,new_version=version};
            var sw=Stopwatch.StartNew();
            try{
                var test=s;test.pathSegment=0;test.waypoint=0;test.arrived=false;
                var proposed=original;var profile=baseline;
                if(restore){
                    var path=original.Path;
                    float best=float.PositiveInfinity;
                    for(int i=0;i<path.samples.Length-1;i++){
                        float d=Vector2.Distance(MovingPose.Flat(s.position),MovingPose.Flat(path.samples[i].World));
                        if(d<best){best=d;test.pathSegment=i;}
                    }
                    if(best>1.5f){Event.status="NotOnOriginal";return false;}
                    for(int i=0;i<=test.pathSegment;i++)if(path.samples[i].waypoint>0)test.waypoint=path.samples[i].waypoint;
                }else{
                    var rectangles=new List<Rect>(chart.obstacles);
                    for(int i=0;i<tracks.Count;i++){
                        var o=tracks[i];var risk=risks[i];
                        if(risk.rank<2 && o.estimated_velocity.magnitude>.3f)continue;
                        float t=Mathf.Clamp(risk.tcpa,0,rules.lookahead);
                        var q=revision==null?ObstacleMotionPredictor.Predict(o,t):RevisionForecast.At(o,t,filter.Innovation(o.obstacle_id));
                        float size=2*(o.radius+Mathf.Min(1,Mathf.Sqrt(q.predicted_covariance)*.3f));
                        rectangles.Add(WaterwayMap.Box(MovingPose.World(q.predicted_position),Vector3.one*size));
                    }
                    var dynamicChart=new StaticChart(chart.half,rectangles.ToArray());
                    var start=JsonUtility.FromJson<BoatConfig>(JsonUtility.ToJson(boat));
                    start.start=s.position;start.start.y=boat.start.y;start.headingDeg=(float)(s.yaw*Mathf.Rad2Deg);
                    profile=JsonUtility.FromJson<MotionProfile>(JsonUtility.ToJson(baseline));
                    if(leg!=null)profile.commandSpeed=Math.Min(profile.maxSpeed,cruise);
                    else if(OnRoleLeg)profile.commandSpeed=Profile.commandSpeed;
                    var route=GlobalPathPlanner.Plan(dynamicChart,start,profile,leg??request,planning,hull.radius,hull.effectiveSafety);
                    Event.route=route;Event.status=route.stats.status;Event.detail=route.stats.reason;
                    if(route.stats.status=="StartBlocked"){
                        // Same inflation as Plan. A future CPA box is not a static land obstruction.
                        Event.detail=chart.Free(start.start,start.start,route.stats.hull.sweptRadius)
                            ?"PredictedTrafficAtStart":"StaticChartAtStart";
                    }
                    if(route.stats.status!="Feasible")return false;
                    proposed=new UsvMotionController(start,profile,current,seed,50);
                }
                if(revision!=null)proposed.Path.TerminalOnly=true;
                proposed.Path.UpdateProgress(ref test);
                Event.proposed_path=proposed.Path.samples;
                if(!PathSmoother.Clear(proposed.Path,chart,hull.sweptRadius) || (revision==null && !local.Safe(test,proposed,default,tracks))){
                    Event.status="CollisionPrecheckFailed";Event.detail="Reference or forward rollout invalid";return false;
                }
                // Validate the full remaining static trajectory from the actual dynamic state.
                var future=test;
                for(int k=0;k<5000 && !future.arrived;k++){
                    var v=proposed.Predict(future,default,true);
                    if(!chart.Free(future.position,v.position,hull.sweptRadius)){
                        Event.status="CollisionPrecheckFailed";Event.detail="Static execution envelope";return false;
                    }
                    future=v;
                }
                if(!future.arrived){Event.status="NoFeasiblePath";Event.detail="Rollout did not converge";return false;}
                if(rollout!=null && !rollout.CheckNew(test,proposed)){
                    Event.status="CollisionPrecheckFailed";Event.detail="Conflicting intention or observed traffic";return false;
                }
                s=test;Controller=proposed;Profile=profile;Event.new_version=++version;
                Event.status="Accepted";return true;
            }catch(InvalidDataException e){Event.status="CollisionPrecheckFailed";Event.detail=e.Message;return false;}
            finally{Event.latency_ms=sw.Elapsed.TotalMilliseconds;}
        }
    }
}
