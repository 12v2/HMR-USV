using System;
using System.IO;
using System.Linq;
using UnityEngine;

namespace HmrUsv
{
    [Serializable] public sealed class RevisionSettings
    {
        public int version,delayTicks,occlusionTicks,coastTicks;
        public int[] sensorHz;
        public float[] viewDeg,boresight;
        public float dropProbability,occlusionProbability,rangeNoiseGain,associationGate,extraMargin;
        public string mode,observations;
        public bool Oracle=>mode=="Oracle";
        public bool Degraded=>observations=="Realistic";
        public static RevisionSettings Load(string root,string mode,string observations){
            var p=JsonUtility.FromJson<RevisionSettings>(File.ReadAllText(Path.Combine(root,"Configs","avoidance_revision.json")));
            p.mode=mode;p.observations=observations;
            if(p.version!=1 || (!p.Oracle && mode!="Autonomous") || (!p.Degraded && observations!="Ideal") ||
                p.sensorHz?.Length!=3 || p.viewDeg?.Length!=3 || p.boresight?.Length!=3 ||
                p.sensorHz.Any(h=>h<1 || 50%h!=0) || p.viewDeg.Any(a=>!(a>0 && a<=360)) ||
                p.boresight.Any(a=>!float.IsFinite(a)) || p.delayTicks<0 || p.occlusionTicks<0 || p.coastTicks<p.delayTicks ||
                !(p.dropProbability>=0 && p.dropProbability<=1 && p.occlusionProbability>=0 && p.occlusionProbability<=1 &&
                p.rangeNoiseGain>=0 && p.associationGate>0 && p.extraMargin>=0))
                throw new InvalidDataException("Invalid P2d-R experiment");
            return p;
        }
    }

    // Evaluation side only. No reference to the track manager or to a decision object.
    [Serializable] public sealed class SafetyFinding
    {
        public int candidate_tick;
        public string subject,other,kind,mode;
        public float gap,required;
        public bool collision,intercepted;
    }
    public sealed class SafetyAudit
    {
        public Action<SafetyFinding> Publish;
        public int infringements,intercepts,contacts;
        public float minimum=float.PositiveInfinity;
        readonly RevisionSettings options;
        readonly ObjectRegistry world;
        readonly ObstacleInflation[] hull;
        readonly float buffer;
        public SafetyAudit(RevisionSettings settings,ObjectRegistry map,ObstacleInflation[] hull,float buffer){
            options=settings;world=map;this.hull=hull;this.buffer=buffer;
        }
        public void Evaluate(MotionState[] a,MotionState[] b,DynamicObstacleManager traffic){
            SafetyFinding first=null;
            void Report(int i,string id,string kind,float gap,float limit){
                if(kind!="Static")minimum=Mathf.Min(minimum,gap);
                if(gap>limit)return;
                var finding=new SafetyFinding{candidate_tick=b[i].tick,subject=$"USV_{i+1:00}",other=id,kind=kind,
                    mode=options.mode,gap=gap,required=limit,collision=gap<=0,intercepted=options.Oracle};
                infringements++;if(finding.collision)contacts++;if(options.Oracle)intercepts++;
                Publish?.Invoke(finding);first??=finding;
            }
            for(int i=0;i<3;i++){
                Vector2 p=MovingPose.Flat(a[i].position),q=MovingPose.Flat(b[i].position);
                if(!float.IsFinite(q.sqrMagnitude+b[i].velocity.sqrMagnitude+b[i].acceleration.sqrMagnitude))
                    throw new InvalidDataException("Nonfinite dynamics");
                var h=hull[i];float s=h.sweptRadius-h.radius;
                Report(i,"boundary","Static",world.area_m/2-Mathf.Max(Mathf.Abs(q.x),Mathf.Abs(q.y))-h.radius,s);
                foreach(var o in world.objects)if(o.Blocks && WaterwayMap.Swept(a[i].position,b[i].position,o.Footprint,h.sweptRadius)){
                    // Same L-infinity expansion as WaterwayMap. Bisect only on a violation.
                    float lo=0,hi=h.sweptRadius;
                    for(int k=0;k<17;k++){
                        float mid=(lo+hi)*.5f;
                        if(WaterwayMap.Swept(a[i].position,b[i].position,o.Footprint,mid))hi=mid;else lo=mid;
                    }
                    Report(i,o.object_id,"Static",lo-h.radius,s);
                }
                for(int j=0;j<i;j++)
                    Report(i,$"USV_{j+1:00}","Peer",DynamicObstacleManager.Sweep(p-MovingPose.Flat(a[j].position),
                        q-MovingPose.Flat(b[j].position))-h.radius-hull[j].radius,s+hull[j].sweptRadius-hull[j].radius);
                for(int j=0;j<traffic.items.Length;j++){
                    var o=traffic.items[j];
                    Report(i,o.object_id,"Traffic",DynamicObstacleManager.Sweep(p-o.state.position,q-traffic.next[j].position)
                        -h.radius-o.type.Radius,buffer);
                }
            }
            if(first!=null && options.Oracle)
                throw new InvalidDataException($"OracleInterception {first.candidate_tick} {first.subject} {first.other} {first.gap:F4}");
        }
    }
}
