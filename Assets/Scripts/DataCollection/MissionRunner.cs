using System;
using System.IO;
using System.Linq;
using UnityEngine;

namespace HmrUsv
{
    public sealed class MissionRunner : MonoBehaviour
    {
        [SerializeField] private UsvPlatform[] platforms;
        [SerializeField] private Camera overviewCamera;
        private MissionConfig config;
        private MotionProfiles motion;
        private UsvMotionController[] controllers;
        private NavigationLog[] navigation;
        private PlannerSettings planning;
        private PlannerMission planner;
        private DynamicFleet fleet;
        private DynamicLog dynamicLog;
        private string dynamicId;
        private SeaRecorder seaLog;
        private CapturePlan plan12;
        private RoleChannel channel;
        private PortOptions view;
        private CapturePipeline pipe;
        private PortDisplay display;
        bool port;
        bool Quad=>view!=null && (view.Baseline||display?.view==4);
        public bool Ended=>!active && (Completed||Interrupted||!string.IsNullOrEmpty(Error));
        private SegmentJournal journal;
        public bool Interrupted {get;private set;}
        void FlushCollection(){
            if(CapturePipeline.Current!=null)pipe?.Pump(true);
            foreach(var boat in logs)boat.FlushCapture();
            foreach(var nav in navigation)nav.FlushCapture();
            dynamicLog.FlushCapture();seaLog.FlushCapture();recorder.FlushCapture();
            search.FlushCapture();overviewIndex.Flush();
        }
        private SeaProfile sea;
        private RevisionSettings revision;
        private float previousScale;
        private bool demoFrameLimit;
        private int previousFrameRate;
        private void RestoreDemoDisplay()
        {
            if (!demoFrameLimit) return;
            demoFrameLimit = false;
            Application.targetFrameRate = previousFrameRate;
        }
        private readonly string[] routeNotes=new string[3];
        private string Phase => !string.IsNullOrEmpty(dynamicId)?"P2d":planning!=null?"P2c":motion==null?"P1":motion.version==2?"P2b":"P2a";
        private ObjectRegistry motionMap;
        private MotionState[] previousStates, candidates;
        private BoatLog[] logs;
        private CooperativeSearch search;
        private HandoffTrial trial;
        private ResearchSettings research;
        private ResearchRecorder recorder;
        private RgbCapture overview;
        private StreamWriter overviewIndex;
        private int overviewFrames;
        private Rect[] previewRects;

        private void FrameFleet()
        {
            Bounds bounds = new Bounds(platforms[0].transform.position, Vector3.zero);
            foreach (var boat in platforms) bounds.Encapsulate(boat.transform.position);
            float aspect = (float)Math.Max(1, Screen.width) / Math.Max(1, Screen.height) / (Quad?2f/3f:1f);
            if (config.search != null) bounds = new Bounds(Vector3.zero, new Vector3(config.search.areaMeters, 1, config.search.areaMeters));
            float recordingAspect = (float)config.overviewWidth / config.overviewHeight;
            float halfHeight = Mathf.Max(bounds.extents.z + 4, (bounds.extents.x + 4) / Mathf.Min(aspect, recordingAspect));
            float altitude = halfHeight / Mathf.Tan(overviewCamera.fieldOfView * 0.5f * Mathf.Deg2Rad) + 2;
            overviewCamera.transform.SetPositionAndRotation(bounds.center + Vector3.up * altitude, Quaternion.Euler(90, 0, 0));
            overviewCamera.rect = Quad?new Rect(0, 1f / 3, 1, 2f / 3):new Rect(0,0,1,1);
            overviewCamera.aspect = aspect;
        }

        private void LayoutViews()
        {
            FrameFleet();
            for (int i = 0; i < platforms.Length; i++)
            {
                Camera camera = platforms[i].RgbCamera;
                float aspect = (float)config.usvs[i].camera.width / config.usvs[i].camera.height;
                float screenAspect = (float)Math.Max(1, Screen.width) / Math.Max(1, Screen.height);
                float w = Mathf.Min(1, aspect / screenAspect) / 3;
                float h = Mathf.Min(1, screenAspect / aspect) / 3;
                previewRects[i] = new Rect((i + 0.5f) / 3 - w / 2, (1f / 3 - h) / 2, w, h);
                camera.rect = previewRects[i];
                camera.aspect = aspect;
                camera.depth = overviewCamera.depth + 1 + i;
                bool single=view!=null && view.mode=="Debug" && display?.view==i+1;
                if(single)camera.rect=previewRects[i]=new Rect(.5f-w*1.5f,.5f-h*1.5f,3*w,3*h);
                camera.enabled = Quad||single;
            }
        }

        private void LateUpdate()
        {
            if (previewRects != null) LayoutViews();
            if(active && tick>0){
                try{pipe?.Pump(false);pipe?.Display();}catch(Exception e){Fail(e);return;}
            }
            if(active && dynamicLog!=null && tick>0)dynamicLog.Rendered(tick-1,Timestamp(tick-1));
        }

