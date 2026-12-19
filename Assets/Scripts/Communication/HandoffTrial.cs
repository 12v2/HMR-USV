using System;
using System.IO;
using System.Linq;
using System.Collections.Generic;
using UnityEngine;

namespace HmrUsv
{
    // Scripted observation baseline driven by image-mask visibility. Evaluator IDs stay in the evaluation log.
    internal sealed class HandoffTrial : IDisposable
    {
        sealed class Notice { public string token,target,originTrack; public int sender; public HashSet<int> accepted=new HashSet<int>(); }
        sealed class Track
        {
            public int peer; public string id, evaluationId; public Vector2 center;
        }
        readonly List<Track> tracks=new List<Track>();
        int trackNumber;
        readonly List<Notice> notices=new List<Notice>();
        readonly Dictionary<string,bool> previous=new Dictionary<string,bool>();
        readonly MissionConfig cfg;
        readonly string mission,scenario;
        readonly StreamWriter lifecycle;
        readonly StreamWriter[] histories;
        readonly PeerJournal[] peers;
        public HandoffTrial(string root,string scenarioId,MissionConfig config)
        {
            cfg=config;scenario=scenarioId;mission=Path.GetFileName(root);
            lifecycle=ResearchRecorder.Table(root,"GroundTruth/lifecycle.csv","timestamp_utc,observer_usv_id,frame_id,target_id,event,token,identity_correct");
            histories=config.usvs.Select(b=>ResearchRecorder.Table(root,b.id+"/Task/history.csv","timestamp_utc,frame_id,role,action,token,image_u,image_v")).ToArray();
            peers=config.usvs.Select(b=>new PeerJournal(root,b.id)).ToArray();
            using(var assignment=ResearchRecorder.Table(root,"Task/role_assignment.csv","usv_id,role,group"))
            using(var profiles=ResearchRecorder.Table(root,"Task/camera_profile.csv","usv_id,width,height,vertical_fov_deg,hz"))
            foreach(var boat in config.usvs){
                assignment.WriteLine($"{boat.id},{boat.role},{config.search.trial.roleGroup}");
                profiles.WriteLine(FormattableString.Invariant($"{boat.id},{boat.camera.width},{boat.camera.height},{boat.camera.verticalFovDeg},{boat.camera.hz}"));
            }
        }
        public void Sample(int i,int frame,string utc,List<KeyValuePair<Vector2,string>> observations)
        {
            // Associate unlabeled image centers first. Truth IDs travel only to the scoring log.
            var unmatched=tracks.Where(t=>t.peer==i).ToList();
            foreach(var observation in observations.OrderBy(o=>o.Key.x).ThenBy(o=>o.Key.y)){
                var track=unmatched.OrderBy(t=>(t.center-observation.Key).sqrMagnitude).FirstOrDefault();
                if(track==null || Vector2.Distance(track.center,observation.Key)>.45f){
                    track=new Track{peer=i,id="local-"+(++trackNumber)};
                    tracks.Add(track);
                }else unmatched.Remove(track);
                track.center=observation.Key;
                track.evaluationId=observation.Value;
                Record(i,frame,utc,track.id,track.evaluationId,true,track.center.x,1-track.center.y);
            }
            foreach(var track in unmatched){
                Record(i,frame,utc,track.id,track.evaluationId,false,0,0);
                tracks.Remove(track);
            }
        }
        private void Record(int i,int frame,string utc,string localId,string target,bool seen,float u,float v)
        {
            var boat=cfg.usvs[i];
            string key=i+"/"+localId;
            previous.TryGetValue(key,out bool old);
            previous[key]=seen;
            if(!seen && !old)return;
            string action=boat.role=="environment_search"?"search_observation":boat.role=="target_recognition"?"recognition_observation":"tracking_observation";
            if(!seen)action="lost";
            string token="";
            if(boat.role=="target_recognition" && old && seen)return; // recognition records acquisition decisions; tracking also records continuing updates
            if(old!=seen)lifecycle.WriteLine($"{utc},{boat.id},{frame},{target},{(seen?"visible":"lost")},,");
            if(seen && boat.role=="environment_search" && !notices.Any(n=>n.sender==i && n.originTrack==localId)){
                var n=new Notice{sender=i,target=target,originTrack=localId,token="report-"+(notices.Count+1)};
                notices.Add(n);token=n.token;
                lifecycle.WriteLine($"{utc},{boat.id},{frame},{target},reported,{token},");
                for(int j=0;j<peers.Length;j++)if(j!=i){
                    var record=new PeerMessageRecord{mission_id=mission,scenario_id=scenario,usv_id=boat.id,
                        frame_id=frame,timestamp_utc=utc,message_id=n.token+"-"+j,sender=boat.id,recipient=cfg.usvs[j].id,
                        direction="send",message_type="visual_notice",payload=FormattableString.Invariant($"{n.token}|{u:F4}|{1-v:F4}")};
                    peers[i].Append(record);
                    record.direction="receive";record.usv_id=cfg.usvs[j].id;peers[j].Append(record);
                }
            }else if(seen && !old && boat.role!="environment_search"){
                // Compare the newest unconsumed report to this local visual acquisition.
                var n=notices.LastOrDefault(x=>x.sender!=i && !x.accepted.Contains(i));
                if(n!=null){
                    token=n.token;n.accepted.Add(i);
                    bool correct=n.target==target;
                    bool lost=!previous[n.sender+"/"+n.originTrack];
                    lifecycle.WriteLine($"{utc},{boat.id},{frame},{target},{(lost?"reacquired":"associated")},{token},{(correct?1:0)}");
                }
            }
            histories[i].WriteLine(seen?FormattableString.Invariant($"{utc},{frame},{boat.role},{action},{token},{u:F4},{1-v:F4}"):$"{utc},{frame},{boat.role},{action},,,");
        }
        public void Dispose(){lifecycle.Dispose();foreach(var h in histories)h.Dispose();foreach(var p in peers)p.Dispose();}
    }
}
