using System;
using System.Collections.Generic;
using System.IO;
using UnityEngine;

namespace HmrUsv
{
    [Serializable] public struct AvoidanceCommand
    {
        public bool enabled,steer;
        public float speedLimit,headingDeg;
        public float parallelDeg,shiftSeconds;
        // Transient control state only. No changes to the archived command schema.
        [NonSerialized] internal bool rejoin;
    }
    [Serializable] public struct Decision
    {
        public string avoidance_action,reason,navigation_status,most_dangerous,rule;
        public AvoidanceCommand command;
        public bool safe_candidate;
        public int path_version;
    }
    // Simplified encounter preferences only. These are not statutory COLREG determinations.
    public interface IEncounterPolicy
    {
        int PreferredSide(MotionState self,ObstacleTrack other,Risk risk,AvoidanceRules cfg);
    }
    public sealed class EncounterPolicy:IEncounterPolicy
    {
        public int PreferredSide(MotionState self,ObstacleTrack other,Risk risk,AvoidanceRules cfg){
            if(risk.encounter=="Uncertain")return 0;
            int side=cfg.preferStarboard?1:-1;
            if(risk.encounter=="Overtaking" && self.ground_speed>other.estimated_velocity.magnitude)return -side;
            if(risk.encounter=="Crossing"){
                float crossing=Mathf.DeltaAngle((float)self.yaw*Mathf.Rad2Deg,other.estimated_heading);
                return crossing>0?-1:1;
            }
            return side;
        }
    }

    public sealed class LocalCollisionAvoidance
    {
        readonly StaticChart chart;
        readonly float radius,staticMargin;
        readonly AvoidanceRules p;
        readonly IEncounterPolicy policy;
        float parallel;
        bool shifting;
        public LocalCollisionAvoidance(StaticChart chart,ObstacleInflation hull,AvoidanceRules cfg,IEncounterPolicy policy=null){
            this.chart=chart;radius=hull.radius;staticMargin=hull.sweptRadius;p=cfg;
            this.policy=policy??new EncounterPolicy();
        }

        // Rehearse each held command for three seconds, then converge back to pursuit.
        // All 50 Hz substeps are integrated. Check relative swept displacement every 100 ms.
        public bool Safe(MotionState s,UsvMotionController c,AvoidanceCommand cmd,List<ObstacleTrack> tracks){
            Vector2 a=MovingPose.Flat(s.position);
            try{
                for(int k=1;k<=Mathf.CeilToInt(p.lookahead*50);k++){
                    var active=cmd;
                    if(cmd.shiftSeconds>0 && k>cmd.shiftSeconds*50)active.headingDeg=cmd.parallelDeg;
                    if(k>(cmd.shiftSeconds>0?490:150))active.steer=false;
                    s=c.Predict(s,active,true);
                    if(k%5!=0 && k!=Mathf.CeilToInt(p.lookahead*50))continue;
                    var b=MovingPose.Flat(s.position);
                    if(!chart.Free(MovingPose.World(a),MovingPose.World(b),staticMargin+.02f))return false;
                    float t=k*.02f;
                    foreach(var o in tracks){
                        var f=ObstacleMotionPredictor.Predict(o,t);
                        var old=ObstacleMotionPredictor.Predict(o,Mathf.Max(0,t-.1f));
                        float reserve=p.buffer+Mathf.Min(1.4f,.25f*Mathf.Sqrt(f.predicted_covariance))+.12f;
                        if(DynamicObstacleManager.Sweep(a-old.predicted_position,b-f.predicted_position)
                            <=radius+o.radius+reserve)return false;
                    }
                    a=b;
                }
            }catch(InvalidDataException){return false;}
            return true;
        }

        public Decision Choose(MotionState self,UsvMotionController c,MotionProfile profile,List<ObstacleTrack> tracks,
            List<Risk> risks,int worst,bool returning){
            var threat=worst<0?default:risks[worst];
            var result=new Decision{most_dangerous=threat.obstacle_id,rule=threat.encounter,
                navigation_status="Following",safe_candidate=true,reason="ClearRollout"};
            if(Safe(self,c,default,tracks)){
                shifting=false;
                result.avoidance_action=returning?"Resume":"Follow";
                return result;
            }
            result.navigation_status="Avoiding";
            result.reason="PredictedConflict";
            int side=worst<0?0:policy.PreferredSide(self,tracks[worst],threat,p);
            float speed=(float)profile.commandSpeed;
            float yaw=(float)self.yaw*Mathf.Rad2Deg;
            if(side!=0){
                if(!shifting)parallel=yaw;
                // Escape leg followed by a parallel leg. Returning immediately can turn
                // back into a reciprocal course while the other vessel is still ahead.
                if(threat.encounter=="Head-on" || threat.encounter=="RestrictedChannel" ||
                    Mathf.Abs(threat.relative_heading)>140){
                    foreach(float factor in new[]{0f,1f,-1f,1.55f,-1.55f}){
                        if(factor==0 && !shifting)continue;
                        var pass=new AvoidanceCommand{enabled=true,steer=true,speedLimit=speed,
                            headingDeg=parallel+factor*side*p.turnDeg,parallelDeg=parallel,shiftSeconds=3.5f};
                        if(!Safe(self,c,pass,tracks))continue;
                        shifting=true;result.command=pass;result.reason="ParallelPass";
                        result.avoidance_action=factor==0?"Parallel":side*factor>0?"Starboard":"Port";
                        return result;
                    }
                }
                var slow=new AvoidanceCommand{enabled=true,speedLimit=p.slowFraction*speed};
                if(Safe(self,c,slow,tracks)){
                    result.command=slow;result.avoidance_action="Slow";return result;
                }
                foreach(float gain in new[]{1f,1.65f,-1f,-1.65f}){
                    var turn=new AvoidanceCommand{enabled=true,steer=true,headingDeg=yaw+side*p.turnDeg*gain,
                        speedLimit=speed*.86f};
                    if(Safe(self,c,turn,tracks)){
                        result.command=turn;result.avoidance_action=side*gain>0?"Starboard":"Port";
                        return result;
                    }
                }
            }
            result.command=new AvoidanceCommand{enabled=true,speedLimit=0};
            result.safe_candidate=Safe(self,c,result.command,tracks);
            result.reason=!result.safe_candidate?"NoSafeRollout":side==0?"UncertainEncounter":"Yield";
            result.avoidance_action=result.safe_candidate?"Wait":"EmergencyBrake";
            result.navigation_status="SafetyHold";
            return result;
        }
    }
}
