using System;
using System.Diagnostics;
using UnityEngine;

namespace HmrUsv
{
    // Chart data only. No identity, class, targets, camera frames or future state.
    public sealed class StaticChart
    {
        public readonly float half;
        public readonly Rect[] obstacles;
        public StaticChart(float half,Rect[] obstacles){this.half=half;this.obstacles=obstacles;}
        public bool Free(Vector3 a,Vector3 b,float r)
        {
            var size=Vector3.one*(2*r);
            if(!WaterwayMap.Inside(WaterwayMap.Box(a,size),half) ||
               !WaterwayMap.Inside(WaterwayMap.Box(b,size),half))return false;
            foreach(var box in obstacles)if(WaterwayMap.Swept(a,b,box,r))return false;
            return true;
        }
        // Conservative segment clearance: distance from the segment's bounding rectangle.
        public float Gap(Vector3 a,Vector3 b)
        {
            float d=float.PositiveInfinity;
            foreach(var r in obstacles){
                float dx=Mathf.Max(0,Mathf.Max(r.xMin-Mathf.Max(a.x,b.x),Mathf.Min(a.x,b.x)-r.xMax));
                float dz=Mathf.Max(0,Mathf.Max(r.yMin-Mathf.Max(a.z,b.z),Mathf.Min(a.z,b.z)-r.yMax));
                d=Mathf.Min(d,dx*dx+dz*dz);
            }
            return Mathf.Sqrt(d);
        }
    }

    public sealed class NavigationCostMap
    {
        public readonly StaticChart chart;
        public readonly float cell,radius,weight;
        public readonly int width;
        public readonly Stopwatch clock;
        readonly double deadline;
        readonly float[] cost;
        public NavigationCostMap(StaticChart chart,float cell,float radius,float weight,Stopwatch clock,double ms)
        {
            this.chart=chart;this.cell=cell;this.radius=radius;this.weight=weight;
            this.clock=clock;deadline=ms;
            width=Mathf.FloorToInt(2*chart.half/cell)+1;
            if(width>2500)throw new ArgumentException("Planner grid too large");
            cost=new float[width*width];
        }
        public void Budget(){
            if(clock.Elapsed.TotalMilliseconds>=deadline)throw new TimeoutException("PlanningTimeout");
        }
        public Vector3 Point(int index)=>new Vector3((index%width)*cell-chart.half,0,(index/width)*cell-chart.half);
        // 0 = unevaluated, -1 = blocked, >=1 = metric cost multiplier.
        public float Cost(int index)
        {
            if(cost[index]!=0)return cost[index];
            var a=Point(index);
            if(!chart.Free(a,a,radius))return cost[index]=-1;
            float extra=Mathf.Max(0,chart.Gap(a,a)-radius);
            return cost[index]=1+weight*Mathf.Exp(-extra/4);
        }
        public int Anchor(Vector3 p)
        {
            int x=Mathf.RoundToInt((p.x+chart.half)/cell),z=Mathf.RoundToInt((p.z+chart.half)/cell);
            int best=-1;float distance=float.PositiveInfinity;
            for(int i=Math.Max(0,x-2);i<=Math.Min(width-1,x+2);i++)
                for(int j=Math.Max(0,z-2);j<=Math.Min(width-1,z+2);j++){
                    int index=j*width+i;
                    float d=(Point(index)-p).sqrMagnitude;
                    if(d<distance && Cost(index)>0 && chart.Free(p,Point(index),radius)){
                        distance=d;best=index;
                    }
                }
            return best;
        }
    }
}
