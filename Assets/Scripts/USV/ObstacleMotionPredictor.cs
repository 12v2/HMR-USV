using System;
using UnityEngine;
namespace HmrUsv
{
    [Serializable] public struct Forecast
    {
        public string obstacle_id,model;
        public float prediction_horizon,predicted_heading,predicted_covariance;
        public Vector2 predicted_position,predicted_velocity;
    }
    public static class ObstacleMotionPredictor
    {
        public static Forecast Predict(ObstacleTrack o,float horizon)
        {
            if(!(horizon>=0 && float.IsFinite(horizon)))throw new ArgumentOutOfRangeException(nameof(horizon));
            float t=horizon+(float)o.observation_age;
            var v=o.estimated_velocity;
            var d=v*t;
            float h=o.estimated_heading;
            if(o.model=="CTRV" && Mathf.Abs(o.turn_rate)>.001f){
                float w=o.turn_rate*Mathf.Deg2Rad,s=Mathf.Sin(w*t),c=Mathf.Cos(w*t);
                d=new Vector2(v.x*s+v.y*(1-c),v.y*s-v.x*(1-c))/w;
                v=new Vector2(v.x*c+v.y*s,v.y*c-v.x*s);
                h+=o.turn_rate*t;
            }else if(o.model=="CA"){
                d+=.5f*t*t*o.estimated_acceleration;
                v+=o.estimated_acceleration*t;
                if(v.sqrMagnitude>.001f)h=Mathf.Atan2(v.x,v.y)*Mathf.Rad2Deg;
            }
            // Isotropic heuristic variance per axis (m²), not a calibrated probability.
            float sigma=.05f+.08f*t+(o.maneuver?.12f:.012f)*t*t;
            return new Forecast{obstacle_id=o.obstacle_id,model=o.model,prediction_horizon=horizon,
                predicted_position=o.estimated_position+d,predicted_heading=Mathf.Repeat(h,360),
                predicted_velocity=v,predicted_covariance=sigma*sigma};
        }
    }
}
