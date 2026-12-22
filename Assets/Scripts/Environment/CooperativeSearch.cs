using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using UnityEngine;

namespace HmrUsv
{
    [Serializable]
    public class SearchSettings
    {
        public TrialSpec trial;
        public int seed, targetCount, minObstacles, maxObstacles;
        public float areaMeters, detectionRangeMeters;
    }

    internal sealed class CooperativeSearch : IDisposable
    {
        [Serializable]
        private class Item
        {
            public string id, kind;
            public Vector3 position;
            public float heading;
            [NonSerialized] public Transform body;
            [NonSerialized] public Renderer[] meshes;
            [NonSerialized] public Bounds bounds;
            [NonSerialized] public bool discovered;
        }

        [Serializable]
        private class Layout
        {
            public string task = "CooperativeSearch";
            public int seed;
            public float areaMeters;
            public List<Item> objects = new List<Item>();
        }

        private readonly Layout layout = new Layout();
        private readonly MaritimeView sceneView;
        private StreamWriter events, visibility;
        private readonly InstanceVisibility[] passes;
        private readonly string archive;
        internal Action<int,int,string,List<KeyValuePair<Vector2,string>>> Callback;

        public int Found => layout.objects.Count(i => i.discovered);
        public int Obstacles => layout.objects.Count(i => i.kind == "obstacle");
        public int Targets => layout.objects.Count - Obstacles;

        private readonly string scenarioId, missionId;
        public CooperativeSearch(MissionConfig config, UsvPlatform[] boats, string directory, Transform parent,string scenario,ScenarioBuilder world=null,bool denseHarbor=false)
        {
            archive=directory;
            passes=config.usvs.Select(b=>new InstanceVisibility(b.camera.width,b.camera.height)).ToArray();
            visibility=ResearchRecorder.Table(directory,"GroundTruth/visibility.csv","mission_id,scenario_id,observer_usv_id,camera_id,frame_id,timestamp_utc,simulation_tick,target_id,target_visible,bbox,visible_ratio,occlusion_ratio,truncated,visibility_quality,target_distance,visible_pixels,reference_pixels,mask");
            scenarioId=scenario; missionId=Path.GetFileName(directory);
            var settings = config.search;
            if (settings.areaMeters <= 20 || settings.targetCount < 0 || settings.minObstacles < 0 ||
                settings.maxObstacles < settings.minObstacles || settings.detectionRangeMeters <= 0)
                throw new InvalidDataException("Invalid cooperative search configuration");
            layout.seed = settings.seed == 0 ? Guid.NewGuid().GetHashCode() : settings.seed;
            layout.areaMeters = settings.areaMeters;
            var random = new System.Random(layout.seed);
            var source = boats[0].transform.Find("VRX WAM-V");
            if (source == null) throw new InvalidDataException("Missing VRX visual");
            if(world!=null){
                world.Archive(directory);
                sceneView=new MaritimeView(parent,source,scenario,denseHarbor);
                foreach(var obj in world.registry.objects){
                    Transform body=sceneView.Spawn(obj);
                    layout.objects.Add(new Item { id=obj.object_id,kind=obj.kind,body=body,position=obj.position,
                        heading=obj.heading,meshes=body.GetComponentsInChildren<Renderer>() });
                }
                foreach(var platform in boats){
                    var hull=platform.gameObject.AddComponent<BoxCollider>();
                    hull.size=new Vector3(2.6f,1.5f,5.2f);
                    hull.center=Vector3.up*.65f;
                }
            }else BuildLegacy();

            void BuildLegacy(){
            int obstacles = random.Next(settings.minObstacles, settings.maxObstacles + 1);
            float half = settings.areaMeters / 2;
            for (int i = 0; i < settings.targetCount + obstacles; i++)
            {
                bool target = i < settings.targetCount;
                Vector3 position = Vector3.zero;
                for (int attempt = 0; ; attempt++)
                {
                    if (attempt > 1000) throw new InvalidDataException("Cannot place search objects");
                    float a = (float)random.NextDouble(), b = (float)random.NextDouble();
                    position = new Vector3((2*a-1)*(half-5), -0.06f, (2*b-1)*(half-5));
                    if (config.usvs.All(boat => Mathf.Abs(boat.start.x-position.x) > 8) &&
                        layout.objects.All(other => Vector3.Distance(other.position, position) > 9)) break;
                }
                var item = new Item { kind = target ? "target" : "obstacle",
                    id = target ? $"Target_{i+1:00}" : $"Obstacle_{i-settings.targetCount+1:00}",
                    position = position, heading = (float)random.NextDouble()*360 };
                var model = UnityEngine.Object.Instantiate(source, position, Quaternion.Euler(0,item.heading,0),parent);
                model.name = item.id;
                var renderers = model.GetComponentsInChildren<Renderer>();
                item.body=model; item.meshes=renderers;
                var color = new MaterialPropertyBlock();
                color.SetColor("_Color",random.Next(2)==0 ? new Color(1f,.40f,.09f) : new Color(.35f,.59f,.70f));
                item.bounds = renderers[0].bounds;
                foreach (var renderer in renderers)
                {
                    renderer.SetPropertyBlock(color);
                    item.bounds.Encapsulate(renderer.bounds);
                }
                var specs=target?settings.trial?.targets:settings.trial?.obstacles;
                int index=target?i:i-settings.targetCount;
                if(specs!=null && index<specs.Length){
                    model.gameObject.AddComponent<SceneMotion>().Setup(specs[index]);
                    if(!target && settings.trial.requestedOcclusionRatio>0){
                        float strength=Mathf.Clamp01(settings.trial.requestedOcclusionRatio);
                        model.localScale=Vector3.Scale(model.localScale,new Vector3(1,1+12*strength,1+strength));
                    }
                    item.position=model.position;item.heading=model.eulerAngles.y;
                }
                layout.objects.Add(item);
            }
            }
            File.WriteAllText(Path.Combine(directory,"search_layout.json"),JsonUtility.ToJson(layout,true));
            events = new StreamWriter(Path.Combine(directory,"search_observations.csv"));
            events.WriteLine("timestamp_utc,simulation_tick,usv_id,frame_id,target_id,range_m,image_u,image_v,first_discovery,mission_id,scenario_id,sensor_id");
        }

