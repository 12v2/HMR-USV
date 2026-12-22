using System;
using System.Linq;
using UnityEngine;

namespace HmrUsv
{
    public static class DynamicObstacleSpawner
    {
        public static DynamicObstacle[] Create(DynamicConfig c,TrafficScene scene,int seed,int variant)
        {
            var rand=new System.Random(seed);
            float Shake()=> (float)(2*rand.NextDouble()-1);
            return scene.obstacles.Where(t=>t.variantFrom<=variant).Select((s,i)=>{
                var t=c.types.Single(v=>v.obstacle_type==s.type);
                float heading=s.heading+Shake()*1.4f;
                float speed=s.mode=="Stationary"?0:Mathf.Clamp(s.speed*(1+.055f*Shake()),0,t.maxSpeed);
                var pose=new MovingPose{position=new Vector2(s.x+.55f*Shake(),s.z+.55f*Shake()),
                    heading=heading,velocity=MovingPose.Direction(heading)*speed};
                string id=$"DYN_{i+1:00}";
                var instance=$"{scene.id}-{seed}-{id}";
                if(t.visual_asset?.StartsWith("library/E1/",StringComparison.Ordinal)==true)instance+="-E1";
                if(t.visual_asset?.StartsWith("library/E2/",StringComparison.Ordinal)==true)instance+="-E2";
                return new DynamicObstacle(id,instance,t,
                    new DynamicObstacleMotion(s,t,c.current,seed+i,heading,speed),pose);
            }).ToArray();
        }

        internal static void Attach(DynamicObstacle o,MaritimeView view){
            var t=o.type;
            bool vessel=t.visual_asset=="wamv";
            var size=vessel?new Vector3(2.6f,1.5f,5.2f):new Vector3(t.width,t.height>0?t.height:1,t.length);
            var physical=size;
            if(t.visualSize.x>0)size=t.visualSize;
            o.body=view.Spawn(new MaritimeObject{object_id=o.object_id,kind="traffic",visual=t.visual_asset,local_size=size,
                color="#B36B33",collider="box",position=MovingPose.World(o.state.position)});
            if(t.visualSize.x>0)o.body.GetComponent<BoxCollider>().size=physical;
            if(vessel)o.body.localScale=Vector3.Scale(o.body.localScale,
                new Vector3(t.width/2.6f,Mathf.Sqrt(t.width/2.6f),t.length/5.2f));
            o.Commit(o.state);
        }
    }
}
