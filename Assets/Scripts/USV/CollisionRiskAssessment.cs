using UnityEngine;
using System;
namespace HmrUsv
{
    [Serializable] public struct Risk
    {
        public string obstacle_id,risk_level,previous_level,encounter;
        public Vector2 relative_position,relative_velocity;
        public float relative_heading,cpa_distance,tcpa,ttc,safe_distance,physical_length,physical_width,hull_gap,predicted_margin;
        public int rank;
        public bool changed;
    }

    public static class CollisionRiskAssessment
    {
        static readonly string[] Names={"SAFE","LOW","MEDIUM","HIGH","CRITICAL"};
        public static Risk Evaluate(MotionState self,float radius,ObstacleTrack o,AvoidanceRules rules,bool channel,string old,bool revised=false){
            var p=ObstacleMotionPredictor.Predict(o,0).predicted_position-MovingPose.Flat(self.position);
            var v=o.estimated_velocity-MovingPose.Flat(self.velocity);
            float yaw=(float)(self.yaw*Mathf.Rad2Deg);
            float rel=Mathf.DeltaAngle(yaw,o.estimated_heading);
            float bearing=Mathf.DeltaAngle(yaw,Mathf.Atan2(p.x,p.y)*Mathf.Rad2Deg);
            float r=radius+o.radius;
            float safe=r+rules.buffer;
            CPATCPAAnalyzer.Compute(p,v,r,out float cpa,out float tcpa,out float ttc);
            string encounter=channel?"RestrictedChannel":
                o.estimated_velocity.magnitude<.15f?"Uncertain":
                Mathf.Abs(rel)>150 && Mathf.Abs(bearing)<40?"Head-on":
                Mathf.Abs(rel)<30 && (Mathf.Abs(bearing)<45 || Mathf.Abs(bearing)>135)?"Overtaking":"Crossing";
            float margin=p.magnitude-safe,when=0;
            for(float t=.5f;t<=rules.lookahead;t+=.5f){
                var q=revised?RevisionForecast.At(o,t):ObstacleMotionPredictor.Predict(o,t);
                float gap=(q.predicted_position-MovingPose.Flat(self.position)-t*MovingPose.Flat(self.velocity)).magnitude-safe;
                if(gap<margin){margin=gap;when=t;}
            }
            if(tcpa<=rules.lookahead && cpa-safe<margin){margin=cpa-safe;when=tcpa;}
            int rank=margin<=0 && when<=rules.criticalSeconds?4:margin<1 && when<=rules.highSeconds?3:
                margin<2?2:margin<6?1:0;
            return new Risk{obstacle_id=o.obstacle_id,rank=rank,risk_level=Names[rank],previous_level=old,
                changed=old!=Names[rank],relative_position=p,relative_velocity=v,relative_heading=rel,
                safe_distance=safe,physical_length=o.length,physical_width=o.width,cpa_distance=cpa,tcpa=tcpa,ttc=ttc,
                encounter=encounter,hull_gap=p.magnitude-r,predicted_margin=margin};
        }
    }
}