        internal void InstallDecks(SeaProfile scene,ScenarioBuilder world,DynamicObstacle[] items)
            =>BridgeDecks.Install(scene,world,sceneView,items);
        SeaRecorder sea;
        internal void BindTraffic(DynamicObstacle[] items,SeaRecorder sink,string collection="MaritimeV1"){
            sea=sink;
            foreach(var o in items)layout.objects.Add(new Item{id=o.object_id,kind="target",body=o.body,
                meshes=o.body.GetComponentsInChildren<Renderer>(),position=o.body.position,heading=o.state.heading});
            layout.task=collection;
            File.WriteAllText(Path.Combine(archive,"search_layout.json"),JsonUtility.ToJson(layout,true));
        }

        public void Step(float seconds){
            foreach(var item in layout.objects)if(item.body.TryGetComponent<SceneMotion>(out var motion))motion.Step(seconds);
        }
        public void Observe(MissionConfig config, UsvPlatform[] platforms, int tick, string utc)
        {
            for (int i=0;i<platforms.Length;i++)
            {
                int interval = config.simulationHz / config.usvs[i].camera.hz;
                if (tick % interval != 0) continue;
                Camera camera = platforms[i].RgbCamera;
                PortDisplay.Reset(i);
                var detections = new List<KeyValuePair<Vector2,string>>();
                int frame=tick/interval+1;
                foreach (var target in layout.objects)
                {
                    if (target.kind != "target") continue;
                    string boat=config.usvs[i].id;
                    string path=$"GroundTruth/Masks/{boat}/{frame:D6}_{target.id}.png";
                    long timer=CapturePipeline.Now;
                    var measured=passes[i].Measure(camera,target.meshes,Path.Combine(archive,path));
                    if(CapturePipeline.Current!=null)CapturePipeline.Current.maskMs+=CapturePipeline.Ms(timer);
                    PortDisplay.Mark(i,measured,Path.Combine(archive,path));
                    Vector3 center=target.meshes[0].bounds.center;
                    Vector3 uv=camera.WorldToViewportPoint(center);
                    float range=Vector3.Distance(center,camera.transform.position);
                    bool seen=measured.pixels>0;
                    string quality=measured.reference==0?"no_projected_pixels":seen?"instance_pixels":"fully_occluded";
                    string occlusion=measured.reference==0?"":(1-measured.Ratio).ToString("R",System.Globalization.CultureInfo.InvariantCulture);
                    visibility.WriteLine(FormattableString.Invariant($"{missionId},{scenarioId},{boat},rgb,{frame},{utc},{tick},{target.id},{(seen?1:0)},{measured.bbox},{measured.Ratio:R},{occlusion},{(measured.truncated?1:0)},{quality},{range:R},{measured.pixels},{measured.reference},{(measured.reference>0?path:"")}"));
                    sea?.Annotate(i,frame,tick,utc,target.id,measured,range,quality,path);
                    if(seen && Callback!=null)
                        detections.Add(new KeyValuePair<Vector2,string>(new Vector2(measured.centerU,measured.centerV),target.id));
                    if(!seen || range>config.search.detectionRangeMeters) continue;
                    events.WriteLine(FormattableString.Invariant(
                        $"{utc},{tick},{config.usvs[i].id},{tick/interval+1},{target.id},{range:F3},{uv.x:F6},{1-uv.y:F6},{(target.discovered?0:1)},{missionId},{scenarioId},rgb"));
                    target.discovered = true;
                }
                sea?.Frame(i,frame,tick,utc);
                Callback?.Invoke(i,frame,utc,detections);
            }
        }

        internal void FlushCapture(){events.Flush();visibility.Flush();}
        public void Dispose(){events?.Dispose();visibility?.Dispose();foreach(var pass in passes)pass.Dispose();sceneView?.Dispose();}
    }
}
