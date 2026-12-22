using System;
using System.IO;
using UnityEngine;

namespace HmrUsv
{
    [Serializable] internal sealed class RoleCapturePlan
    {
        public string version;
        public float[] searchSectorsDeg;
        public int sectorTicks, reportIntervalTicks, inspectRefreshTicks, inspectTicks, patrolPeriodTicks;
        public float panDegPerSec, contextFovDeg, trackingRecoveryFovDeg, patrolPanDeg;
        [NonSerialized] public string source;

        public static RoleCapturePlan Load(string root, bool densePort)
        {
            bool enabled = ResearchRecorder.Argument("-hmrE3C","0") == "1";
#if UNITY_EDITOR
            if (!Application.isBatchMode) enabled = UnityEditor.SessionState.GetBool("HMR14.E3C",false);
#endif
            if (!enabled) return null;
            if (!densePort) throw new InvalidDataException("E3-C requires E2 S02 Collection.");
            var text = File.ReadAllText(Path.Combine(root,"Configs","role14_e3c.json"));
            var p = JsonUtility.FromJson<RoleCapturePlan>(text);
            if (p == null || p.version != "E3C.1" || p.searchSectorsDeg == null ||
                p.searchSectorsDeg.Length < 2 || Array.Exists(p.searchSectorsDeg,x=>!(Mathf.Abs(x)<=120)) ||
                p.sectorTicks <= 0 || p.patrolPeriodTicks <= 0 || p.inspectRefreshTicks <= 0 ||
                p.inspectRefreshTicks >= p.inspectTicks || p.inspectTicks < 180 || p.inspectTicks >= 450 ||
                p.reportIntervalTicks <= p.inspectTicks || !(p.panDegPerSec > 0 && p.panDegPerSec <= 90) ||
                !(p.patrolPanDeg > 0 && p.patrolPanDeg <= 90) || !(p.contextFovDeg >= 30 && p.contextFovDeg <= 90) ||
                !(p.trackingRecoveryFovDeg >= 45 && p.trackingRecoveryFovDeg <= 110))
                throw new InvalidDataException("Invalid role14_e3c.json");
            p.source = text;
            return p;
        }
    }

    internal sealed partial class RoleChannel
    {
        RoleCapturePlan capturePlan;
        readonly StreamWriter[] captureLogs = new StreamWriter[3];

        internal void StartRoleCapture(RoleCapturePlan plan,string root)
        {
            if (!Active || !opt.Images || hz != 50) throw new InvalidDataException("E3-C needs active RGB collection at 50 Hz.");
            capturePlan = plan;
            var meta = Directory.CreateDirectory(Path.Combine(root,"EnvironmentMetadata"));
            File.WriteAllText(Path.Combine(meta.FullName,"role14_e3c.json"),plan.source);
            for (int i=0;i<peers.Length;i++)
                captureLogs[i] = new StreamWriter(File.Open(Path.Combine(root,peers[i].id,"RoleCapture.jsonl"),
                    FileMode.CreateNew,FileAccess.Write,FileShare.Read)){AutoFlush=true};
        }

        // Camera commands only. No access to target transforms, masks, labels or future messages.
        void DirectView(int i,int tick,BoatConfig b,ref float yaw,ref float fov)
        {
            var p=capturePlan;
            var a=tasks[i];
            if (b.role=="environment_search")
            {
                if (a.stage==4) { a.viewPolicy="search_recheck"; yaw=Mathf.Clamp(yaw,-120,120); return; }
                yaw=p.searchSectorsDeg[tick/p.sectorTicks%p.searchSectorsDeg.Length];
                a.viewPolicy="sector_dwell";
                return;
            }
            float patrol=p.patrolPanDeg*Mathf.Sin(2*Mathf.PI*(tick%p.patrolPeriodTicks)/p.patrolPeriodTicks);
            if (b.role=="target_recognition")
            {
                if (!a.hasCue || a.stage==0 || a.stage==5 || tick-a.cue.sample>opt.lostTicks)
                {
                    yaw=patrol;
                    fov=p.contextFovDeg;
                    a.viewPolicy="inspect_patrol";
                }
                else if (a.stage==1 || tick-a.started<80)
                {
                    fov=Mathf.Max(p.contextFovDeg,fov);
                    a.viewPolicy="inspect_context";
                }
                else a.viewPolicy=tick-a.started<160?"inspect_pass":"inspect_detail";
                return;
            }
            if (!a.hasCue || a.stage==0 || a.stage==6)
            {
                yaw=-patrol;
                a.viewPolicy="track_patrol";
            }
            else if (a.stage==1 || !a.valid || tick-a.cue.sample>=opt.coastTicks)
            {
                // Keep the existing predictive bearing sweep. Widen on missing measurements only.
                fov=Mathf.Max(fov,p.trackingRecoveryFovDeg);
                a.viewPolicy=a.stage==1?"track_acquire":"track_recovery";
            }
            else a.viewPolicy="track_hold";
        }

        [Serializable] sealed class ViewRecord
        {
            public string mission_id,scenario_id,usv_id,role_id,sensor_id="rgb",timestamp_utc;
            public string policy,task_state,local_track_id,correlation_id;
            public int frame_id,simulation_tick,cue_tick,sector,assigned_cell,cells_sampled,cells_total;
            public float yaw_deg,pitch_deg,vertical_fov_deg;
            public bool allowed_for_inference=false;
        }

        // Sample after the camera has rendered, before the next Sense update.
        void RecordView(int i,int tick,BoatLog log,string utc)
        {
            if (capturePlan==null) return;
            var a=tasks[i];
            var row=new ViewRecord {
                mission_id=mid,scenario_id=scenario,usv_id=peers[i].id,role_id=peers[i].role.role_id,
                frame_id=log.Counts.rgb,simulation_tick=tick,timestamp_utc=utc,
                policy=a.viewPolicy,task_state=a.state,local_track_id=a.local,correlation_id=a.correlation,
                yaw_deg=a.yaw,pitch_deg=a.pitch,vertical_fov_deg=a.fov,
                cue_tick=a.hasCue?a.cue.sample:-1,assigned_cell=a.assigned,
                sector=a.viewPolicy=="sector_dwell"?tick/capturePlan.sectorTicks%capturePlan.searchSectorsDeg.Length:-1,
                cells_sampled=a.sampled,cells_total=a.visits?.Length??0
            };
            if (row.cue_tick>tick) throw new InvalidDataException("Future cue at RGB exposure");
            captureLogs[i].WriteLine(JsonUtility.ToJson(row));
        }
    }
}