        private void OnGUI()
        {
            if (previewRects == null) return;
            if(display!=null&&!view.Baseline){
                display.Draw(overviewCamera,platforms,config,fleet,channel,pipe,tick,previewRects,sea);
                return;
            }
            bool p1=!string.IsNullOrEmpty(config.scenarioProfile);
            GUI.Box(new Rect(6, 6, p1?300:140, 24), p1?
                $"{Phase} {config.scenarioProfile}    |    Seed {config.search.seed}    |    {search.Found} / {search.Targets} found":"Fleet overview");
            for (int i = 0; i < platforms.Length; i++)
            {
                Rect rect = previewRects[i];
                if(p1){
                    var point=overviewCamera.WorldToScreenPoint(platforms[i].transform.position);
                    GUI.Box(new Rect(point.x-13,Screen.height-point.y-24,26,20),(i+1).ToString("00"));
                }
                string title=config.usvs[i].id;
                if(fleet!=null){
                    var a=fleet.agents[i];
                    var risk=a.risks.Find(v=>v.obstacle_id==a.Last.most_dangerous);
                    GUI.Box(new Rect(6,36+i*56,380,52),
                        $"{dynamicId}  {title}   {risk.risk_level} {risk.obstacle_id}   {a.Last.avoidance_action}\n"+
                        $"CPA {risk.cpa_distance:F1} m   TCPA {risk.tcpa:F1} s    A* #{a.Last.path_version} {routeNotes[i]}");
                }
                if(motion!=null)title+=$"   {motion.boats[i].mode}   {platforms[i].HeadingDeg:F0}°";
                if(navigation!=null){
                    var s=platforms[i].State;
                    int total=fleet==null?motion.boats[i].waypoints.Length:fleet.agents[i].Profile.waypoints.Length;
                    title+=s.arrived?"  Done":$"  {s.waypoint}/{total}";
                }
                GUI.Box(new Rect(rect.x * Screen.width + 5, (1 - rect.yMax) * Screen.height + 5, motion==null?80:212, 24), title);
            }
        }
        private float previousFixedDeltaTime;
        private bool previousRunInBackground;
        private DateTime epoch;
        private int tick, warmupTicks, totalTicks, overviewTick;
        private bool active, overviewSaved;
        private string missionId;
        public string MissionDirectory { get; private set; }
        public string Error { get; private set; }
        public bool Completed { get; private set; }

        [Serializable]
        private sealed class Report
        {
            public string missionId, scene, unityVersion, status, epochUtc, finishedUtc, overviewPath, overviewTimestampUtc;
            public string clock = "UTC at the first simulation tick plus elapsed simulation time";
            public string gpsSource = "SIM_GPS: Unity east/north/up local position converted to WGS84 geodetic coordinates";
            public string imuSource = "SIM_IMU: trajectory-derived body-frame inertial quantities with configurable Gaussian noise";
            public int targets, discovered, obstacles;
            public int simulationHz, overviewFrames, overviewHz;
            public double elapsedSeconds;
            public string error, latestPublicationError;
            public BoatCounts[] usvs;
        }

        public void Bind(UsvPlatform[] boats, Camera overviewView)
        {
            platforms = boats;
            overviewCamera = overviewView;
        }

