using System;
using System.IO;
using System.Collections.Generic;
using System.Linq;
using UnityEngine;
using Stopwatch=System.Diagnostics.Stopwatch;

namespace HmrUsv
{
    public sealed class DynamicLog:IDisposable
    {
        [Serializable] class Record<T>{
            public string mission_id,scenario_id,case_id,usv_id,sensor_id,timestamp_utc;
            public int frame_id,simulation_tick;
            public T data;
        }
        [Serializable] public class Truth{
            public string object_id,physical_instance_id,obstacle_type,visual_asset,collision_profile,motion_mode;
            public float physical_length,physical_width;
            public MovingPose state;
            public bool simulator_halt;
        }
        [Serializable] class Timing{
            public double calculation_ms,step_ms;
            public long managed_bytes;
        }
        [Serializable] class FrameTiming{
            public int rendered_frame;
            public float wall_ms;
        }
        [Serializable] class Session{
            public string mission_id,scenario_id,case_id,status;
            public int layout_seed,variant,traffic_count;
            public double process_cpu_ms,elapsed_wall_ms;
            public long managed_start_bytes,managed_peak_bytes;
        }
        readonly Session session;
        readonly Truth[] truth;
        readonly string root;
        readonly Dictionary<string,StreamWriter> files=new Dictionary<string,StreamWriter>();
        readonly Stopwatch wall=Stopwatch.StartNew(),step=new Stopwatch();
        readonly System.Diagnostics.Process process=System.Diagnostics.Process.GetCurrentProcess();
        readonly double started;
        readonly Timing timing=new Timing();
        readonly FrameTiming frame=new FrameTiming();
        public string Status="Stopped";
        int auditTick;
        string auditUtc;
        SafetyAudit audit;
        public void AuditTick(int tick,string utc){auditTick=tick;auditUtc=utc;}
        bool disposed;
        public DynamicLog(string root,DynamicFleet fleet,string mission,int seed,int variant,string source){
            this.root=root;
            started=process.TotalProcessorTime.TotalMilliseconds;
            session=new Session{mission_id=mission,scenario_id=fleet.scene.map,case_id=fleet.scene.id,
                layout_seed=seed,variant=variant,traffic_count=fleet.traffic.items.Length,managed_start_bytes=GC.GetTotalMemory(false)};
            File.WriteAllText(Path.Combine(root,"dynamic_config.json"),source);
            if(fleet.revision!=null){
                File.WriteAllText(Path.Combine(root,"revision.json"),JsonUtility.ToJson(fleet.revision,true));
                foreach(string dir in new[]{"ConflictGraph","DeliveryEvaluation","SafetyEvaluation","ShieldInterceptions","FailureEvaluation","ModelComparison"}){
                    Directory.CreateDirectory(Path.Combine(root,dir));
                    files[dir]=new StreamWriter(Path.Combine(root,dir,"records.jsonl"));
                }
                audit=fleet.audit;
                audit.Publish=f=>{
                    Write("SafetyEvaluation",f.subject,auditTick,auditUtc,f);
                    if(f.intercepted)Write("ShieldInterceptions",f.subject,auditTick,auditUtc,f);
                    Write("FailureEvaluation",f.subject,auditTick,auditUtc,f);
                };
            }
            truth=fleet.traffic.items.Select(o=>new Truth{object_id=o.object_id,physical_instance_id=o.physical_instance_id,
                obstacle_type=o.type.obstacle_type,visual_asset=o.type.visual_asset,physical_length=o.type.length,
                physical_width=o.type.width,collision_profile=o.type.collision_profile,motion_mode=o.motion.Mode}).ToArray();
            foreach(string dir in new[]{"DynamicObstacleGroundTruth","DynamicObstacleObservations","ObstacleTracks",
                "MotionPredictions","CollisionRisk","AvoidanceDecisions","ReplanningEvents","USVInteraction",
                "DynamicPerformance","RenderedFrames"}){
                Directory.CreateDirectory(Path.Combine(root,dir));
                files[dir]=new StreamWriter(Path.Combine(root,dir,"records.jsonl"));
            }
        }
        void Write<T>(string sensor,string id,int tick,string utc,T value){
            files[sensor].WriteLine(JsonUtility.ToJson(new Record<T>{mission_id=session.mission_id,scenario_id=session.scenario_id,
                case_id=session.case_id,usv_id=id,sensor_id=sensor,frame_id=tick+1,simulation_tick=tick,timestamp_utc=utc,data=value}));
        }
        public void StartStep(){step.Restart();}
        public void State(DynamicFleet f,int tick,string utc){
            timing.calculation_ms=step.Elapsed.TotalMilliseconds;
            for(int i=0;i<truth.Length;i++){
                truth[i].state=f.traffic.items[i].state;truth[i].simulator_halt=f.traffic.halted[i];
            }
            Write("DynamicObstacleGroundTruth","SCENE",tick,utc,truth);
        }
        public void Contacts(DynamicFleet fleet,int tick,string utc){
            for(int i=0;i<3;i++){
                var id="USV_"+(i+1).ToString("00");
                var c=fleet.agents[i];
                Write("DynamicObstacleObservations",id,tick,utc,fleet.fixes[i].ToArray());
                Write("ObstacleTracks",id,tick,utc,c.tracks.ToArray());
                var forecasts=new List<Forecast>();
                foreach(var t in c.tracks)foreach(var h in fleet.rules.horizons)
                    forecasts.Add(c.filter==null?ObstacleMotionPredictor.Predict(t,h):c.filter.Calibrated(t,h));
                if(fleet.revision!=null){
                    Write("ConflictGraph",id,tick,utc,c.rollout.graph);
                    Write("DeliveryEvaluation",id,tick,utc,fleet.streams[i].ledger.ToArray());
                    fleet.streams[i].ledger.Clear();
                    var comparisons=new List<Forecast>();
                    foreach(var track in c.tracks)foreach(string model in new[]{"CV","CTRV","CA"}){
                        var copy=track;copy.model=model;
                        foreach(float h in fleet.rules.horizons)comparisons.Add(ObstacleMotionPredictor.Predict(copy,h));
                    }
                    Write("ModelComparison",id,tick,utc,comparisons.ToArray());
                }
                Write("MotionPredictions",id,tick,utc,forecasts.ToArray());
                Write("CollisionRisk",id,tick,utc,c.risks.ToArray());
                Write("AvoidanceDecisions",id,tick,utc,c.Last);
                Write("USVInteraction",id,tick,utc,c.risks.Where(r=>r.obstacle_id.StartsWith("USV_",StringComparison.Ordinal)).ToArray());
                if(c.Event!=null)Write("ReplanningEvents",id,tick,utc,c.Event);
            }
        }
        public void EndStep(int tick,string utc){
            timing.managed_bytes=GC.GetTotalMemory(false);
            session.managed_peak_bytes=Math.Max(session.managed_peak_bytes,timing.managed_bytes);
            timing.step_ms=step.Elapsed.TotalMilliseconds;
            Write("DynamicPerformance","SCENE",tick,utc,timing);
        }
        public void Rendered(int tick,string utc){
            if(disposed)return;
            frame.rendered_frame++;frame.wall_ms=Time.unscaledDeltaTime*1000;
            Write("RenderedFrames","SCENE",tick,utc,frame);
        }
        internal void FlushCapture(){foreach(var f in files.Values)f.Flush();}
        public void Dispose(){
            if(disposed)return;disposed=true;
            foreach(var f in files.Values)f.Dispose();
            session.status=Status;session.elapsed_wall_ms=wall.Elapsed.TotalMilliseconds;
            session.process_cpu_ms=process.TotalProcessorTime.TotalMilliseconds-started;
            process.Dispose();
            File.WriteAllText(Path.Combine(root,"dynamic_report.json"),JsonUtility.ToJson(session,true));
        }
    }
}
