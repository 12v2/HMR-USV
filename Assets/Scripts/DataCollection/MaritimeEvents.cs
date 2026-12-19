using System;
using System.IO;
using System.Linq;
using System.Collections.Generic;
using UnityEngine;
namespace HmrUsv
{
    // Evaluation-only sidecar. No state or commands are returned to any controller or camera.
    internal sealed class MaritimeEvents: IDisposable
    {
        [Serializable] class Stamp {
            public string mission_id,scenario_id,usv_id,role_id,sensor_id,timestamp_utc,target_id,physical_instance_id;
            public string source="scene_annotation_only",truth_ref="DynamicObstacleGroundTruth/records.jsonl";
            public int simulation_tick,frame_id;
        }
        [Serializable] class Visual:Stamp {
            public string image_ref,mask_ref,visual_class,behavior,appearance_event,distance_band;
            public string calibration_ref="GroundTruth/cameras.csv",label_ref="TargetAnnotations/instances.jsonl";
            public float distance_m,view_deg,occlusion,heading_deg,speed_mps,acceleration_mps2,yaw_rate;
            public int visible_pixels,projected_pixels,prior_visible_tick=-1,missed_frames,similar_visible;
            public bool truncated,clear,visible,was_occluded;
        }
        [Serializable] class Bundle:Stamp {
            public Visual[] observations;
            public int search_tick,identification_tick,tracking_tick;
            public float maximum_aspect_difference;
            public string stage;
        }
        [Serializable] class Activity:Stamp {
            public string behavior,berth_id,mode,other_id;
            public int leg,circuit;
            public float speed_mps,yaw_rate,acceleration_mps2,separation_m;
            public bool interlock;
        }
        [Serializable] class Sector:Stamp {
            public string image_ref;
            public int new_cells,covered_cells,cells,discovered_at_once;
            public string[] first_seen,far_visible;
            public float camera_yaw_deg;
        }
        [Serializable] class Description:Stamp {
            public string title,channel,weather,shoreline,preset,revision;
            public int obstacles,traffic,seed,requested_seconds;
            public float visibility,wave_weight,cell_m,sweep_degrees;
        }
        sealed class Continuity { public int last=-1,missed;public bool blocked,inShadow; }
        sealed class Sequence { public int search=-1,recognition=-1,tracking=-1; }
        readonly Dictionary<string,StreamWriter> files=new Dictionary<string,StreamWriter>();
        readonly Dictionary<string,Continuity> tracks=new Dictionary<string,Continuity>();
        readonly Dictionary<string,Sequence> stages=new Dictionary<string,Sequence>();
        readonly Dictionary<string,List<Visual>> views=new Dictionary<string,List<Visual>>();
        readonly Dictionary<string,float> relative=new Dictionary<string,float>();
        readonly Dictionary<string,string> interactions=new Dictionary<string,string>();
        readonly Dictionary<string,DynamicObstacle> actors;
        readonly HashSet<int> cells=new HashSet<int>();
        readonly MissionConfig cfg; readonly DynamicFleet fleet;
        readonly UsvPlatform[] boats; readonly CapturePlan plan;
        readonly string dir,mission,scenario;
        readonly SeaRegion region;
        int epoch=-1,part=-1;
        readonly string[] dirs={"MultiViewCorrespondence","LongTermTracking","MultiObjectInteraction",
            "OcclusionEvents","ReappearanceEvents","DockingEvents","VesselBehavior","SceneComplexityMetadata",
            "RoleTasks/SearchCoverage","RoleTasks/Identification","RoleTasks/Sequence"};
        public MaritimeEvents(string folder,DynamicFleet traffic,MissionConfig m,UsvPlatform[] platforms,SeaProfile profile,CapturePlan p,ScenarioBuilder world){
            dir=folder;mission=Path.GetFileName(folder);cfg=m;fleet=traffic;boats=platforms;plan=p;
            region=profile.region;scenario=profile.scenario;
            actors=traffic.traffic.items.ToDictionary(a=>a.object_id);
            foreach(var id in actors.Keys){views.Add(id,new List<Visual>());stages.Add(id,new Sequence());}
            info=new Description{title=profile.title,channel=profile.channel,shoreline=profile.shoreline,revision=profile.revision,
                seed=world.profile.seed,obstacles=world.registry.objects.Count,traffic=actors.Count,visibility=world.profile.visibilityMeters,
                wave_weight=world.profile.waveWeight,weather=world.profile.weather,preset=plan.selected.name,
                requested_seconds=plan.selected.seconds,cell_m=p.cellMeters,sweep_degrees=p.surveyYaw};
        }
        readonly Description info;
        void Rotate(int tick){
            int k=tick/(plan.segmentSeconds*50);
            if(part==k)return;
            Dispose();part=k;
            foreach(var name in dirs){
                var basePath=Directory.CreateDirectory(Path.Combine(dir,name)).FullName;
                files[name]=new StreamWriter(new FileStream(Path.Combine(basePath,$"part_{k+1:D5}.jsonl"),
                    FileMode.CreateNew,FileAccess.Write,FileShare.Read));
            }
        }
        T Key<T>(T row,int index,string sensor,int frame,int tick,string utc,string target) where T:Stamp{
            row.mission_id=mission;row.scenario_id=scenario;row.usv_id=index<0?"SCENE":cfg.usvs[index].id;
            row.role_id=index<0?"environment":cfg.usvs[index].role;
            row.sensor_id=sensor;row.frame_id=frame;row.simulation_tick=tick;row.timestamp_utc=utc;row.target_id=target;
            if(!string.IsNullOrEmpty(target))row.physical_instance_id=actors[target].physical_instance_id;
            return row;
        }
        void Emit(string name,Stamp data)=>files[name].WriteLine(JsonUtility.ToJson(data));
        public void Step(int tick,string utc){
            Rotate(tick);
            if(tick==0)Emit("SceneComplexityMetadata",Key(info,-1,"scene",1,0,utc,null));
            var all=fleet.traffic.items;
            for(int i=0;i<all.Length;i++){
                var a=all[i];var s=a.state;var m=a.motion;
                if(tick%10==0 || m.BerthEvent!=null){
                    bool locked=fleet.traffic.halted[i];
                    float accel=Vector2.Dot(s.velocity.normalized,s.acceleration);
                    string motion=locked?"simulator_stop":m.AtBerth?"moored":m.YieldTo!=null?"yield":
                        s.velocity.magnitude<.04f?"stationary":Math.Abs(s.angular_velocity)>1?"turning":
                        accel>.12f?"accelerating":accel<-.12f?"decelerating":"cruise";
                    var entry=Key(new Activity{behavior=motion,mode=m.Mode,leg=m.RouteIndex,circuit=m.Circuit,
                        speed_mps=s.velocity.magnitude,yaw_rate=s.angular_velocity,acceleration_mps2=accel,
                        berth_id=m.Berth,other_id=m.YieldTo,interlock=locked},-1,"traffic",tick+1,tick,utc,a.object_id);
                    Emit("VesselBehavior",entry);
                    if(m.BerthEvent!=null && !locked){entry.behavior=m.BerthEvent;Emit("DockingEvents",entry);}
                }
                if(tick%10!=0)continue;
                for(int j=0;j<i;j++){
                    var b=all[j];var v=b.state;var d=s.position-v.position;
                    string pair=a.object_id+"/"+b.object_id;
                    float angle=Vector2.Angle(s.velocity,v.velocity);
                    float proj=Vector2.Dot(d,v.velocity.normalized);
                    string relation="";
                    if(d.magnitude<60 && s.velocity.magnitude>.25f && v.velocity.magnitude>.25f){
                        if(angle>30 && angle<150 && Vector2.Dot(d,s.velocity-v.velocity)<0)relation="crossing_approach";
                        else if(angle<20 && Math.Abs(s.velocity.magnitude-v.velocity.magnitude)>.5f){
                            relation="parallel";
                            if(relative.TryGetValue(pair,out float prev) && prev*proj<0)relation="overtake_order_change";
                        }else if(angle>155 && Vector2.Dot(d,s.velocity-v.velocity)<0)relation="opposing_approach";
                    }
                    if(relation=="parallel" || relation=="overtake_order_change")relative[pair]=proj;
                    else relative.Remove(pair);
                    if(relation!="" && (!interactions.TryGetValue(pair,out string old)||old!=relation))
                        Emit("MultiObjectInteraction",Key(new Activity{behavior=relation,other_id=b.object_id,
                            separation_m=d.magnitude},-1,"traffic",tick+1,tick,utc,a.object_id));
                    interactions[pair]=relation;
                }
            }
        }
        public void Frame(int i,int frame,int tick,string utc,List<SeaRecorder.Label> labels){
            if(epoch!=tick){foreach(var v in views.Values)v.Clear();epoch=tick;}
            var b=cfg.usvs[i];var role=b.role;var first=new List<string>();
            foreach(var l in labels){
                var id=l.target_id;var target=actors[id];var state=target.state;
                var seq=stages[id];
                string tracker=b.id+"/"+id;
                if(!tracks.TryGetValue(tracker,out var memory))tracks[tracker]=memory=new Continuity();
                bool seen=l.target_visible,shadow=l.projected_pixels>0 && !seen;
                var row=Key(new Visual{image_ref=l.image_ref,mask_ref=l.mask_ref,visual_class=l.visual_class,behavior=target.motion.Mode,
                    distance_m=l.distance_m,view_deg=l.aspect_deg,visible_pixels=l.visible_pixels,projected_pixels=l.projected_pixels,
                    occlusion=l.occlusion_ratio,visible=seen,truncated=l.truncated,heading_deg=state.heading,speed_mps=state.velocity.magnitude,
                    acceleration_mps2=Vector2.Dot(state.velocity.normalized,state.acceleration),yaw_rate=state.angular_velocity,
                    prior_visible_tick=memory.last,missed_frames=memory.missed,was_occluded=memory.blocked,
                    distance_band=l.distance_m>=plan.rangeThreshold?"far":l.distance_m<40?"near":"middle",
                    clear=seen && !l.truncated && l.visible_pixels>=100 && l.visible_ratio>=.8f,
                    similar_visible=labels.Count(other=>other.target_id!=id && other.target_visible && other.visual_class==l.visual_class),
                    appearance_event=seen?(memory.last<0?"first":memory.missed==0?"continuous":"reappearance"):
                        shadow?"fully_occluded":memory.last<0?"absent":"unobserved"},i,"rgb",frame,tick,utc,id);
                if(shadow && !memory.inShadow)Emit("OcclusionEvents",row);
                if(seen && memory.last>=0 && memory.missed>0)Emit("ReappearanceEvents",row);
                if(seen){
                    if(memory.last<0)first.Add(id);
                    memory.last=tick;memory.missed=0;memory.blocked=false;views[id].Add(row);
                }else if(memory.last>=0){memory.missed++;memory.blocked|=shadow;}
                memory.inShadow=shadow;
                if(role=="environment_search" && seen && seq.search<0)seq.search=tick;
                if(role=="target_recognition" && seen){
                    Emit("RoleTasks/Identification",row);
                    if(row.clear && seq.search>=0 && tick>seq.search && seq.recognition<0)seq.recognition=tick;
                }
                if(role=="target_tracking"){
                    Emit("LongTermTracking",row);
                    if(seen && seq.recognition>=0 && row.prior_visible_tick>=seq.recognition && tick>seq.recognition &&
                       row.missed_frames==0 && seq.tracking<0){
                        seq.tracking=tick;
                        Emit("RoleTasks/Sequence",Key(new Bundle{stage="search_clear_continuity",search_tick=seq.search,
                            identification_tick=seq.recognition,tracking_tick=tick},i,"rgb",frame,tick,utc,id));
                    }
                }
            }
            if(role=="environment_search"){
                int before=cells.Count;var cam=boats[i].RgbCamera;
                int nx=Mathf.CeilToInt(region.width/plan.cellMeters),nz=Mathf.CeilToInt(region.height/plan.cellMeters);
                for(int x=0;x<nx;x++)for(int z=0;z<nz;z++){
                    var p=new Vector3(region.x+((x+.5f)/nx-.5f)*region.width,0,region.y+((z+.5f)/nz-.5f)*region.height);
                    var q=cam.WorldToViewportPoint(p);
                    if(q.z>cam.nearClipPlane && q.z<cam.farClipPlane && q.x>=0 && q.x<=1 && q.y>=0 && q.y<=1)cells.Add(x*nz+z);
                }
                Emit("RoleTasks/SearchCoverage",Key(new Sector{image_ref=labels[0].image_ref,new_cells=cells.Count-before,
                    covered_cells=cells.Count,cells=nx*nz,camera_yaw_deg=cam.transform.eulerAngles.y,first_seen=first.ToArray(),
                    discovered_at_once=first.Count,far_visible=labels.Where(x=>x.target_visible && x.distance_m>=plan.rangeThreshold)
                        .Select(x=>x.target_id).ToArray()},i,"rgb",frame,tick,utc,null));
            }
        }
        public void EndViews(int tick,string utc){
            if(epoch!=tick)return;
            foreach(var p in views){
                var a=p.Value;if(a.Count<2)continue;
                float angle=0;
                for(int i=1;i<a.Count;i++)for(int j=0;j<i;j++)
                    angle=Mathf.Max(angle,Math.Abs(Mathf.DeltaAngle(a[i].view_deg,a[j].view_deg)));
                Emit("MultiViewCorrespondence",Key(new Bundle{observations=a.ToArray(),maximum_aspect_difference=angle,
                    stage=a.Count==3 && angle>=plan.viewBaseline?"three_distinct_views":"shared",
                    search_tick=-1,identification_tick=-1,tracking_tick=-1},-1,"multiview",tick+1,tick,utc,p.Key));
            }
        }
        public void Flush(){foreach(var w in files.Values)w.Flush();}
        public void Dispose(){foreach(var w in files.Values)w.Dispose();files.Clear();}
    }
}
