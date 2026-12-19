using System;
using UnityEngine;

namespace HmrUsv
{
    [Serializable] public class MotionSpec
    {
        public string instanceId,mode;
        public Vector3 start;
        public float speed, heading, acceleration, turnRate;
    }
    [Serializable] public class TrialSpec
    {
        public string condition, roleGroup;
        public MotionSpec[] targets, obstacles;
        public float requestedOcclusionRatio;
    }
    public class SceneMotion : MonoBehaviour
    {
        public MotionSpec Spec {get; private set;}
        public Vector3 Velocity {get; private set;}
        public Vector3 Acceleration {get; private set;}
        public void Setup(MotionSpec spec){Spec=spec;Step(0);}
        public void Step(float t)
        {
            float yaw=Spec.heading*Mathf.Deg2Rad;
            var forward=new Vector3(Mathf.Sin(yaw),0,Mathf.Cos(yaw));
            float a=0,elapsed=t;
            switch(Spec.mode)
            {
                case "acceleration": a=Mathf.Abs(Spec.acceleration);break;
                case "deceleration": a=-Mathf.Abs(Spec.acceleration); if(a<0)elapsed=Mathf.Min(t,-Spec.speed/a);break;
                case "turning_motion":break;
                case "straight_motion":case "constant_velocity":case "crossing_motion":
                case "temporary_occlusion":case "reappearance":case "stationary":break;
                default:throw new ArgumentException("Unknown movement: "+Spec.mode);
            }
            float speed=Spec.mode=="stationary"?0:Spec.speed;
            Vector3 offset=forward*(speed*elapsed+0.5f*a*elapsed*elapsed);
            Velocity=forward*(speed+a*elapsed);
            Acceleration=t>elapsed?Vector3.zero:forward*a;
            float rate=Spec.mode=="turning_motion"?Spec.turnRate*Mathf.Deg2Rad:0;
            if(Mathf.Abs(rate)>1e-6f){
                float angle=yaw+rate*t;
                offset=new Vector3(Mathf.Cos(yaw)-Mathf.Cos(angle),0,Mathf.Sin(angle)-Mathf.Sin(yaw))*(speed/rate);
                Velocity=new Vector3(Mathf.Sin(angle),0,Mathf.Cos(angle))*speed;
                Acceleration=new Vector3(Mathf.Cos(angle),0,-Mathf.Sin(angle))*(speed*rate);
                yaw=angle;
            }
            transform.SetPositionAndRotation(Spec.start+offset,Quaternion.Euler(0,yaw*Mathf.Rad2Deg,0));
        }
    }
}
