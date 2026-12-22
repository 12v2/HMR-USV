using System;
using System.IO;
using System.Linq;
using UnityEngine;
namespace HmrUsv
{
    [Serializable] internal sealed class CapturePlan
    {
        [Serializable] public class Preset {
            public string name;
            public int seconds,overviewWidth,overviewHeight;
            public int[] widths,heights,hz;
        }
        [Serializable] public class Durations { public Duration[] profiles; }
        [Serializable] public class Duration {
            public string name,timeout_policy;
            public int minimum_duration_s,maximum_duration_s,observation_horizon_s,post_event_capture_s;
            public string[] completion_conditions;
            public int first_complete_tick=-1,consecutive_ticks;
            public string end_reason;
            bool report,recognition,ack;
            public void Validate(){
                bool window=timeout_policy=="complete_window";
                if(minimum_duration_s<10 || maximum_duration_s<minimum_duration_s || maximum_duration_s>1800 ||
                   observation_horizon_s<0 || post_event_capture_s<0 ||
                   observation_horizon_s+post_event_capture_s>maximum_duration_s ||
                   completion_conditions==null || completion_conditions.Length==0 ||
                   (!window && timeout_policy!="timeout") ||
                   completion_conditions.Any(c=>window?c!="elapsed":
                        !(new[]{"reported","recognized","accepted","continuous"}).Contains(c)) ||
                   (completion_conditions.Contains("continuous") && observation_horizon_s==0))
                    throw new InvalidDataException("Invalid duration profile "+name);
            }
            // End on whole seconds to preserve all sensor-count invariants.
            public string Step(int ticks,RoleChannel bus){
                bool Has(string state)=>Enumerable.Range(0,3).Any(i=>bus.Status(i)==state);
                if(timeout_policy=="complete_window")return ticks>=maximum_duration_s*50?"Completed":null;
                if(Has("TRACK_FAILED")||Has("HANDOFF_FAILED")||Has("FAILED")){
                    end_reason=Has("TRACK_FAILED")?"track_failed":Has("HANDOFF_FAILED")?"handoff_failed":"recognition_failed";
                    return "Failed";
                }
                report|=Has("REPORT_CANDIDATE");
                recognition|=Has("REQUEST_TRACKING");
                ack|=Has("RETURN_TO_PATROL");
                bool tracking=bus.TrackingMeasurement;
                consecutive_ticks=tracking?consecutive_ticks+1:0;
                bool done=completion_conditions.All(c=>c=="reported"?report:c=="recognized"?recognition:
                    c=="accepted"?ack:consecutive_ticks>=observation_horizon_s*50);
                if(!done)first_complete_tick=-1;
                else if(first_complete_tick<0)first_complete_tick=ticks;
                if(done && ticks%50==0 && ticks>=minimum_duration_s*50 &&
                   ticks-first_complete_tick>=post_event_capture_s*50)return "Completed";
                return ticks>=maximum_duration_s*50?"Timeout":null;
            }
        }
        [NonSerialized] public Duration duration;
        public Preset[] presets;
        public int segmentSeconds,flushSeconds,reserveMiB;
        public float surveyYaw,scanSeconds,rangeThreshold,cellMeters,viewBaseline;
        [NonSerialized] public int stopAfter;
        [NonSerialized] public Preset selected;
        public static CapturePlan Apply(SeaProfile scene,MissionConfig m,string name){
            var p=JsonUtility.FromJson<CapturePlan>(File.ReadAllText(Path.Combine(scene.root,"capture.json")));
            string profile=ResearchRecorder.Argument("-hmrDuration","");
            if(!string.IsNullOrEmpty(profile)){
                var file=Path.Combine(scene.root,"mission_duration_profiles.json");
                p.duration=JsonUtility.FromJson<Durations>(File.ReadAllText(file)).profiles.Single(d=>d.name==profile);
                p.duration.Validate();
                name="survey";
            }
#if UNITY_EDITOR
            // A dedicated full-rate window for the S02 E3-C recovery check.
            if(!Application.isBatchMode && UnityEditor.SessionState.GetBool("HMR14.F2",false)
                && UnityEditor.SessionState.GetBool("HMR14.E3C",false) && p.duration==null)
                name="recovery60";
#endif
            var f=p.selected=p.presets.Single(s=>s.name==name);
            if(p.duration!=null)f.seconds=p.duration.maximum_duration_s;
            if(m.simulationHz!=50 || f.seconds<10 || f.seconds>1800 || p.flushSeconds<1 || p.segmentSeconds<p.flushSeconds ||
               p.reserveMiB<100 || p.scanSeconds<1 || p.cellMeters<1 || p.viewBaseline<0 || p.rangeThreshold<=0)
                throw new InvalidDataException("Invalid Maritime V1.2 collection settings");
            p.stopAfter=int.Parse(ResearchRecorder.Argument("-hmrStopTick","0"));
            if(f.widths!=null && f.widths.Length!=0){
                for(int i=0;i<3;i++){
                    var cam=m.usvs[i].camera;
                    cam.width=f.widths[i];cam.height=f.heights[i];cam.hz=f.hz[i];
                }
                m.overviewWidth=f.overviewWidth;m.overviewHeight=f.overviewHeight;
            }
            return p;
        }
        public void PointCamera(UsvPlatform[] platforms,MissionConfig m,int tick){
            for(int i=0;i<3;i++){
                var b=m.usvs[i];
                if(b.role!="environment_search")continue;
                float azimuth=b.camera.yawDeg+surveyYaw*Mathf.Sin(tick*2*Mathf.PI/(50*scanSeconds));
                platforms[i].RgbCamera.transform.localRotation=Quaternion.Euler(b.camera.pitchDeg,azimuth,0);
            }
        }
    }
}
