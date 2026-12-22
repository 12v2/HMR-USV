using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using UnityEngine;

namespace HmrUsv
{
    // Status and anonymous sensor cues only. No simulator target identities.
    internal sealed partial class RoleChannel
    {
        [Serializable] class Policy {
            public string version, defaultRotation;
            public Rotation[] rotations;
            public Rule[] roles;
            public Network network;
        }
        [Serializable] class Rotation { public string name; public string[] roles; }
        [Serializable] class Rule {
            public string role_id,recording_policy;
            public string[] controller_observations,allowed_observations,allowed_actions,allowed_messages;
        }
        [Serializable] class Network {
            public int fixed_latency_ms,random_latency_ms,bandwidth_bytes_s,disconnect_from,disconnect_until,expiry_ms,seed;
            public float packet_loss;
        }
        [Serializable] class Packet: PeerMessageRecord {
            public string source_usv_id,source_role_id,destination_usv_id,destination_role_id,
                data_source="sensor_measurement",delivery_status,correlation_id,parent_message_id="";
            public long creation_timestamp_ns,send_timestamp_ns,receive_timestamp_ns=-1,
                available_timestamp_ns=-1,expiry_timestamp_ns;
            public int payload_size_bytes,latency_ms=-1,send_tick,simulation_tick,event_order;
            public bool packet_lost;
            public string confidence="unavailable",uncertainty="unavailable";
            public Packet Copy() => (Packet)MemberwiseClone();
        }
        [Serializable] class Note {
            public string mission_id,scenario_id,usv_id,role_id,role_assignment_id,rotation,
                version="1.4",sensor_id="rgb",event_type,reason,timestamp_utc;
            public int simulation_tick,frame_id,gps_frame,imu_frame,inbox_count,event_order;
            public long timestamp_ns,assigned_ns,effective_ns,end_ns=-1;
        }
        class Endpoint {
            public string id;
            public Rule role;
            public PeerJournal journal;
            public StreamWriter events;
            public long nextSend;
            public Dictionary<string,Packet> inbox=new Dictionary<string,Packet>();
            public bool CanRead(string sensor)=>role.allowed_observations.Contains(sensor);
            public void Receive(Packet p,long now) {
                if(p.recipient!=id || p.destination_role_id!=role.role_id || p.available_timestamp_ns>now ||
                   p.expiry_timestamp_ns<=now || p.packet_lost || (p.message_type=="PEER_STATUS" ? p.data_source!="sensor_measurement" : p.data_source!="rule_based_estimate") || !role.allowed_messages.Contains(p.message_type))
                    throw new InvalidDataException("Unauthorized status delivery");
                inbox[p.sender+"/"+p.message_type]=p;
                journal.Append(p);
            }
        }
        readonly Endpoint[] peers=new Endpoint[3];
        readonly List<Packet> queue=new List<Packet>();
        readonly string rotation,json;
        readonly Network net;
        readonly System.Random rng;
        readonly int hz;
        string mid,scenario;
        long start;
        StreamWriter assignments;
        public RoleChannel(string root,MissionConfig cfg,CapturePlan plan) {
            json=File.ReadAllText(Path.Combine(root,"Configs","roles.json"));
            var rules=JsonUtility.FromJson<Policy>(json);
            rotation=ResearchRecorder.Argument("-hmrRotation",rules.defaultRotation);
            var map=rules.rotations.Single(x=>x.name==rotation).roles;
            net=rules.network; hz=cfg.simulationHz;
            if(rules.version!="1.4" || map.Length!=3 || map.Distinct().Count()!=3 ||
               net.fixed_latency_ms<0 || net.random_latency_ms<0 || net.expiry_ms<=0 ||
               net.packet_loss<0 || net.packet_loss>1 || net.bandwidth_bytes_s<=0)
                throw new InvalidDataException("Invalid role or network settings");
            rng=new System.Random(net.seed);
            long bytes=(long)plan.selected.seconds*(cfg.usvs.Sum(b=>4L*b.camera.width*b.camera.height*b.camera.hz)
                        +4L*cfg.overviewWidth*cfg.overviewHeight*cfg.overviewHz);
            var drive=new DriveInfo(Path.GetPathRoot(cfg.collectionRoot));
            if(!drive.IsReady || drive.AvailableFreeSpace<bytes+plan.reserveMiB*1048576L)
                throw new IOException("Capture storage unavailable or insufficient");
            Debug.Log("Role14 uncompressed RGB+overview bytes estimate "+bytes);
            for(int i=0;i<3;i++){
                var boat=cfg.usvs[i];
                var ep=peers[i]=new Endpoint{id=boat.id,role=rules.roles.Single(r=>r.role_id==map[i])};
                if(!new[]{"rgb","gps","imu"}.All(ep.CanRead))throw new InvalidDataException("Required local sensors denied");
                boat.role=map[i];
            }
        }
        public void Open(string root,string mission,string scene) {
            mid=mission;scenario=scene;
            File.WriteAllText(Path.Combine(root,"role_policy.json"),json);
            assignments=new StreamWriter(Path.Combine(root,"role_assignments.jsonl")){AutoFlush=true};
            foreach(var ep in peers){
                ep.journal=new PeerJournal(root,ep.id);
                ep.events=new StreamWriter(Path.Combine(root,ep.id,"RoleEvents.jsonl")){AutoFlush=true};
            }
        }
        long TimeNs(int t)=>start+(long)t*1000000000/hz;
        Note Stamp(Endpoint ep,int t,string kind)=>new Note{mission_id=mid,scenario_id=scenario,
            usv_id=ep.id,role_id=ep.role.role_id,rotation=rotation,role_assignment_id=mid+"/"+ep.id+"/0",
            simulation_tick=t,timestamp_ns=TimeNs(t),assigned_ns=start,effective_ns=start,
            event_type=kind,reason="configured_rotation"};
        public void Capture(int t,DateTime epoch,string utc,BoatLog[] logs) {
            if(t==0)start=(epoch.Ticks-621355968000000000L)*100;
            long now=TimeNs(t);
            foreach(var p in queue.Where(x=>x.available_timestamp_ns<=now).ToArray()){
                queue.Remove(p);
                p.direction="receive";p.usv_id=p.recipient;p.timestamp_utc=utc;
                p.simulation_tick=t;p.event_order=1;p.delivery_status="delivered";
                int recipient=Array.FindIndex(peers,x=>x.id==p.recipient);
                peers[recipient].Receive(p,now);
                if(p.message_type!="PEER_STATUS")tasks[recipient].Accept(p,t);
            }
            for(int i=0;i<peers.Length;i++){
                var ep=peers[i];var c=logs[i].Counts;
                if(t==0)assignments.WriteLine(JsonUtility.ToJson(Stamp(ep,t,"assigned")));
                if(c.rgb>0 && c.rgb!=last[i]){
                    last[i]=c.rgb;
                    var note=Stamp(ep,t,ep.role.recording_policy);
                    note.frame_id=c.rgb;note.timestamp_utc=utc;note.event_order=2;
                    note.gps_frame=c.gps;note.imu_frame=c.imu;
                    note.inbox_count=ep.inbox.Values.Count(p=>p.expiry_timestamp_ns>now);
                    ep.events.WriteLine(JsonUtility.ToJson(note));
                }
                if(t%hz!=0 || !ep.role.allowed_actions.Contains("PEER_STATUS"))continue;
                foreach(var dst in peers.Where(d=>d!=ep && d.role.allowed_messages.Contains("PEER_STATUS"))){
                    string id=mid+"/"+ep.id+"/"+dst.id+"/"+t;
                    string payload="rgb_count="+c.rgb;
                    Transport(ep,dst,t,utc,c.rgb,id,payload,"PEER_STATUS",id,"","sensor_measurement");
                }
            }
        }
        void Transport(Endpoint ep,Endpoint dst,int t,string utc,int frame,string id,string payload,string type,string correlation,string parent,string source){
            long now=TimeNs(t);
            int n=System.Text.Encoding.UTF8.GetByteCount(payload);
            long send=Math.Max(now,ep.nextSend);
            ep.nextSend=send+(n*1000000000L+net.bandwidth_bytes_s-1)/net.bandwidth_bytes_s;
            long delivery=ep.nextSend+1000000L*(net.fixed_latency_ms+rng.Next(net.random_latency_ms+1));
            long step=1000000000L/hz, available=((delivery-start+step-1)/step)*step+start;
            long expiry=now+net.expiry_ms*1000000L;
            bool lost=rng.NextDouble()<net.packet_loss || (t>=net.disconnect_from && t<net.disconnect_until);
            var packet=new Packet{mission_id=mid,scenario_id=scenario,message_id=id,correlation_id=correlation,
                sender=ep.id,source_usv_id=ep.id,usv_id=ep.id,source_role_id=ep.role.role_id,
                recipient=dst.id,destination_usv_id=dst.id,destination_role_id=dst.role.role_id,
                message_type=type,data_source=source,parent_message_id=parent,direction="send",timestamp_utc=utc,simulation_tick=t,send_tick=t,
                event_order=4,frame_id=frame,payload=payload,payload_size_bytes=n,creation_timestamp_ns=now,
                send_timestamp_ns=send,expiry_timestamp_ns=expiry,packet_lost=lost,
                delivery_status=lost?"lost":available>=expiry?"expired":"queued"};
            ep.journal.Append(packet);
            if(packet.delivery_status!="queued")return;
            var pending=packet.Copy();
            pending.receive_timestamp_ns=delivery;pending.available_timestamp_ns=available;
            pending.latency_ms=(int)((delivery-now)/1000000);
            queue.Add(pending);
        }
        readonly int[] last=new int[3];
        public void Close(int tick,string reason){
            if(assignments==null)return;
            foreach(var ep in peers){
                var end=Stamp(ep,tick,"ended");end.reason=reason;end.end_ns=end.timestamp_ns;
                assignments.WriteLine(JsonUtility.ToJson(end));
                ep.events?.Dispose();ep.journal?.Dispose();
            }
            foreach(var a in tasks)a.log?.Dispose();
            foreach(var writer in captureLogs)writer?.Dispose();
            assignments.Dispose();assignments=null;
        }
    }
}
