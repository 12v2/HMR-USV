using System;
using System.IO;
using System.Linq;
using System.Collections.Generic;
using UnityEngine;

namespace HmrUsv
{
    // Write-only scene evaluator. Calls occur after capture/commit, never in navigation.
    internal sealed class SeaRecorder : IDisposable
    {
        [Serializable] internal class Key {
            public string mission_id,scenario_id,usv_id,role_id,sensor_id,timestamp_utc;
            public int frame_id,simulation_tick;
        }
        [Serializable] internal class Label : Key {
            public string target_id,instance_id,visual_class,simulator_type,asset,mesh_hash,motion,quality,mask_ref,image_ref;
            public string source="unity_geometry",scope="annotation_only";
            public int visible_pixels,projected_pixels;
            public bool target_visible,truncated;
            public int[] bbox_xyxy;
            public float visible_ratio,occlusion_ratio,distance_m,aspect_deg,heading_deg;
            public Vector3 position,velocity,acceleration,dimensions;
        }
        [Serializable] class VisibilityAudit : Key {
            public string target_id,instance_id,scope="annotation_only",edge_test,method;
            public int projected_pixels,water_reference_pixels,visible_pixels,disagreement_pixels;
            public float water_loss_fraction,additional_occlusion;
        }
        [Serializable] class Association : Key {
            public string target_id,track_id,episode,method="simulated_contact_id",scope="evaluation_only";
            public int observed_tick=-1,decision_tick=-1;
        }
        [Serializable] class RoleFrame : Key {
            public string objective,behavior,task_status,image_ref;
            public bool in_region;
            public int contact_tick,contact_count;
        }
        [Serializable] class Evidence : Key {
            public string scope="annotation_only",task,focus_id;
            public string[] candidates,first_seen,continued,lost,reacquired;
            public int occupied_sectors;
            public bool in_region;
        }
        [Serializable] class Nav : Key {
            public Vector3 position,velocity;
            public string state,avoidance,observed_risk;
            public int waypoint;
        }
        [Serializable] class Encounter : Key {
            public string other_id,relation,scope="annotation_only";
            public float distance_m;
        }
        [Serializable] class Transit : Key {
            public string subject,behavior,yield_to;
            public int route_index;
            public bool simulator_interlock;
        }
        readonly Dictionary<string,StreamWriter> writers=new Dictionary<string,StreamWriter>();
        internal MaritimeEvents Extra;
        readonly DynamicFleet fleet;
        readonly SeaProfile scene;
        readonly MissionConfig config;
        readonly UsvPlatform[] platforms;
        readonly string id,directoryPath;
        readonly Dictionary<string,string> hashes=new Dictionary<string,string>();
        string MeshHash(string asset){
            if(string.IsNullOrEmpty(asset)||!asset.StartsWith("library/",StringComparison.Ordinal))return null;
            if(!hashes.TryGetValue(asset,out string hash)){
                var file=Resources.Load<TextAsset>("Maritime/"+asset.Substring(8));
                using(var digest=System.Security.Cryptography.SHA256.Create())
                    hash=file==null?null:BitConverter.ToString(digest.ComputeHash(file.bytes)).Replace("-","").ToLowerInvariant();
                hashes[asset]=hash;
            }
            return hash;
        }
        readonly List<Label> sample=new List<Label>();
        readonly HashSet<string> history=new HashSet<string>();
        readonly HashSet<string> prior=new HashSet<string>();
        readonly int[] decisions={-1,-1,-1};
        readonly Dictionary<string,List<string>> shared=new Dictionary<string,List<string>>();
        int epoch=-1;

