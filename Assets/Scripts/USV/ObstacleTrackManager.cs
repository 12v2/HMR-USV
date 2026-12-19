using System;
using System.IO;
using System.Collections.Generic;
using UnityEngine;

namespace HmrUsv
{
    [Serializable] public struct RadarFix
    {
        public string obstacle_id;
        public int observation_tick,arrival_tick;
        public double observation_timestamp;
        public Vector2 position,velocity;
        public float heading,length,width;
        public bool peer;
    }
    [Serializable] public struct ObstacleTrack
    {
        public string obstacle_id;
        public bool peer,maneuver;
        public int observation_tick;
        public double observation_timestamp,observation_age;
        public Vector2 estimated_position,estimated_velocity,estimated_acceleration;
        public float estimated_heading,turn_rate,radius,length,width;
        public string model;
    }

    // Synthetic cooperative range/Doppler sensor with reported dimensions and persistent contact ID.
    public sealed class ContactSensor
    {
        readonly System.Random rng;
        readonly AvoidanceRules p;
        public ContactSensor(int seed,AvoidanceRules rules){rng=new System.Random(seed);p=rules;}
        float Noise(float sigma)=>sigma*(float)(Math.Sqrt(-2*Math.Log(1-rng.NextDouble()))*Math.Cos(2*Math.PI*rng.NextDouble()));
        public void Measure(List<RadarFix> output,MotionState self,string id,Vector2 position,Vector2 velocity,
            float heading,float length,float width,bool peer){
            if(Vector2.Distance(MovingPose.Flat(self.position),position)>p.range)return;
            output.Add(new RadarFix{obstacle_id=id,observation_tick=self.tick,arrival_tick=self.tick,
                observation_timestamp=self.tick/50.0,position=position+new Vector2(Noise(p.positionSigma),Noise(p.positionSigma)),
                velocity=velocity+new Vector2(Noise(p.velocitySigma),Noise(p.velocitySigma)),
                heading=heading+Noise(.1f),length=length,width=width,peer=peer});
        }
    }
    public sealed class ObstacleTrackManager
    {
        readonly Dictionary<string,ObstacleTrack> tracks=new Dictionary<string,ObstacleTrack>();
        public ObstacleTrack Update(RadarFix fix,int now){
            if(fix.observation_tick<0 || fix.observation_tick>fix.arrival_tick || fix.arrival_tick>now ||
                Math.Abs(fix.observation_timestamp-fix.observation_tick/50.0)>1e-8)
                throw new InvalidDataException("Noncausal contact");
            var t=new ObstacleTrack{obstacle_id=fix.obstacle_id,peer=fix.peer,observation_tick=fix.observation_tick,
                observation_timestamp=fix.observation_timestamp,observation_age=(now-fix.observation_tick)/50.0,
                length=fix.length,width=fix.width,radius=.5f*Mathf.Sqrt(fix.length*fix.length+fix.width*fix.width),
                estimated_position=fix.position,estimated_heading=fix.heading,estimated_velocity=fix.velocity,model="CV"};
            if(tracks.TryGetValue(fix.obstacle_id,out var old)){
                float dt=(fix.observation_tick-old.observation_tick)*.02f;
                if(dt<=0)throw new InvalidDataException("Contact timestamp regression");
                if(dt<1){
                    t.estimated_velocity=Vector2.Lerp(old.estimated_velocity,fix.velocity,.8f);
                    t.estimated_acceleration=Vector2.Lerp(old.estimated_acceleration,
                        Vector2.ClampMagnitude((t.estimated_velocity-old.estimated_velocity)/dt,4),.45f);
                    float rate=Mathf.DeltaAngle(old.estimated_heading,fix.heading)/dt;
                    t.turn_rate=Mathf.Lerp(old.turn_rate,rate,.55f);
                    t.maneuver=Mathf.Abs(rate)>12 || (fix.velocity-old.estimated_velocity).magnitude>1;
                    if(Mathf.Abs(t.turn_rate)>2 && t.estimated_velocity.magnitude>.3f)t.model="CTRV";
                    else if(t.estimated_acceleration.magnitude>.38f)t.model="CA";
                }
            }
            tracks[t.obstacle_id]=t;
            return t;
        }
    }
}
