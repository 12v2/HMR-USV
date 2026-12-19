using System;
using System.IO;
using UnityEngine;

namespace HmrUsv
{
    // For evaluation only. None of these files are included in a sensor input stream.
    internal sealed class NavigationLog : IDisposable
    {
        [Serializable] class Key
        {
            public string mission_id,scenario_id,usv_id,role_id,sensor_id,timestamp_utc;
            public int frame_id,simulation_tick;
        }
        [Serializable] sealed class Plan : Key
        {
            public NavigationPath.Node[] samples;
        }
        [Serializable] sealed class Actual : Key
        {
            public string navigation_status;
            public double x,z,station_m,cross_track_error_m,heading_error_rad,yaw_rad,ground_speed_m_s,reference_speed_m_s;
            public int waypoints_reached;
        }
        [Serializable] sealed class Arrival : Key
        {
            public int waypoint;
            public double arrival_time_s,distance_m;
        }
        NavigationPath path;
        MotionProfile profile;
        readonly StreamWriter track,events;
        readonly string root;
        readonly Plan plan=new Plan();
        readonly Actual actual=new Actual();
        readonly Arrival arrival=new Arrival();
        int reached;

        public NavigationLog(string directory,string mission,string scenario,BoatConfig b,MotionProfile profile,NavigationPath path)
        {
            this.profile=profile;this.path=path;
            root=Path.Combine(directory,b.id,"GroundTruth");
            Directory.CreateDirectory(root);
            foreach(var k in new Key[]{plan,actual,arrival}){
                k.mission_id=mission;k.scenario_id=scenario;k.usv_id=b.id;k.role_id=b.role;
            }
            plan.sensor_id="planned_path";plan.samples=path.samples;
            actual.sensor_id="actual_path";arrival.sensor_id="waypoint_arrival";
            try{
                track=new StreamWriter(Path.Combine(root,"actual_path.jsonl"));
                events=new StreamWriter(Path.Combine(root,"waypoint_arrivals.jsonl"));
            }catch{Dispose();throw;}
        }

        // The initial plan stays immutable. Later complete references live in ReplanningEvents.
        public void Rebind(NavigationPath active,MotionProfile settings,int alreadyPassed){
            path=active;profile=settings;reached=alreadyPassed;
        }
        public void Record(MotionState s,string utc)
        {
            void Stamp(Key k){
                k.timestamp_utc=utc;k.frame_id=s.tick+1;k.simulation_tick=s.tick;
            }
            if(s.tick==0){
                Stamp(plan);
                File.WriteAllText(Path.Combine(root,"planned_path.json"),JsonUtility.ToJson(plan));
            }
            Stamp(actual);
            var e=path.Measure(s);
            actual.navigation_status=s.arrived?"Completed":s.waypoint==profile.waypoints.Length?"Stopping":"Following";
            actual.x=s.x;actual.z=s.z;actual.yaw_rad=s.yaw;actual.ground_speed_m_s=s.ground_speed;
            actual.station_m=e.station;actual.cross_track_error_m=e.cross;actual.heading_error_rad=e.heading;
            actual.reference_speed_m_s=e.speed;actual.waypoints_reached=path.TerminalOnly?(s.waypoint==profile.waypoints.Length?1:0):s.waypoint;
            if(path.TerminalOnly && reached<s.waypoint)reached=s.waypoint-1;
            track.WriteLine(JsonUtility.ToJson(actual));
            while(reached<s.waypoint){
                var w=profile.waypoints[reached++];
                Stamp(arrival);arrival.waypoint=reached;arrival.arrival_time_s=s.tick/50.0;
                arrival.distance_m=Math.Sqrt((w.x-s.x)*(w.x-s.x)+(w.z-s.z)*(w.z-s.z));
                events.WriteLine(JsonUtility.ToJson(arrival));
            }
        }
        internal void FlushCapture(){track.Flush();events.Flush();}
        public void Dispose(){track?.Dispose();events?.Dispose();}
    }
}
