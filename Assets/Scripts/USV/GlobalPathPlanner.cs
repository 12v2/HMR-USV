using System;
using System.Diagnostics;
using System.IO;
using UnityEngine;

namespace HmrUsv
{
    [Serializable] public sealed class PlannerSettings
    {
        public int version,timeoutMs;
        public float resolution,maxCurvatureStep;
        public string scenario;
        public PlannerBoat[] boats;
        public ScenarioPiece[] chartFixtures;
        public static PlannerSettings Parse(string json)
        {
            var p=JsonUtility.FromJson<PlannerSettings>(json);
            if(p==null || p.version!=1 || p.boats?.Length!=3 || p.timeoutMs<1 ||
                !(p.resolution>=.5f && p.resolution<=5 && p.maxCurvatureStep>0 && float.IsFinite(p.maxCurvatureStep)) ||
                (p.scenario!="S01" && p.scenario!="S02" && p.scenario!="S04"))
                throw new InvalidDataException("Invalid P2c configuration");
            for(int i=0;i<3;i++)
                if(p.boats[i]?.id!=$"USV_{i+1:00}")throw new InvalidDataException("Planner boat ID mismatch");
            return p;
        }
    }
    [Serializable] public sealed class PlannerStats
    {
        public string usv_id,status,reason;
        public int nodes_expanded;
        public double planning_ms,raw_length_m,smoothed_length_m,eta_s,min_clearance_m,
            max_curvature,max_curvature_step,min_radius_m;
        public float grid_m,search_padding_m,search_weight;
        public int attempts;
        public ObstacleInflation hull;
        public bool direct_blocked,has_obstacles;
    }
    [Serializable] public sealed class GlobalRoute
    {
        public string usv_id;
        public Vector3 start,goal;
        public Vector3[] raw;
        public NavigationPath.Node[] smooth;
        [NonSerialized] public PlannerStats stats;
    }

    public static class GlobalPathPlanner
    {
        // Only the task start, chart geometry and control specification cross this boundary.
        public static GlobalRoute Plan(StaticChart chart,BoatConfig boat,MotionProfile profile,
            PlannerBoat request,PlannerSettings settings,float radiusFloor,float safetyFloor)
        {
            var timer=Stopwatch.StartNew();
            var hull=new ObstacleInflation(request,radiusFloor,safetyFloor);
            var s=new PlannerStats{usv_id=boat.id,hull=hull,grid_m=settings.resolution,
                min_radius_m=profile.minRadius,status="NoFeasiblePath",has_obstacles=chart.obstacles.Length>0};
            var a=boat.start;a.y=0;
            var b=request.goal;b.y=0;
            var result=new GlobalRoute{usv_id=boat.id,start=a,goal=b,stats=s};
            float r=hull.sweptRadius;
            var original=profile.waypoints;
            try{
                if(!chart.Free(a,a,r)){s.status="StartBlocked";s.reason="Inflated start not free";return result;}
                if(!chart.Free(b,b,r)){s.status="GoalBlocked";s.reason="Inflated goal not free";return result;}
                if(Vector3.Distance(a,b)<.05f){s.reason="Start and goal coincide";return result;}
                s.direct_blocked=!chart.Free(a,b,r);
                var grid=new NavigationCostMap(chart,settings.resolution,r,request.clearanceWeight,timer,settings.timeoutMs);
                s.attempts=1;s.search_weight=request.clearanceWeight;
                result.raw=AStarPlanner.Search(grid,a,b,ref s.nodes_expanded);
                if(result.raw==null){
                    // Diagnostic only. A point solution is never returned to the controller.
                    var probe=new NavigationCostMap(chart,settings.resolution,0,0,timer,settings.timeoutMs);
                    int diagnostic=0;
                    s.reason=AStarPlanner.Search(probe,a,b,ref diagnostic)==null?"DisconnectedChart":"ChannelTooNarrow";
                    grid.Budget();return result;
                }
                for(int j=1;j<result.raw.Length;j++)
                    s.raw_length_m+=Vector3.Distance(result.raw[j-1],result.raw[j]);
                var path=PathSmoother.Build(boat,profile,grid,result.raw,s,settings);
                // If a safe polyline cuts a corner after fitting, search other corridors.
                // Additional padding affects graph search only. Never lower the physical footprint.
                if(path==null){
                    foreach(float pad in new[]{.75f,1.5f,2f,0f}){
                        grid.Budget();
                        float w=pad==0?0:request.clearanceWeight;
                        var retry=new NavigationCostMap(chart,settings.resolution,r+pad,w,timer,settings.timeoutMs);
                        s.attempts++;
                        var alt=AStarPlanner.Search(retry,a,b,ref s.nodes_expanded);
                        if(alt==null)continue;
                        path=PathSmoother.Build(boat,profile,grid,alt,s,settings);
                        if(path==null)continue;
                        result.raw=alt;s.search_padding_m=pad;s.search_weight=w;
                        s.raw_length_m=0;
                        for(int j=1;j<alt.Length;j++)s.raw_length_m+=Vector3.Distance(alt[j-1],alt[j]);
                        break;
                    }
                }
                grid.Budget();
                if(path==null)return result;
                s.smoothed_length_m=path.Length;
                var q=path.samples;
                float min=float.PositiveInfinity;
                for(int j=1;j<q.Length;j++){
                    min=Mathf.Min(min,chart.Gap(q[j-1].World,q[j].World));
                    s.eta_s+=2*(q[j].s-q[j-1].s)/Math.Max(.01,q[j].speed+q[j-1].speed);
                }
                s.min_clearance_m=s.has_obstacles?min-hull.radius:-1;
                grid.Budget();
                result.smooth=q;s.status="Feasible";s.reason="ValidatedSpline";
            }catch(TimeoutException){s.status="PlanningTimeout";s.reason="Per-boat planning deadline exceeded";}
            finally{
                if(s.status!="Feasible")profile.waypoints=original;
                s.planning_ms=timer.Elapsed.TotalMilliseconds;
            }
            return result;
        }
    }
}