        internal SeaRecorder(string directory,SeaProfile scene,DynamicFleet fleet,MissionConfig config,UsvPlatform[] platforms)
        {
            this.fleet=fleet;this.scene=scene;this.config=config;this.platforms=platforms;
            id=Path.GetFileName(directory);directoryPath=directory;
            foreach(string k in new[]{"TargetAnnotations/instances","TargetAnnotations/associations","RoleTasks/execution",
                "RoleTasks/search","RoleTasks/recognition","RoleTasks/tracking","NavigationLogs/state",
                "InteractionLogs/peers","InteractionLogs/shared_visibility","InteractionLogs/traffic"}){
                string path=Path.Combine(directory,k+".jsonl");
                Directory.CreateDirectory(Path.GetDirectoryName(path));
                writers.Add(k,new StreamWriter(path));
            }
        }
        T Stamp<T>(T row,int index,string sensor,int frame,int tick,string utc) where T:Key
        {
            row.mission_id=id;row.scenario_id=scene.scenario;
            row.usv_id=index>=0?config.usvs[index].id:"SCENE";
            row.role_id=index>=0?config.usvs[index].role:"environment";
            row.sensor_id=sensor;row.frame_id=frame;row.simulation_tick=tick;row.timestamp_utc=utc;
            return row;
        }
        void Write(string key,Key entry)=>writers[key].WriteLine(JsonUtility.ToJson(entry));
        public void Decisions(int tick,string utc)
        {
            for(int i=0;i<3;i++){
                decisions[i]=tick;
                var agent=fleet.agents[i];
                var v=platforms[i].State;
                var risk=agent.risks.Find(r=>r.obstacle_id==agent.Last.most_dangerous);
                Write("NavigationLogs/state",Stamp(new Nav{position=v.position,velocity=v.velocity,waypoint=v.waypoint,
                    state=v.arrived?"arrived":"underway",avoidance=agent.Last.avoidance_action,
                    observed_risk=risk.risk_level},i,"navigation",tick+1,tick,utc));
                foreach(var contact in agent.tracks.Where(t=>t.peer))
                    Write("InteractionLogs/peers",Stamp(new Encounter{other_id=contact.obstacle_id,relation="peer_observed",
                        distance_m=Vector2.Distance(contact.estimated_position,MovingPose.Flat(v.position))},i,"ObstacleTracks",tick+1,tick,utc));
            }
        }
        public void Traffic(int tick,string utc)
        {
            for(int k=0;k<fleet.traffic.items.Length;k++){
                var o=fleet.traffic.items[k];
                var m=o.motion;
                bool halt=fleet.traffic.halted[k];
                if(tick%10!=0 && !halt && m.YieldTo==null)continue;
                Write("InteractionLogs/traffic",Stamp(new Transit{subject=o.object_id,route_index=m.RouteIndex,
                    behavior=halt?"interlock":m.YieldTo!=null?"yield":o.state.velocity.sqrMagnitude<.001f?"stopped":m.Mode,
                    yield_to=m.YieldTo,simulator_interlock=halt},-1,"traffic",tick+1,tick,utc));
            }
        }
        public void Annotate(int i,int frame,int tick,string utc,string target,InstanceVisibility.Result m,float distance,string quality,string path)
        {
            var o=fleet.traffic.items.Single(x=>x.object_id==target);
            var direction=platforms[i].RgbCamera.transform.position-o.body.position;
            var label=Stamp(new Label{target_id=target,instance_id=o.physical_instance_id,visual_class=o.type.appearance,
                simulator_type=o.type.obstacle_type,asset=o.type.visual_asset,mesh_hash=MeshHash(o.type.visual_asset),motion=o.motion.Mode,position=o.body.position,
                velocity=MovingPose.World(o.state.velocity),acceleration=MovingPose.World(o.state.acceleration),
                dimensions=new Vector3(o.type.width,o.type.height,o.type.length),heading_deg=o.state.heading,
                visible_pixels=m.pixels,projected_pixels=m.reference,target_visible=m.pixels>0,truncated=m.truncated,
                bbox_xyxy=m.pixels>0?m.bbox.Split(' ').Select(int.Parse).ToArray():Array.Empty<int>(),
                visible_ratio=m.Ratio,occlusion_ratio=m.reference>0?1-m.Ratio:-1,quality=quality,distance_m=distance,
                aspect_deg=Mathf.DeltaAngle(o.state.heading,Mathf.Atan2(direction.x,direction.z)*Mathf.Rad2Deg),
                mask_ref=m.reference>0?path:"",image_ref=$"{config.usvs[i].id}/RGB/frame_{frame:D6}.png"},i,"rgb",frame,tick,utc);
            var options=CapturePipeline.Current?.options;
            if(options!=null && options.waterAudit && options.portTask && !options.Baseline){
                const string stream="TargetAnnotations/visibility_audit";
                if(!writers.ContainsKey(stream))
                    writers.Add(stream,new StreamWriter(Path.Combine(directoryPath,stream+".jsonl")));
                bool good=m.waterPass && m.waterDisagreement==0 && m.reference>0;
                Write(stream,Stamp(new VisibilityAudit{
                    target_id=target,instance_id=label.instance_id,method=m.reference==0?"no_projection":
                        !m.waterPass?"water_unavailable":good?"target_water_scene":"non_nested",
                    edge_test=!m.truncated?"no_edge":!m.waterPass?"untested":m.outside?"confirmed_outside":"edge_only",
                    projected_pixels=m.reference,visible_pixels=m.pixels,water_reference_pixels=m.waterPass?m.waterReference:-1,
                    disagreement_pixels=m.waterDisagreement,water_loss_fraction=good?1f-(float)m.waterReference/m.reference:-1,
                    additional_occlusion=good && m.waterReference>0?1f-(float)m.pixels/m.waterReference:-1
                },i,"rgb",frame,tick,utc));
            }
            sample.Add(label);
            Write("TargetAnnotations/instances",label);
        }
        public void Frame(int i,int frame,int tick,string utc)
        {
            var boat=config.usvs[i]; var usv=boat.id;
            var role=scene.assignments.roles.Single(x=>x.id==boat.role);
            var agent=fleet.agents[i];
            var v=platforms[i].State;var r=scene.region;
            bool inside=Math.Abs(v.x-r.x)<=r.width*.5 && Math.Abs(v.z-r.y)<=r.height*.5;
            string task=role.action=="survey"?"search":role.action=="inspect"?"recognition":"tracking";
            int contacts=agent.tracks.Count(t=>!t.peer);
            // Execution is deliberately independent of image labels and simulator object identities.
            Write("RoleTasks/execution",Stamp(new RoleFrame{objective=role.objective,in_region=inside,
                contact_tick=decisions[i],contact_count=contacts,behavior=role.action,
                task_status=!inside?"outside_region":contacts>0?"collect_contact_context":"collect_background",
                image_ref=$"{usv}/RGB/frame_{frame:D6}.png"},i,"rgb",frame,tick,utc));
            var first=new List<string>();var continued=new List<string>();
            var lost=new List<string>();var again=new List<string>();var sectors=new HashSet<int>();
            if(epoch!=tick){shared.Clear();epoch=tick;}
            foreach(var l in sample){
                string k=usv+"/"+l.target_id;bool was=prior.Contains(k);
                string evt="absent";
                if(l.target_visible){
                    if(history.Add(k)){first.Add(l.target_id);evt="first";}
                    else if(was){continued.Add(l.target_id);evt="continuous";}
                    else {again.Add(l.target_id);evt="reacquisition";}
                    prior.Add(k);
                    sectors.Add((l.bbox_xyxy[0]+l.bbox_xyxy[2])*3/(2*boat.camera.width));
                    if(!shared.TryGetValue(l.target_id,out var observers))shared[l.target_id]=observers=new List<string>();
                    foreach(string peer in observers)Write("InteractionLogs/shared_visibility",Stamp(
                        new Encounter{other_id=peer,relation=l.target_id,distance_m=l.distance_m},i,"rgb",frame,tick,utc));
                    observers.Add(usv);
                }else if(prior.Remove(k)){lost.Add(l.target_id);evt="lost";}
                var a=Stamp(new Association{target_id=l.target_id,episode=evt,decision_tick=decisions[i]},i,"rgb",frame,tick,utc);
                foreach(var t in agent.tracks)if(!t.peer && t.obstacle_id==l.target_id && t.observation_tick<=decisions[i]){
                    a.track_id=t.obstacle_id;a.observed_tick=t.observation_tick;
                }
                Write("TargetAnnotations/associations",a);
            }
            var candidates=sample.Where(l=>l.visible_pixels>=role.minPixels);
            if(task=="recognition")candidates=candidates.Where(l=>!l.truncated && l.visible_ratio>=.5f)
                .OrderByDescending(l=>l.visible_pixels);
            if(task=="tracking")candidates=candidates.OrderByDescending(l=>continued.Contains(l.target_id)).ThenBy(l=>l.distance_m);
            var ids=candidates.Select(l=>l.target_id).ToArray();
            Write("RoleTasks/"+task,Stamp(new Evidence{task=task,in_region=inside,candidates=ids,
                focus_id=task=="search"?"":ids.FirstOrDefault(),occupied_sectors=sectors.Count,
                first_seen=first.ToArray(),continued=continued.ToArray(),lost=lost.ToArray(),reacquired=again.ToArray()},
                i,"rgb",frame,tick,utc));
            Extra?.Frame(i,frame,tick,utc,sample);
            sample.Clear();
        }
        internal void FlushCapture(){Extra?.Flush();foreach(var w in writers.Values)w.Flush();}
        public void Dispose(){Extra?.Dispose();foreach(var w in writers.Values)w.Dispose();}
    }
}