        private void Start()
        {
            previousFixedDeltaTime = Time.fixedDeltaTime;
            previousScale=Time.timeScale;
            previousRunInBackground = Application.runInBackground;
            try
            {
                string profile = MissionConfig.RelativePath;
#if UNITY_EDITOR
                if (!Application.isBatchMode)
                    profile = Path.Combine("Configs",UnityEditor.EditorPrefs.GetString("HMR-USV.profile."+Application.dataPath,"mission")+".json");
#endif
                string scenarioKey = "";
#if UNITY_EDITOR
                if(UnityEditor.SessionState.GetBool("HMR14.port",false))profile="Configs/Sea12_S02_survey.json";
#endif
                dynamicId=ResearchRecorder.Argument("-hmrDynamic",
                    Path.GetFileName(profile).StartsWith("P2d_",StringComparison.Ordinal)?
                    Path.GetFileNameWithoutExtension(profile).Substring(4):"");
                string mode=ResearchRecorder.Argument("-hmrSafety","");
                string sensorMode=ResearchRecorder.Argument("-hmrObservations","Ideal");
                if(Path.GetFileName(profile).StartsWith("P2dr_",StringComparison.Ordinal)){
                    var fields=Path.GetFileNameWithoutExtension(profile).Split('_');
                    dynamicId=fields[1];mode=fields[2];sensorMode=fields[3];
                }
                string seaCode=ResearchRecorder.Argument("-hmrSea",Path.GetFileName(profile).StartsWith("Sea_",StringComparison.Ordinal)?
                    Path.GetFileNameWithoutExtension(profile).Substring(4):"");
                var selection=Path.GetFileNameWithoutExtension(profile).Split('_');
                string code12=ResearchRecorder.Argument("-hmrV12",selection.Length==3 && selection[0]=="Sea12"?selection[1]:"");
                bool extended=code12.Length>0;
                string phaseName=extended?"MaritimeV12":"MaritimeV1";
                if(extended)seaCode=code12;
                if(seaCode.Length>0){dynamicId="Sea_"+seaCode;mode="Oracle";sensorMode="Ideal";}
                if(dynamicId.Length>0)profile=MissionConfig.RelativePath;
                bool demo=Path.GetFileNameWithoutExtension(profile)=="P2a_S01";
                if(demo){scenarioKey="S01";profile=MissionConfig.RelativePath;}
                string selectedNavigation=null;
                if(Path.GetFileName(profile).StartsWith("P2c_",StringComparison.Ordinal)){
                    scenarioKey=Path.GetFileNameWithoutExtension(profile).Substring(4);
                    selectedNavigation="planner_"+scenarioKey+".json";
                    profile=MissionConfig.RelativePath;
                }
                if(Path.GetFileName(profile).StartsWith("P2b_",StringComparison.Ordinal)){
                    scenarioKey=Path.GetFileNameWithoutExtension(profile).Substring(4);
                    selectedNavigation="navigation_"+scenarioKey+".json";
                    profile=MissionConfig.RelativePath;
                }
                if(Path.GetFileName(profile).StartsWith("P1_",StringComparison.Ordinal)){
                    scenarioKey=Path.GetFileNameWithoutExtension(profile).Substring(3);
                    profile=MissionConfig.RelativePath;
                }
                string root=Path.GetFullPath(Path.Combine(Application.dataPath,".."));
                string json = File.ReadAllText(ResearchRecorder.Argument("-hmrMission",Path.Combine(root,profile)));
                config = MissionConfig.Parse(json);
                view=PortOptions.Load(root);
                if (view.mode == "Demo")
                {
                    previousFrameRate = Application.targetFrameRate;
                    demoFrameLimit = true;
                    Application.targetFrameRate = previousFrameRate > 0 ? Math.Min(60, previousFrameRate) : 60;
                }
                port=extended&&view.portTask&&view.AllowsScenario(seaCode);
                if(port && view.activeObservation && view.mode=="Collection")
                    view.visual=VisualProfile.Load(root,seaCode);
                var e2=E2Profile.Load(root,seaCode,view.visual);
                var capturePlan=RoleCapturePlan.Load(root,e2!=null && port);
                var e1=E1Profile.Load(root,seaCode,view.visual,e2!=null);
                var storage = StoragePaths.Load();
                config.collectionRoot = storage.Collection(config.collectionRoot);
                if(seaCode.Length>0){
                    sea=SeaProfile.Load(root,seaCode,config,extended);
                    if(extended)plan12=CapturePlan.Apply(sea,config,ResearchRecorder.Argument("-hmrWindow",
                        selection.Length==3 && selection[0]=="Sea12"?selection[2]:"survey"));
                    if(plan12?.duration!=null && plan12.duration.timeout_policy!="complete_window" && !port)
                        throw new InvalidDataException("Event-driven duration requires enabled Role14 tasks");
                    if(extended)channel=new RoleChannel(root,config,plan12);
                    config=MissionConfig.Parse(config.ToReplayJson());
                }
                scenarioKey=ResearchRecorder.Argument("-hmrScenario",string.IsNullOrEmpty(scenarioKey)?config.scenarioProfile:scenarioKey);
                string motionPath=ResearchRecorder.Argument("-hmrMotion",demo?"motion_profiles.json":selectedNavigation??config.motionProfile);
                string plannerPath=ResearchRecorder.Argument("-hmrPlanner",
                    Path.GetFileName(motionPath??"").StartsWith("planner_",StringComparison.Ordinal)?motionPath:null);
                string plannerJson=null;
                DynamicConfig trafficConfig=null;
                TrafficScene encounter=null;
                int variant=0;
                string trafficJson=null;
                if(dynamicId.Length>0){
                    if(mode.Length>0)revision=RevisionSettings.Load(root,mode,sensorMode);
                    trafficJson=File.ReadAllText(sea==null?Path.Combine(root,"Configs","dynamic_traffic.json"):Path.Combine(sea.root,"Traffic",seaCode+".json"));
                    MaritimeLibrary library=null;
                    if(port)trafficJson=view.Routes(trafficJson);
                    if(e1!=null)trafficJson=e1.Traffic(trafficJson);
                    if(e2!=null)trafficJson=e2.Traffic(trafficJson);
                    if(extended)trafficJson=MaritimeLibrary.Bind(sea,trafficJson,out library);
                    trafficConfig=DynamicConfig.Parse(trafficJson);
                    library?.SetVisualSizes(trafficConfig);
                    if(e1!=null){
                        e1.Bind(trafficConfig);
                        if(e2!=null)E1Profile.BindCatalog(trafficConfig,e2.assets);
                        trafficJson=JsonUtility.ToJson(trafficConfig,true);
                    }
                    encounter=trafficConfig.scenarios.Single(v=>v.id==dynamicId);
                    variant=int.Parse(ResearchRecorder.Argument("-hmrVariant","0"));
                    if(variant<0 || variant>2)throw new InvalidDataException("P2d variant 0..2");
                    if(sea!=null && encounter.map!=seaCode)throw new InvalidDataException("Wrong traffic chart");
                    plannerPath=sea!=null?"planner_S01.json":"planner_"+encounter.map+".json";
                    scenarioKey=encounter.map;
                }
                if(!string.IsNullOrEmpty(plannerPath)){
                    plannerJson=File.ReadAllText(Path.Combine(root,"Configs",plannerPath));
                    planning=PlannerSettings.Parse(plannerJson);
                    motionPath="navigation_"+planning.scenario+".json";
                    if(sea!=null){
                        planning.scenario=seaCode;
                        planning.chartFixtures=Array.Empty<ScenarioPiece>();
                        foreach(var boat in planning.boats)boat.goal=sea.boats.Single(x=>x.id==boat.id).goal;
                        if(port){
                            var patrol=planning.boats.Single(x=>x.id==config.usvs.Single(b=>b.role=="environment_search").id);
                            patrol.goal.x+=-4f+(float)new System.Random(view.missionSeed).NextDouble();
                            sea.sunAzimuth+=(float)new System.Random(view.environmentSeed).NextDouble()*8-4;
                        }
                        plannerJson=JsonUtility.ToJson(planning,true);
                    }
                }
                string motionJson=null;
                if(!string.IsNullOrEmpty(motionPath)){
                    motionJson=File.ReadAllText(Path.Combine(root,"Configs",motionPath));
                    motion=MotionProfiles.Parse(motionJson,config);
                    if(sea!=null){motion.scenario=seaCode;motionJson=JsonUtility.ToJson(motion,true);}
                    config.motionProfile=planning!=null?plannerPath:motionPath;
                    if(planning!=null && (motion.version!=2 || motion.scenario!=planning.scenario))
                        throw new InvalidDataException("P2c requires matching P2b controls");
                    if(string.IsNullOrEmpty(scenarioKey))scenarioKey=motion.version==2?motion.scenario:"S01";
                    if(motion.version==2 && (string.IsNullOrEmpty(scenarioKey) || scenarioKey!=motion.scenario))
                        throw new InvalidDataException("P2b route / scenario mismatch");
                }
                ScenarioBuilder world=null;
                if(!string.IsNullOrEmpty(scenarioKey)){
                    config.scenarioProfile=scenarioKey;
                    world=new ScenarioBuilder(root,scenarioKey,config,sea!=null,extended);
                    if(encounter!=null)world.SetSeed(world.profile.seed+variant);
                    if(port) view.Layout(world);
                    view.visual?.Atmosphere(world.profile,sea);
                    if(planning!=null)PlannerMission.Configure(world,config,planning);
                    string seed=ResearchRecorder.Argument("-hmrLayoutSeed","");
                    if(seed.Length>0)world.SetSeed(int.Parse(seed,System.Globalization.CultureInfo.InvariantCulture));
                    if(sea!=null){
                        // Materialize an attempt before geometry and load checks, even if no frame can be captured.
                        string folder=Path.Combine(config.collectionRoot,phaseName,scenarioKey);
                        if(config.collectionRoot.Replace('\\','/').TrimEnd('/').EndsWith("/"+phaseName+"/"+scenarioKey,StringComparison.OrdinalIgnoreCase))
                            folder=config.collectionRoot;
                        missionId=$"Mission_{DateTime.UtcNow:yyyyMMddTHHmmssfffZ}_{Guid.NewGuid():N}";
                        MissionDirectory=storage.MissionPath(folder,missionId);
                        Directory.CreateDirectory(MissionDirectory);
                        sea.Archive(MissionDirectory);
                        File.WriteAllText(Path.Combine(MissionDirectory,"scenario_source.json"),world.profileJson);
                        File.WriteAllText(Path.Combine(MissionDirectory,"dynamic_config.json"),trafficJson);
                        if(extended)File.Copy(Path.Combine(sea.root,"Traffic",seaCode+".json"),
                            Path.Combine(MissionDirectory,"SceneComplexityMetadata","traffic_source.json"));
                        File.WriteAllText(Path.Combine(MissionDirectory,"layout_attempt.json"),JsonUtility.ToJson(world.profile,true));
                    }
                    world.Generate();
                    e1?.Facilities(world.registry,MissionDirectory);
                    e2?.Facilities(world.registry,MissionDirectory);
                    string phase=Phase;
                    if(encounter!=null)phase=Path.Combine(revision==null?"P2d":"P2d-R/"+mode+"/"+sensorMode,dynamicId).Replace('\\','/');
                    if(sea!=null){phase=phaseName;config.search.targetCount=encounter.obstacles.Count(o=>o.variantFrom<=variant);}
                    if(!config.collectionRoot.Replace('\\','/').TrimEnd('/').EndsWith("/"+phase+"/"+scenarioKey,StringComparison.OrdinalIgnoreCase))
                        config.collectionRoot=Path.Combine(config.collectionRoot,phase,scenarioKey);
                    if(motion!=null)motionMap=world.registry;
                    // Static checks use the approach leg only. Station-keeping and collection can last longer.
                    if(extended)config.durationSeconds=plan12.selected.seconds;
                    json=config.ToReplayJson();
                }
                var experiment=config.search?.trial;
                if(experiment!=null){
                    string[] roles={"environment_search","target_recognition","target_tracking"};
                    int shift=Array.IndexOf(new[]{"A","B","C"},experiment.roleGroup);
                    if(shift<0)throw new InvalidDataException("Expected role group A, B or C.");
                    if(experiment.targets==null || experiment.targets.Length!=config.search.targetCount ||
                       experiment.targets.Any(s=>string.IsNullOrWhiteSpace(s.instanceId)) ||
                       experiment.targets.Select(s=>s.instanceId).Distinct().Count()!=experiment.targets.Length)
                        throw new InvalidDataException("Every trial target requires a distinct physical instance ID.");
                    for(int i=0;i<platforms.Length;i++)config.usvs[i].role=roles[(i+shift)%roles.Length];
                    json=JsonUtility.ToJson(config,true);
                }
                string researchJson=File.ReadAllText(ResearchRecorder.Argument("-hmrResearch",Path.Combine(Application.dataPath,"..","Configs/research.json")));
                research=JsonUtility.FromJson<ResearchSettings>(researchJson);
                if(world!=null){
                    research.scenarioId=scenarioKey;
                    research.scenarioVersion=world.registry.generator;
                    research.sunIntensity=world.profile.sunIntensity;
                    research.waveWeight=world.profile.waveWeight;
                    if(e2!=null)harborLight=new E2Lighting();
                    world.ApplyEnvironment(overviewCamera);
                    sea?.Apply(research);
                    if(e1!=null)research.experimentId+=e2!=null?"-E2":"-E1";
                    if(capturePlan!=null)research.experimentId+="-E3C";
                    researchJson=JsonUtility.ToJson(research,true);
                }
                foreach(var id in new[]{research.scenarioId,research.batchId,research.experimentId,research.scenarioVersion})
                    if (!System.Text.RegularExpressions.Regex.IsMatch(id??"","^[A-Za-z0-9_.-]+$")) throw new InvalidDataException("Invalid research identifier");
                if(research.trajectoryHz<=0 || config.simulationHz%research.trajectoryHz!=0 || research.gpsHorizontalSigma<0 || research.gpsVerticalSigma<0 || (research.domain!="ID" && research.domain!="OOD")) throw new InvalidDataException("Invalid research configuration");
                RenderSettings.sun.intensity=research.sunIntensity;
                FindFirstObjectByType<Crest.ShapeFFT>()._weight=research.waveWeight;
                if (SystemInfo.graphicsDeviceType == UnityEngine.Rendering.GraphicsDeviceType.Null)
                    throw new InvalidOperationException("HMR-USV RGB collection requires a graphics device.");

                Time.fixedDeltaTime = 1f / config.simulationHz;
                Application.runInBackground = true;
                warmupTicks = (int)Math.Ceiling(config.warmupSeconds * config.simulationHz);
                totalTicks = (int)Math.Ceiling(config.durationSeconds * config.simulationHz);
                overviewTick = Math.Min(totalTicks - 1, (int)Math.Round(config.overviewTimeSeconds * config.simulationHz));
                if(sea==null)missionId = $"Mission_{DateTime.UtcNow:yyyyMMddTHHmmssfffZ}_{Guid.NewGuid():N}";
                if (sea == null)
                    MissionDirectory = storage.MissionPath(config.collectionRoot, missionId);
                else if (!string.Equals(MissionDirectory, Path.Combine(storage.Collection(config.collectionRoot), missionId), StringComparison.OrdinalIgnoreCase))
                    throw new InvalidDataException("Mission directory changed after preflight.");
                Directory.CreateDirectory(MissionDirectory);
                
                File.WriteAllText(Path.Combine(MissionDirectory,"quality_review.json"),"{\"version\":3,\"status\":\"recorded\"}");
                File.WriteAllText(Path.Combine(MissionDirectory, "mission_config.json"), json);

                File.WriteAllText(Path.Combine(MissionDirectory,"research.json"),researchJson);
                if(planning!=null){
                    File.WriteAllText(Path.Combine(MissionDirectory,"planner_config.json"),plannerJson);
                    File.WriteAllText(Path.Combine(MissionDirectory,"controller_source.json"),motionJson);
                    planner=new PlannerMission(planning,motionMap,missionId);
                    var preflight=motionMap;
                    if(revision!=null){
                        preflight=new ObjectRegistry{area_m=motionMap.area_m,scenario_id=motionMap.scenario_id,
                            seed=motionMap.seed,hull_radius_m=motionMap.hull_radius_m,clearance_m=motionMap.clearance_m,
                            objects=motionMap.objects.Where(o=>o.kind=="obstacle" && o.Blocks &&
                                (o.motion_state=="stationary" || o.motion_state=="region")).ToList()};
                    }
                    double acquisitionSeconds=config.durationSeconds;
                    if(extended)config.durationSeconds=sea.durationSeconds;
                    try {planner.Prepare(config,motion,preflight,MissionDirectory);}
                    finally {config.durationSeconds=acquisitionSeconds;}
                    motionJson=JsonUtility.ToJson(motion,true);
                }
                if(motion!=null){
                    File.WriteAllText(Path.Combine(MissionDirectory,"motion_profiles.json"),motionJson);
                    var flow=new UniformCurrent(motion.currentEast,motion.currentNorth);
                    controllers=new UsvMotionController[platforms.Length];
                    previousStates=new MotionState[platforms.Length];
                    candidates=new MotionState[platforms.Length];
                    for(int i=0;i<platforms.Length;i++){
                        controllers[i]=new UsvMotionController(config.usvs[i],motion.boats[i],flow,
                            unchecked(motion.seed+i),config.simulationHz);
                        candidates[i]=controllers[i].Initial();
                    }
                    UsvMotionController.CheckStep(motionMap,candidates,candidates,Phase);
                    if(motion.version==2){
                        if(revision==null)foreach(var controller in controllers)controller.Path.Preflight(motionMap);
                        navigation=new NavigationLog[platforms.Length];
                    }
                }
                var gps = new SimulatedGps(config.origin);
                logs = new BoatLog[platforms.Length];
                for (int i = 0; i < platforms.Length; i++)
                {
                    BoatConfig boat = config.usvs[i];
                    platforms[i].ApplyCamera(boat);
                    platforms[i].Commit(motion==null?UsvMotionController.Legacy(boat,0,config.simulationHz):candidates[i]);
                    logs[i] = new BoatLog(MissionDirectory, missionId, boat, platforms[i], gps,
                        unchecked(config.noiseSeed + i * 104729),research,motion?.boats[i]);
                    if(navigation!=null)navigation[i]=new NavigationLog(MissionDirectory,missionId,research.scenarioId,
                        boat,motion.boats[i],controllers[i].Path);
                }
                if (config.search != null) search = new CooperativeSearch(config, platforms, MissionDirectory, transform,research.scenarioId,world,e2!=null);
                if(encounter!=null){
                    fleet=new DynamicFleet(trafficConfig,encounter,variant,config,motion,planning,planner,motionMap,controllers,
                        transform,platforms[0].transform.Find("VRX WAM-V"));
                    if(revision!=null)fleet.EnableRevision(revision);
                    dynamicLog=new DynamicLog(MissionDirectory,fleet,missionId,motionMap.seed,variant,trafficJson);
                    fleet.CheckInitial(candidates);
                    if(sea!=null){
                        seaLog=new SeaRecorder(MissionDirectory,sea,fleet,config,platforms);
                        search.BindTraffic(fleet.traffic.items,seaLog,phaseName);
                        if(extended){
                            search.InstallDecks(sea,world,fleet.traffic.items);
                            seaLog.Extra=new MaritimeEvents(MissionDirectory,fleet,config,platforms,sea,plan12,world);
                        }
                    }
                    if(Application.isBatchMode && ResearchRecorder.Argument("-hmrFast","")=="1")Time.timeScale=6;
                }
                if(motion!=null)Physics.SyncTransforms();
                if(config.search?.trial!=null){trial=new HandoffTrial(MissionDirectory,research.scenarioId,config);search.Callback=trial.Sample;}
                recorder=new ResearchRecorder(MissionDirectory,research,transform,sea==null?null:fleet.traffic.items);
                if(view.visual!=null){
                    presentation=new Role14Presentation();
                    presentation.Apply(view.visual,fleet,sea,MissionDirectory);
                    harborLight?.Apply(e2,view.visual,MissionDirectory);
                }
                pipe=new CapturePipeline(view,MissionDirectory);
                display=new PortDisplay(view);
                previewRects = new Rect[platforms.Length];
                LayoutViews();
                string directory = Path.Combine(MissionDirectory, "Overview", "RGB");
                Directory.CreateDirectory(directory);
                overviewIndex = new StreamWriter(Path.Combine(directory, "frames.csv"));
                overviewIndex.WriteLine("mission_id,timestamp_utc,simulation_tick,frame_id,file,scenario_id,usv_id,sensor_id");
                overview = new RgbCapture(overviewCamera, config.overviewWidth, config.overviewHeight);
                if(extended)channel.Open(MissionDirectory,missionId,seaCode);
                if(port){
                    channel.Activate(view,MissionDirectory,sea.region);
                    if(capturePlan!=null)channel.StartRoleCapture(capturePlan,MissionDirectory);
                    fleet.taskChannel=channel;fleet.taskSensors=logs;
                }
                if(extended)journal=new SegmentJournal(MissionDirectory,seaCode,plan12,FlushCollection);
                active = true;
            }
            catch (Exception exception)
            {
                Fail(exception);
            }
        }

