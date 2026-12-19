using System;
using System.IO;
using System.Linq;
using UnityEngine;

namespace HmrUsv
{
    public sealed class DynamicObstacleManager:IDisposable
    {
        public readonly DynamicObstacle[] items;
        public readonly MovingPose[] next;
        public readonly bool[] halted;
        readonly StaticChart physical;
        readonly MaritimeView view;
        public DynamicObstacleManager(DynamicObstacle[] obstacles,ObjectRegistry map,Transform parent=null,Transform model=null){
            items=obstacles;next=new MovingPose[items.Length];halted=new bool[items.Length];
            physical=new StaticChart(map.area_m/2,map.objects.Where(o=>o.Blocks).Select(o=>o.Footprint).ToArray());
            if(parent!=null)view=new MaritimeView(parent,model,map.scenario_id);
            for(int i=0;i<items.Length;i++){
                var o=items[i];next[i]=o.state;
                var a=MovingPose.World(o.state.position);
                if(!physical.Free(a,a,o.type.Radius))throw new InvalidDataException("Traffic spawn blocked "+o.object_id);
                for(int j=0;j<i;j++)if(Vector2.Distance(o.state.position,items[j].state.position)<=o.type.Radius+items[j].type.Radius)
                    throw new InvalidDataException("Traffic spawn overlap "+o.object_id);
                if(view!=null)DynamicObstacleSpawner.Attach(o,view);
            }
        }
        public static float Sweep(Vector2 start,Vector2 end){
            var d=end-start;
            return (start+d*(d.sqrMagnitude>0?Mathf.Clamp01(-Vector2.Dot(start,d)/d.sqrMagnitude):0)).magnitude;
        }
        // Simulator-only boundary interlock. A traffic actor that hits its limit is logged as halted.
        void Halt(int i){
            halted[i]=true;var v=items[i].state;
            v.acceleration=-50*v.velocity;v.velocity=Vector2.zero;v.angular_velocity=0;
            v.simulation_tick++;v.simulation_timestamp=v.simulation_tick/50.0;next[i]=v;
        }
        public void Prepare(){
            for(int i=0;i<items.Length;i++){
                var o=items[i];if(halted[i]){Halt(i);continue;}
                if(o.motion.Mode=="HarborRoute" || o.motion.Mode=="Voyage")o.motion.SetTrafficPriority(items,i);
                next[i]=o.motion.Step(o.state);
                if(!physical.Free(MovingPose.World(o.state.position),MovingPose.World(next[i].position),o.type.Radius+.25f))
                    Halt(i);
            }
            // Iterate to a fixed point when stopping one actor would affect another.
            for(int pass=0;pass<items.Length;pass++){
                bool changed=false;
                for(int i=0;i<items.Length;i++)for(int j=0;j<i;j++){
                    if(halted[i] && halted[j])continue;
                    if(Sweep(items[i].state.position-items[j].state.position,next[i].position-next[j].position)
                        <=items[i].type.Radius+items[j].type.Radius+.25f){
                        Halt(i);Halt(j);changed=true;
                    }
                }
                if(!changed)break;
            }
        }
        public void Check(MotionState[] before,MotionState[] after,float[] radii,float buffer){
            for(int i=0;i<before.Length;i++)for(int j=0;j<items.Length;j++){
                float gap=Sweep(new Vector2((float)before[i].x,(float)before[i].z)-items[j].state.position,
                    new Vector2((float)after[i].x,(float)after[i].z)-next[j].position)-radii[i]-items[j].type.Radius;
                if(gap<=buffer)throw new InvalidDataException($"SafetyAbort before commit tick {after[i].tick} USV_{i+1:00} {items[j].object_id} candidate gap {gap:F3}");
            }
        }
        public void Commit(){for(int i=0;i<items.Length;i++)items[i].Commit(next[i]);}
        public void Dispose()=>view?.Dispose();
    }
}
