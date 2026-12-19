using System;
using System.IO;
using System.Linq;
using UnityEngine;

namespace HmrUsv
{
    [Serializable] public class DynamicType
    {
        public string obstacle_type,visual_asset,collision_profile;
        public string appearance;
        public float height;
        [NonSerialized] internal Vector3 visualSize;
        public float length,width,maxSpeed,acceleration,maxTurnDeg;
        public float Radius=>.5f*Mathf.Sqrt(length*length+width*width);
    }
    [Serializable] public class TrafficSpec
    {
        public string type,mode;
        public float x,z,heading,speed,turnDeg,changeAt,newHeading,newSpeed;
        public int variantFrom;
        public bool repeatRoute;
        public float berthSeconds,roughness,routeTolerance;
        public string berthId;
        public float[] legSpeeds;
        public Vector2[] points;
    }
    [Serializable] public class TrafficScene
    {
        public string id,map;
        public TrafficSpec[] obstacles;
    }
    [Serializable] public class AvoidanceRules
    {
        public float buffer,range,positionSigma,velocitySigma,criticalSeconds,highSeconds,
            lookahead,cooldown,blockedSeconds,turnDeg,slowFraction,nearMargin;
        public int decisionHz;
        public bool preferStarboard;
        public float[] horizons;
    }
    [Serializable] public class DynamicConfig
    {
        public int version;
        public Vector2 current;
        public DynamicType[] types;
        public TrafficScene[] scenarios;
        public AvoidanceRules rules;
        public static DynamicConfig Parse(string json){
            var c=JsonUtility.FromJson<DynamicConfig>(json);
            var r=c?.rules;
            if(c==null || c.version!=1 || r==null || !(r.decisionHz>0 && 50%r.decisionHz==0 &&
                r.buffer>=1 && r.range>0 && r.turnDeg>0 && r.criticalSeconds>0 && r.highSeconds>r.criticalSeconds &&
                r.lookahead>=r.highSeconds && r.cooldown>0 && r.blockedSeconds>0 && r.slowFraction>0 &&
                r.slowFraction<1 && r.positionSigma>=0 && r.velocitySigma>=0 &&
                r.horizons?.Length>0 && r.horizons.All(v=>v>0 && v<=60)))
                throw new InvalidDataException("Invalid P2d observation / safety configuration");
            foreach(var t in c.types)if(!(t.length>0 && t.width>0 && t.maxSpeed>0 && t.maxTurnDeg>0 && t.acceleration>0 &&
                t.collision_profile=="circumscribed_disk"))throw new InvalidDataException("Invalid hull "+t.obstacle_type);
            return c;
        }
    }

    [Serializable] public struct MovingPose
    {
        public Vector2 position,velocity,acceleration;
        public float heading,angular_velocity;
        public int simulation_tick;
        public double simulation_timestamp;
        public static Vector2 Direction(float deg)=>new Vector2(Mathf.Sin(deg*Mathf.Deg2Rad),Mathf.Cos(deg*Mathf.Deg2Rad));
        public static Vector3 World(Vector2 a)=>new Vector3(a.x,0,a.y);
        public static Vector2 Flat(Vector3 a)=>new Vector2(a.x,a.z);
    }
    public sealed class DynamicObstacle
    {
        public readonly string object_id,physical_instance_id;
        public readonly DynamicType type;
        public readonly DynamicObstacleMotion motion;
        public MovingPose state;
        internal Transform body;
        public DynamicObstacle(string id,string instance,DynamicType type,DynamicObstacleMotion motion,MovingPose state){
            object_id=id;physical_instance_id=instance;this.type=type;this.motion=motion;this.state=state;
        }
        public void Commit(MovingPose next){
            state=next;
            if(body!=null)body.SetPositionAndRotation(MovingPose.World(state.position)+Vector3.up*
                (type.visual_asset=="wamv"?-.06f:.15f),Quaternion.Euler(0,state.heading,0));
        }
    }
}