        private void AdvanceFleet()
        {
            if(tick==0)return; // The initial state was validated and committed in Start.
            if(motion==null){
                for(int i=0;i<platforms.Length;i++)
                    platforms[i].Commit(UsvMotionController.Legacy(config.usvs[i],tick,config.simulationHz));
                return;
            }
            for(int i=0;i<platforms.Length;i++){
                previousStates[i]=platforms[i].State;
                if(fleet==null)candidates[i]=controllers[i].Predict(previousStates[i]);
            }
            if(fleet!=null){
                fleet.Observe(previousStates);
                if(fleet.DecisionTick(tick-1)){
                    dynamicLog.Contacts(fleet,tick-1,Timestamp(tick-1));
                    seaLog?.Decisions(tick-1,Timestamp(tick-1));
                    for(int i=0;i<3;i++){
                        var a=fleet.agents[i];
                        if(a.Event!=null)routeNotes[i]=a.Event.status;
                        if(a.Controller!=controllers[i]){
                            controllers[i]=a.Controller;
                            navigation[i].Rebind(a.Controller.Path,a.Profile,previousStates[i].waypoint);
                        }
                    }
                }
                if(revision!=null)dynamicLog.AuditTick(tick,Timestamp(tick));
                fleet.Predict(previousStates,candidates);
                fleet.traffic.Commit();
            }
            else if(planner!=null)planner.CheckStep(motionMap,previousStates,candidates);
            else UsvMotionController.CheckStep(motionMap,previousStates,candidates,Phase);
            for(int i=0;i<platforms.Length;i++)platforms[i].Commit(candidates[i]);
            Physics.SyncTransforms();
        }

