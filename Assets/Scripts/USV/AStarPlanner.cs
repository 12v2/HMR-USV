using System;
using System.Collections.Generic;
using UnityEngine;

namespace HmrUsv
{
    public static class AStarPlanner
    {
        // Euclidean lower bound; penalties never decrease metric edge costs.
        public static Vector3[] Search(NavigationCostMap map,Vector3 start,Vector3 goal,ref int expanded)
        {
            int n=map.width,source=map.Anchor(start),target=map.Anchor(goal);
            if(source<0 || target<0)return null;
            var g=new double[n*n];var parent=new int[n*n];var closed=new bool[n*n];
            var queue=new SortedSet<(double f,int index)>();
            double H(int k)=>Vector3.Distance(map.Point(k),map.Point(target));
            queue.Add((H(source),source));
            while(queue.Count>0){
                map.Budget();
                var entry=queue.Min;queue.Remove(entry);
                int u=entry.index;
                if(closed[u])continue;
                closed[u]=true;expanded++;
                if(u==target){
                    var path=new List<Vector3>{goal};
                    for(int k=u;;k=parent[k]){
                        var p=map.Point(k);
                        if((path[path.Count-1]-p).sqrMagnitude>1e-10f)path.Add(p);
                        if(k==source)break;
                    }
                    if((path[path.Count-1]-start).sqrMagnitude>1e-10f)path.Add(start);
                    path.Reverse();return path.ToArray();
                }
                int x=u%n,z=u/n;
                for(int dz=-1;dz<=1;dz++)for(int dx=-1;dx<=1;dx++){
                    if(x+dx<0 || x+dx>=n || z+dz<0 || z+dz>=n)continue;
                    int v=u+dx+n*dz;
                    if(closed[v] || map.Cost(v)<0)continue;
                    if(dx!=0 && dz!=0 && (map.Cost(u+dx)<0 || map.Cost(u+n*dz)<0))continue;
                    var a=map.Point(u);var b=map.Point(v);
                    double trial=g[u]+Vector3.Distance(a,b)*.5*(map.Cost(u)+map.Cost(v));
                    if(g[v]>0 && trial>=g[v])continue;
                    if(!map.chart.Free(a,b,map.radius))continue;
                    parent[v]=u;g[v]=trial;queue.Add((trial+H(v),v));
                }
            }
            return null;
        }
    }
}
