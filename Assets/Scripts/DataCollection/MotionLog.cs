using System;
using System.IO;
using UnityEngine;

namespace HmrUsv
{
    // P2a sidecars leave v4 sensor CSVs and their original RNG streams unchanged.
    internal sealed class MotionLog : IDisposable
    {
        [Serializable] class Sample
        {
            public string mission_id,scenario_id,usv_id,role_id,sensor_id,timestamp_utc;
            public int frame_id,simulation_tick;
        }
        [Serializable] sealed class Truth : Sample
        {
            public string mode;
            public MotionState state;
        }
        [Serializable] sealed class Velocity : Sample
        {
            public string source;
            public Vector3 velocity_m_s;
            public float horizontal_speed_m_s;
        }
        readonly MotionProfile profile;
        readonly System.Random random;
        readonly Truth truth=new Truth();
        readonly Velocity gps=new Velocity();
        readonly StreamWriter states,ideal,observed;

        public MotionLog(string root,string mission,string scenario,BoatConfig boat,MotionProfile profile,int seed)
        {
            this.profile=profile;
            random=new System.Random(unchecked(seed+4937));
            foreach(var s in new Sample[]{truth,gps}){
                s.mission_id=mission;s.scenario_id=scenario;s.usv_id=boat.id;s.role_id=boat.role;
            }
            truth.mode=profile.mode;truth.sensor_id="motion_truth";
            try{
                states=new StreamWriter(Path.Combine(root,"GroundTruth","motion.jsonl"));
                ideal=new StreamWriter(Path.Combine(root,"GroundTruth","gps_velocity.jsonl"));
                observed=new StreamWriter(Path.Combine(root,"GPS","velocity.jsonl"));
            }catch{Dispose();throw;}
        }

        public void State(MotionState state,string utc)
        {
            truth.frame_id=state.tick+1;truth.simulation_tick=state.tick;truth.timestamp_utc=utc;
            truth.state=state;
            states.WriteLine(JsonUtility.ToJson(truth));
        }

        float Noise()=>(float)(profile.gpsVelocitySigma*Math.Sqrt(-2*Math.Log(1-random.NextDouble()))*
            Math.Cos(2*Math.PI*random.NextDouble()));

        public void GpsVelocity(MotionState state,Vector3 antenna,string utc,int frame)
        {
            gps.frame_id=frame;gps.simulation_tick=state.tick;gps.timestamp_utc=utc;
            Vector3 omega=state.attitude*state.gyro_body;
            Vector3 v=state.velocity+Vector3.Cross(omega,antenna-state.position);
            void Write(StreamWriter writer,string sensor,string source,Vector3 value)
            {
                gps.sensor_id=sensor;gps.source=source;gps.velocity_m_s=value;
                gps.horizontal_speed_m_s=new Vector2(value.x,value.z).magnitude;
                writer.WriteLine(JsonUtility.ToJson(gps));
            }
            Write(ideal,"gps_velocity_truth","SIM_TRUTH",v);
            Write(observed,"gps_velocity","SIM_GPS",v+new Vector3(Noise(),Noise(),Noise()));
        }

        internal void FlushCapture(){states.Flush();ideal.Flush();observed.Flush();}
        public void Dispose(){states?.Dispose();ideal?.Dispose();observed?.Dispose();}
    }
}
