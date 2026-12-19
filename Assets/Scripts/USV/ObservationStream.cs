using System;
using System.Collections.Generic;
using System.Linq;
using UnityEngine;

namespace HmrUsv
{
    // Simulator-side delivery. truth_id is retained exclusively in the evaluation ledger.
    [Serializable] public class DeliveryAudit
    {
        public string truth_id,track_id,outcome;
        public int sampled,arrival;
        public float sigma,association_cost;
        public bool ambiguous,reappeared;
    }
    public sealed class ObservationStream
    {
        sealed class Packet { public RadarFix value; public DeliveryAudit audit; }
        readonly RevisionSettings p;
        readonly AvoidanceRules rules;
        readonly int index;
        readonly System.Random rnd;
        readonly Dictionary<string,int> blackout=new Dictionary<string,int>();
        readonly List<Packet> pending=new List<Packet>();
        readonly Dictionary<string,RadarFix> memory=new Dictionary<string,RadarFix>();
        public readonly List<DeliveryAudit> ledger=new List<DeliveryAudit>();
        int serial;
        public ObservationStream(int index,int seed,RevisionSettings p,AvoidanceRules rules){
            this.index=index;this.p=p;this.rules=rules;rnd=new System.Random(seed);
        }
        float N()=> (float)(Math.Sqrt(-2*Math.Log(1-rnd.NextDouble()))*Math.Sin(2*Math.PI*rnd.NextDouble()));
        public bool SampleAt(int tick)=>tick%(50/p.sensorHz[index])==0;
        public void Sense(MotionState own,string id,Vector2 pos,Vector2 velocity,float heading,float length,float width,bool peer){
            var d=pos-MovingPose.Flat(own.position);
            var a=new DeliveryAudit{truth_id=id,sampled=own.tick,arrival=-1};
            ledger.Add(a);
            float bearing=Mathf.DeltaAngle((float)own.yaw*Mathf.Rad2Deg+p.boresight[index],Mathf.Atan2(d.x,d.y)*Mathf.Rad2Deg);
            if(d.magnitude>rules.range || Mathf.Abs(bearing)>p.viewDeg[index]*.5f){a.outcome="OutsideView";return;}
            if(blackout.TryGetValue(id,out int until)){
                if(own.tick<until){a.outcome="Occluded";return;}
                blackout.Remove(id);a.reappeared=true;
            }else if(rnd.NextDouble()<p.occlusionProbability){
                blackout[id]=own.tick+p.occlusionTicks;a.outcome="Occluded";return;
            }
            if(rnd.NextDouble()<p.dropProbability){a.outcome="Dropped";return;}
            float scale=1+p.rangeNoiseGain*d.sqrMagnitude/(rules.range*rules.range);
            a.arrival=own.tick+rnd.Next(p.delayTicks+1);a.sigma=scale*rules.positionSigma;a.outcome="Queued";
            pending.Add(new Packet{audit=a,value=new RadarFix{obstacle_id=peer?id:null,peer=peer,
                observation_tick=own.tick,arrival_tick=a.arrival,observation_timestamp=own.tick/50d,
                position=pos+a.sigma*new Vector2(N(),N()),velocity=velocity+scale*rules.velocitySigma*new Vector2(N(),N()),
                length=length,width=width,heading=heading+scale*.12f*N()}});
        }

        // Peer transponder names are public. Non-peer plots carry no simulated object ID.
        string Associate(RadarFix f,out float best,out bool ambiguous){
            best=p.associationGate;float second=float.PositiveInfinity;string match=null;
            foreach(var prior in memory.Values){
                if(prior.peer)continue;
                float dt=(f.observation_tick-prior.observation_tick)*.02f;
                if(Math.Abs(dt)>p.coastTicks*.02f)continue;
                float cost=(prior.position+dt*prior.velocity-f.position).magnitude/(1+.6f*dt*dt)
                    +.15f*(prior.velocity-f.velocity).magnitude+.4f*Mathf.Abs(prior.length-f.length);
                if(cost<best){second=best;best=cost;match=prior.obstacle_id;}
                else second=Mathf.Min(second,cost);
            }
            ambiguous=match!=null && second-best<.5f;
            return match??$"L{index+1}_{++serial:000}";
        }
        public void Deliver(int tick,List<RadarFix> output){
            foreach(var k in memory.Where(k=>tick-k.Value.observation_tick>p.coastTicks).Select(k=>k.Key).ToArray())memory.Remove(k);
            foreach(var packet in pending.Where(x=>x.value.arrival_tick<=tick).OrderBy(x=>x.value.observation_tick)){
                var f=packet.value;var a=packet.audit;
                if(a.sampled<tick)ledger.Add(a);
                if(!f.peer)f.obstacle_id=Associate(f,out a.association_cost,out a.ambiguous);
                a.track_id=f.obstacle_id;
                if(memory.TryGetValue(f.obstacle_id,out var previous) && previous.observation_tick>=f.observation_tick){
                    a.outcome="Stale";continue;
                }
                a.outcome="Delivered";memory[f.obstacle_id]=f;output.Add(f);
            }
            pending.RemoveAll(x=>x.value.arrival_tick<=tick);
        }
    }

