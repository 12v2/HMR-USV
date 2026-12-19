using System;
using System.IO;
using System.Linq;
using System.Collections.Generic;
using UnityEngine;

namespace HmrUsv
{
    public static class PathSmoother
    {
        // Ordered line-of-sight pruning, or evenly spaced control points for tight turns.
        // The final path is always P2b's tangent-continuous Hermite representation.
        static Waypoint[] Controls(Vector3[] raw,NavigationCostMap map,float reserve,float span)
        {
            var points=new List<Vector3>();
            int from=0;
            while(from<raw.Length-1){
                map.Budget();
                int i=raw.Length-1;
                while(i>from+1 && !map.chart.Free(raw[from],raw[i],map.radius+reserve))i--;
                points.Add(raw[i]);from=i;
            }
            // At long, narrow gates, avoid rounding across the inside corners. Lead in
            // before the first limiting corner and constrain tangents along the passage.
            if(span<0 && points.Count>=3){
                var initial=points.ToArray();
                points.Clear();
                for(int i=0;i<initial.Length-2;i++){
                    var a=initial[i];var b=initial[i+1];
                    float length=Vector3.Distance(a,b);
                    if(i==0 && length>30)a-=(b-a).normalized*Mathf.Min(-span,.25f*Vector3.Distance(a,raw[0]));
                    points.Add(a);
                    int splits=Math.Max(1,Mathf.RoundToInt(length/15));
                    for(int k=1;k<splits;k++)points.Add(Vector3.Lerp(a,b,(float)k/splits));
                }
                points.Add(initial[initial.Length-2]);points.Add(initial[initial.Length-1]);
            }
            if(span>0){
                points.Clear();
                float total=0;
                for(int i=1;i<raw.Length;i++)total+=Vector3.Distance(raw[i-1],raw[i]);
                int pieces=Math.Max(1,Mathf.RoundToInt(total/span));
                float progress=0;
                for(int i=1;i<raw.Length;i++){
                    float ds=Vector3.Distance(raw[i-1],raw[i]);
                    while(points.Count<pieces-1 && (points.Count+1)*total/pieces<=progress+ds){
                        float t=((points.Count+1)*total/pieces-progress)/ds;
                        points.Add(Vector3.Lerp(raw[i-1],raw[i],t));
                    }
                    progress+=ds;
                }
                points.Add(raw[raw.Length-1]);
                for(int pass=0;pass<3;pass++){
                    var saved=points.ToArray();
                    for(int i=0;i<points.Count-1;i++){
                        var mid=.25f*((i==0?raw[0]:saved[i-1])+2*saved[i]+saved[i+1]);
                        if(map.chart.Free(mid,mid,map.radius+reserve))points[i]=mid;
                    }
                }
            }
            return points.Select(v=>new Waypoint{x=v.x,z=v.z}).ToArray();
        }

        public static bool Clear(NavigationPath path,StaticChart chart,float radius)
        {
            var q=path.samples;
            for(int i=1;i<q.Length;i++)
                if(!chart.Free(q[i-1].World,q[i].World,radius))return false;
            return true;
        }

        public static NavigationPath Build(BoatConfig boat,MotionProfile profile,NavigationCostMap map,
            Vector3[] raw,PlannerStats stats,PlannerSettings settings)
        {
            var original=profile.waypoints;
            bool collision=false;
            foreach(float span in new[]{0f,32f,24f,18f,14f,10f,-4f,-8f})
            foreach(float reserve in new[]{1.5f,.5f,0f}){
                map.Budget();
                var controls=Controls(raw,map,reserve,span);
                if(controls.Length==0)continue;
                profile.waypoints=controls;
                NavigationPath path;
                try{path=new NavigationPath(boat,profile);}
                catch(InvalidDataException){continue;}
                var q=path.samples;
                double maxK=0,jump=0;
                for(int i=0;i<q.Length;i++){
                    maxK=Math.Max(maxK,Math.Abs(q[i].curvature));
                    if(i>0)jump=Math.Max(jump,Math.Abs(q[i].curvature-q[i-1].curvature));
                }
                if(jump>settings.maxCurvatureStep)continue;
                if(!Clear(path,map.chart,map.radius)){collision=true;continue;}
                stats.max_curvature=maxK;stats.max_curvature_step=jump;
                return path;
            }
            profile.waypoints=original;
            stats.status=collision?"CollisionPrecheckFailed":"SmoothingFailed";
            stats.reason=collision?"All admissible splines intersect inflated geometry":"No candidate met radius and curvature limits";
            return null;
        }
    }
}