        private void FixedUpdate()
        {
            if (!active || warmupTicks-- > 0) return;
            try
            {
                if (tick == 0){epoch = DateTime.UtcNow;pipe.Begin();}
                pipe.tick=tick;pipe.Pump(false);
                double elapsed = (double)tick / config.simulationHz;
                string utc = Timestamp(tick);
                dynamicLog?.StartStep();
                AdvanceFleet();
                dynamicLog?.State(fleet,tick,utc);
                seaLog?.Traffic(tick,utc);
                seaLog?.Extra?.Step(tick,utc);
                foreach(BoatLog log in logs) log.RecordMotion(tick,utc);
                if(navigation!=null)
                    for(int i=0;i<platforms.Length;i++)navigation[i].Record(platforms[i].State,utc);
                search?.Step((float)elapsed);
                if(port)for(int i=0;i<3;i++)channel.Look(i,tick,config.usvs[i],platforms[i].RgbCamera,logs[i]);
                else plan12?.PointCamera(platforms,config,tick);
                display.UpdatePaths(platforms,fleet,tick);
                if(port)for(int i=0;i<3;i++){
                    var b=config.usvs[i];
                    if(b.role=="environment_search" && tick%(config.simulationHz/b.camera.hz)==0)
                        display.Coverage(platforms[i].RgbCamera,sea,view.range);
                }
                FrameFleet();
                if (view.Images && (view.Baseline||view.saveOverview) && tick % (config.simulationHz / config.overviewHz) == 0)
                {
                    string file = $"frame_{overviewFrames + 1:D6}.png";
                    overview.Save(Path.Combine(MissionDirectory, "Overview", "RGB", file));
                    overviewIndex.WriteLine($"{missionId},{utc},{tick},{++overviewFrames},{file},{research.scenarioId},OVERVIEW,rgb");
                    recorder.Camera(overviewCamera,"OVERVIEW",overviewFrames,utc,config.overviewWidth,config.overviewHeight);
                }
                bool capturesRgb = false;
                for(int i=0;i<platforms.Length;i++)
                {
                    var b=config.usvs[i];
                    int interval=config.simulationHz/b.camera.hz;
                    if (view.Images && tick % interval == 0)
                    {
                        capturesRgb = true;
                        recorder.Camera(platforms[i].RgbCamera, b.id, tick / interval + 1, utc,
                            b.camera.width, b.camera.height);
                    }
                    if(tick==0) recorder.Event(b.id,b.role,1,utc,"assigned");
                    if(plan12?.duration==null && tick==totalTicks-1) recorder.Event(b.id,b.role,2,utc,
                        channel?.Continuing==true?"capture_window_ended":
                        navigation!=null && !platforms[i].State.arrived?"navigation_timeout":"finished");
                }
                int trajectoryInterval = config.simulationHz / research.trajectoryHz;
                if (capturesRgb || tick % trajectoryInterval == 0)
                    recorder.Targets(tick, trajectoryInterval, capturesRgb, utc);
                foreach (BoatLog log in logs) log.Sample(tick, elapsed, utc, config.simulationHz, config.platformHz);
                if(port)for(int i=0;i<3;i++)channel.Exposure(i,tick,config.usvs[i],logs[i],utc);
                channel?.Capture(tick,epoch,utc,logs);
                if(port && tick>0 && tick%10==0)for(int i=0;i<3;i++){
                    var hits=fleet.fixes[i].Where(x=>!x.peer).Select(x=>new RoleChannel.Hit{pos=x.position,vel=x.velocity,sample=x.observation_tick}).ToArray();
                    channel.Sense(i,tick,utc,config.usvs[i],logs[i],hits,fleet.agents[i].Last.avoidance_action,platforms[i].State.ground_speed);
                }
                if(view.Images)search?.Observe(config, platforms, tick, utc);
                seaLog?.Extra?.EndViews(tick,utc);
                if (view.Images && tick == overviewTick)
                {
                    overview.Save(Path.Combine(MissionDirectory, "MainOcean.png"));
                    overviewSaved = true;
                }
                dynamicLog?.EndStep(tick,utc);
                journal?.Complete(tick,utc);
                if(plan12!=null && tick+1==plan12.stopAfter){
                    tick++;Finish("Stopped");Interrupted=true;return;
                }
                ++tick;
                if(plan12?.duration!=null){
                    string outcome=plan12.duration.Step(tick,channel);
                    if(outcome==null)return;
                    if(fleet?.audit!=null && fleet.audit.infringements>0)
                        throw new InvalidDataException("Autonomous safety violation. See SafetyEvaluation.");
                    for(int i=0;i<config.usvs.Length;i++){
                        var boat=config.usvs[i];
                        recorder.Event(boat.id,boat.role,2,utc,plan12.duration.end_reason??outcome);
                    }
                    if(outcome!="Completed")Error=plan12.duration.end_reason??outcome;
                    Finish(outcome);return;
                }
                if (tick >= totalTicks){
                    if(navigation!=null && channel?.Continuing!=true)for(int i=0;i<platforms.Length;i++)
                        if(!platforms[i].State.arrived)throw new InvalidDataException(
                            $"{Phase} timeout {config.usvs[i].id} after W{platforms[i].State.waypoint}, terminal stop not confirmed");
                    if(fleet?.audit!=null && fleet.audit.infringements>0)
                        throw new InvalidDataException("Autonomous safety violation. See SafetyEvaluation.");
                    Finish("Completed");
                }
            }
            catch (Exception exception)
            {
                Fail(exception);
            }
        }