    // Causal finite-window derivatives. Label-side target classes and future maneuver programs are unavailable here.
    public sealed class RevisionTracker
    {
        readonly Dictionary<string,List<RadarFix>> history=new Dictionary<string,List<RadarFix>>();
        readonly Dictionary<string,ObstacleTrack> active=new Dictionary<string,ObstacleTrack>();
        readonly ObstacleTrackManager basic=new ObstacleTrackManager();
        readonly Dictionary<string,float> residual=new Dictionary<string,float>();
        public void Update(int now,List<RadarFix> plots,List<ObstacleTrack> result,int lifetime){
            foreach(var f in plots){
                var t=basic.Update(f,now);
                if(!history.TryGetValue(f.obstacle_id,out var h))history[f.obstacle_id]=h=new List<RadarFix>();
                h.RemoveAll(v=>f.observation_tick-v.observation_tick>50);
                if(h.Count>0){
                    var start=h[0];
                    float dt=(f.observation_tick-start.observation_tick)*.02f;
                    float speed=f.velocity.magnitude;
                    t.turn_rate=Mathf.Clamp(Mathf.DeltaAngle(start.heading,f.heading)/dt,-45,45);
                    t.estimated_acceleration=Vector2.ClampMagnitude((f.velocity-start.velocity)/dt,3.2f);
                    t.maneuver=Mathf.Abs(t.turn_rate)>7 || t.estimated_acceleration.magnitude>.65f;
                    if(t.maneuver)t.estimated_velocity=f.velocity;
                    else if(h.Count>=3)t.estimated_velocity=(f.velocity+h[h.Count-1].velocity+h[h.Count-2].velocity)/3;
                    t.model=speed>.45f && Mathf.Abs(t.turn_rate)>2.3f?"CTRV":
                        Mathf.Abs(speed-start.velocity.magnitude)>.48f*dt && dt>=.38f?"CA":"CV";
                    // Online one-second innovations calibrate the short-horizon scale, using only arrived observations.
                    if(dt>=.75f){
                        float error=(start.position+start.velocity*dt-f.position).magnitude;
                        residual.TryGetValue(f.obstacle_id,out float prior);
                        residual[f.obstacle_id]=Mathf.Lerp(prior,Mathf.Min(4,error),.23f);
                    }
                }
                h.Add(f);active[f.obstacle_id]=t;
            }
            foreach(var key in active.Keys.ToArray()){
                var t=active[key];int age=now-t.observation_tick;
                if(age>lifetime){active.Remove(key);history.Remove(key);residual.Remove(key);continue;}
                t.observation_age=age*.02;
                result.Add(t);
            }
        }
        // Observe only matured residuals. A rolling 90th percentile calibrates each horizon separately.
        readonly Dictionary<(string,int),Vector2> forecasts=new Dictionary<(string,int),Vector2>();
        readonly Dictionary<int,Queue<float>> errors=new Dictionary<int,Queue<float>>();
        public void Calibrate(int now,List<RadarFix> fixes,List<ObstacleTrack> tracks,float[] horizons){
            foreach(var f in fixes){
                foreach(float h in horizons){
                    int ticks=Mathf.RoundToInt(h*50);
                    var key=(f.obstacle_id+"@"+ticks,f.observation_tick);
                    if(!forecasts.TryGetValue(key,out var old))continue;
                    if(!errors.TryGetValue(ticks,out var q))errors[ticks]=q=new Queue<float>();
                    q.Enqueue((old-f.position).magnitude);
                    if(q.Count>160)q.Dequeue();
                }
            }
            foreach(var k in forecasts.Keys.Where(k=>k.Item2<now-150).ToArray())forecasts.Remove(k);
            foreach(var t in tracks)foreach(float h in horizons){
                int ticks=Mathf.RoundToInt(h*50);
                forecasts[(t.obstacle_id+"@"+ticks,now+ticks)]=RevisionForecast.At(t,h).predicted_position;
            }
        }
        public Forecast Calibrated(ObstacleTrack t,float h){
            var f=RevisionForecast.At(t,h,Innovation(t.obstacle_id));
            if(errors.TryGetValue(Mathf.RoundToInt(h*50),out var q) && q.Count>=24){
                var sorted=q.ToArray();Array.Sort(sorted);
                float r=sorted[Mathf.CeilToInt((sorted.Length+1)*.9f)-1];
                // 90% radial quantile for an isotropic bivariate Gaussian.
                f.predicted_covariance=Mathf.Pow(Mathf.Max(.05f,r)/2.145966f,2);
            }
            return f;
        }
        public float Innovation(string key)=>residual.TryGetValue(key,out float x)?x:0;
    }

    public static class RevisionForecast
    {
        // Bound impulse duration. Continue with the terminal velocity after the supported maneuver window.
        public static Forecast At(ObstacleTrack t,float horizon,float residual=0){
            float span=horizon+(float)t.observation_age;
            t.observation_age=0;
            float hold=t.model=="CA"?.75f:t.model=="CTRV"?(Mathf.Abs(t.turn_rate)>9?1.2f:4f):span;
            float used=Mathf.Min(span,hold);
            var f=ObstacleMotionPredictor.Predict(t,used);
            f.predicted_position+=f.predicted_velocity*(span-used);
            f.prediction_horizon=horizon;
            float sigma=.06f+.05f*span+Mathf.Min(3,residual)*(.56f+.42f*span)
                +(t.maneuver?.18f:.009f)*span*span;
            f.predicted_covariance=sigma*sigma;
            return f;
        }
    }
}
