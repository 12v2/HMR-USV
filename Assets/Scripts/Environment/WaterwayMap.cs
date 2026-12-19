using System;
using System.IO;
using System.Collections.Generic;
using UnityEngine;

namespace HmrUsv
{
    // X east, Z north. Axis-aligned conservative footprints include the full hull.
    public static class WaterwayMap
    {
        public static Rect Box(Vector3 p, Vector3 size) =>
            new Rect(p.x - size.x/2, p.z - size.z/2, size.x, size.z);

        public static bool Inside(Rect box, float half) =>
            box.xMin >= -half && box.xMax <= half && box.yMin >= -half && box.yMax <= half;

        // Slab intersection with an expanded rectangle. Touching counts as a conflict.
        public static bool Swept(Vector3 a, Vector3 b, Rect r, float radius)
        {
            float lo=0, hi=1;
            bool Axis(float x, float v, float min, float max)
            {
                if (Mathf.Abs(v)<1e-7f) return x>=min && x<=max;
                float t0=(min-x)/v, t1=(max-x)/v;
                lo=Mathf.Max(lo,Mathf.Min(t0,t1));
                hi=Mathf.Min(hi,Mathf.Max(t0,t1));
                return lo<=hi;
            }
            return Axis(a.x,b.x-a.x,r.xMin-radius,r.xMax+radius)
                && Axis(a.z,b.z-a.z,r.yMin-radius,r.yMax+radius);
        }

        public static Vector3 End(BoatConfig b,double duration) =>
            b.start + Quaternion.Euler(0,b.headingDeg,0)*Vector3.forward*(float)(b.speedMetersPerSecond*duration);

        public static bool HitsRoute(MissionConfig m, Rect rect, float radius)
        {
            foreach(var b in m.usvs)
                if(Swept(b.start,End(b,m.durationSeconds),rect,radius))return true;
            return false;
        }

        [Serializable] public class Grid
        {
            public string convention="Rows from south to north, columns west to east. 1 = blocked including hull and clearance. Cell centers only.";
            public float origin_m,cell_m;
            public int width,blocked,free,connected_components;
            public string[] rows;
            public bool south_to_north;
        }

        // Evaluation grid only. Continuous route checks above are authoritative.
        public static Grid Summarize(ObjectRegistry reg)
        {
            int n=Mathf.CeilToInt(reg.area_m/2);
            var grid=new Grid{width=n,origin_m=-reg.area_m/2,cell_m=reg.area_m/n,rows=new string[n]};
            float radius=reg.hull_radius_m+reg.clearance_m;
            var visited=new bool[n*n];
            var bounds=new List<Rect>();
            foreach(var o in reg.objects)if(o.Blocks){
                Rect r=o.Footprint;
                bounds.Add(Rect.MinMaxRect(r.xMin-radius,r.yMin-radius,r.xMax+radius,r.yMax+radius));
            }
            int first=Mathf.CeilToInt(radius/grid.cell_m-.5f);
            for(int row=0;row<n;row++){
                var line=new char[n];
                for(int col=0;col<n;col++){
                    float x=grid.origin_m+(col+.5f)*grid.cell_m,z=grid.origin_m+(row+.5f)*grid.cell_m;
                    bool block=row<first||col<first||row>=n-first||col>=n-first;
                    if(!block)foreach(var r in bounds){
                        if(x>=r.xMin && x<=r.xMax && z>=r.yMin && z<=r.yMax){block=true;break;}
                    }
                    line[col]=block?'1':'0';
                    visited[row*n+col]=block;
                    if(block)grid.blocked++;else grid.free++;
                }
                grid.rows[row]=new string(line);
            }
            var frontier=new Queue<int>();
            void Visit(int index){if(!visited[index]){visited[index]=true;frontier.Enqueue(index);}}
            for(int k=0;k<visited.Length;k++){
                if(visited[k])continue;
                grid.connected_components++;
                Visit(k);
                bool south=false,north=false;
                while(frontier.Count>0){
                    int index=frontier.Dequeue(), row=index/n,col=index%n;
                    south|=row==first; north|=row==n-1-first;
                    if(col>0)Visit(index-1);
                    if(col<n-1)Visit(index+1);
                    if(row>0)Visit(index-n);
                    if(row<n-1)Visit(index+n);
                }
                grid.south_to_north|=south && north;
            }
            return grid;
        }

        public static void CheckFleet(MissionConfig m,float radius)
        {
            float half=m.search.areaMeters/2;
            for(int i=0;i<m.usvs.Length;i++){
                var a=m.usvs[i];
                var end=End(a,m.durationSeconds);
                var size=Vector3.one*(radius*2);
                if(!Inside(Box(a.start,size),half)||!Inside(Box(end,size),half))
                    throw new InvalidDataException("Route outside waterway: "+a.id);
                for(int j=0;j<i;j++){
                    var b=m.usvs[j];
                    Vector3 start=a.start-b.start, finish=end-End(b,m.durationSeconds);
                    start.y=finish.y=0;
                    var delta=finish-start;
                    float t=delta.sqrMagnitude>0 ? Mathf.Clamp01(-Vector3.Dot(start,delta)/delta.sqrMagnitude):0;
                    if((start+t*delta).magnitude<=2*radius)
                        throw new InvalidDataException("Simultaneous hull conflict: "+a.id+" / "+b.id);
                }
            }
        }
    }
}