        private string Timestamp(int sampleTick) =>
            epoch.AddTicks((long)Math.Round((double)sampleTick * TimeSpan.TicksPerSecond / config.simulationHz))
                .ToString("O");

        private void Finish(string status)
        {
            active = false;
            RestoreDemoDisplay();
            if(dynamicLog!=null)dynamicLog.Status=status;
            try{pipe?.End((double)tick/config.simulationHz);}catch(Exception failure){Error+=failure.ToString();status="Failed";Debug.LogException(failure);}
            channel?.Close(tick,status);
            if(journal!=null){
                try{journal.Seal(status);}catch(Exception failure){Error+=failure.ToString();status="Failed";Debug.LogException(failure);}
            }
            Release();
            if (MissionDirectory == null) return;
            var report = new Report
            {
                missionId = missionId, scene = gameObject.scene.name, unityVersion = Application.unityVersion,
                status = status, epochUtc = epoch == default ? "" : epoch.ToString("O"),
                finishedUtc = DateTime.UtcNow.ToString("O"), simulationHz = config.simulationHz,
                targets = search?.Targets ?? 0, discovered = search?.Found ?? 0, obstacles = search?.Obstacles ?? 0,
                overviewFrames = overviewFrames, overviewHz = config.overviewHz,
                elapsedSeconds = (double)tick / config.simulationHz,
                overviewPath = overviewSaved ? "MainOcean.png" : "",
                overviewTimestampUtc = overviewSaved ? Timestamp(overviewTick) : "",
                error = Error,
                usvs = logs?.Where(log => log != null).Select(log => log.Counts).ToArray() ?? Array.Empty<BoatCounts>()
            };
            if (status == "Completed")
            {
                try { if(sea==null)LatestMission.Publish(config.collectionRoot, MissionDirectory, missionId, config.usvs); }
                catch (IOException exception) { report.latestPublicationError = exception.Message; }
                catch (UnauthorizedAccessException exception) { report.latestPublicationError = exception.Message; }
            }
            if(plan12!=null && fleet?.audit!=null){
                int count=fleet.audit.intercepts;
                string code=view.protocol_id=="sensor_based" && count>0?"sensor_based_with_safety_shield":view.protocol_id;
                // A veto aborts before commit. There is no measured override interval.
                string impact=count==0?"0":"null";
                var auditJson="{\"mission_id\":\""+missionId+"\",\"protocol_id\":\""+code+
                    "\",\"oracle_intervention_count\":"+count+
                    ",\"oracle_intervention_duration_s\":"+impact+
                    ",\"oracle_intervention_ratio\":"+(tick==0?"null":impact)+
                    ",\"oracle_affected_frame_count\":"+impact+
                    ",\"oracle_affected_event_count\":"+impact+
                    ",\"oracle_control_override_count\":0,\"oracle_high_level_dependency_count\":null}";
                File.WriteAllText(Path.Combine(MissionDirectory,"oracle_intervention_report.json"),auditJson);
            }
            if(plan12?.duration!=null){
                plan12.duration.end_reason=plan12.duration.end_reason??status;
                File.WriteAllText(Path.Combine(MissionDirectory,"duration_profile.json"),JsonUtility.ToJson(plan12.duration,true));
            }
            File.WriteAllText(Path.Combine(MissionDirectory, "mission_report.json"), JsonUtility.ToJson(report, true));
            if (!string.IsNullOrEmpty(report.latestPublicationError))
                Debug.LogWarning("HMR-USV latest output: " + report.latestPublicationError);
            Completed = status == "Completed";
            Debug.Log($"HMR-USV mission {status}: {MissionDirectory}");
        }

        private void Fail(Exception exception)
        {
            Error = exception.ToString();
            Debug.LogException(exception);
            try { Finish("Failed"); }
            catch (Exception finishError) { Debug.LogException(finishError); }
        }

        private Role14Presentation presentation;
        private E2Lighting harborLight;
        private void Release()
        {
            presentation?.Dispose();presentation=null;
            harborLight?.Dispose();harborLight=null;
            seaLog?.Dispose();dynamicLog?.Dispose();fleet?.Dispose();
            if(navigation!=null)foreach(var log in navigation)log?.Dispose();
            if (logs != null)
                foreach (BoatLog log in logs) log?.Dispose();
            recorder?.Dispose();
            trial?.Dispose();search?.Dispose();
            overviewIndex?.Dispose();
            overviewIndex = null;
            overview?.Dispose();
            overview = null;
        }

        private void OnDestroy()
        {
            if (active)
            {
                try { Finish("Stopped"); }
                catch (Exception exception) { Debug.LogException(exception); }
            }
            RestoreDemoDisplay();
            display?.Dispose();
            Time.fixedDeltaTime = previousFixedDeltaTime;
            if(fleet!=null)Time.timeScale=previousScale;
            Application.runInBackground = previousRunInBackground;
        }
    }
}
