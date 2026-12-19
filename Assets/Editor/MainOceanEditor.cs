using System;
using System.IO;
using Crest;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.Rendering;
using UnityEngine.SceneManagement;

namespace HmrUsv
{
    [InitializeOnLoad]
    public static class MainOceanEditor
    {
        private const string ScenePath = "Assets/Scenes/MainOcean.unity";
        private const string ModelDirectory = "Assets/ThirdParty/VRX/WAMV/";
        private const string CrestMaterial = "Assets/ThirdParty/Crest/Crest/Materials/Ocean.mat";
        private const string SmokeKey = "HmrUsv.MainOceanSmoke";
        private const string SmokeDeadline = SmokeKey + ".deadline";

        static MainOceanEditor() => EditorApplication.update += MonitorSmoke;

        [MenuItem("HMR-USV/Open MainOcean")]
        public static void Open()
        {
            if (!EditorSceneManager.SaveCurrentModifiedScenesIfUserWantsTo()) return;
            OpenOrCreate();
        }

        public static void RunSmoke()
        {
            if (!Application.isBatchMode)
                throw new InvalidOperationException("RunSmoke is the Unity batch-mode test entry point.");
            if (Array.IndexOf(Environment.GetCommandLineArgs(), "-hmrRebuildScene") >= 0) BuildScene();
            else OpenOrCreate();
            SessionState.SetString(SmokeDeadline, DateTime.UtcNow.AddMinutes(Array.IndexOf(Environment.GetCommandLineArgs(),"-hmrV12")>=0?180:4).ToString("O"));
            SessionState.SetBool(SmokeKey, true);
            EditorApplication.delayCall += EditorApplication.EnterPlaymode;
        }

        public static void BuildScene()
        {
            if (GraphicsSettings.currentRenderPipeline != null)
                throw new InvalidOperationException("The imported Crest Water build uses Built-in Render Pipeline.");
            string json = File.ReadAllText(MissionConfig.RelativePath);
            MissionConfig config = MissionConfig.Parse(json);
            GameObject source = RequireAsset<GameObject>(ModelDirectory + "WAM-V-Unity.obj");
            var scene = EditorSceneManager.NewScene(NewSceneSetup.EmptyScene, NewSceneMode.Single);
            Camera overview = CreateOverview();
            CreateLighting();
            CreateOcean(overview);
            Material hullMaterial = CreateHullMaterial();
            var boats = new UsvPlatform[config.usvs.Length];
            for (int i = 0; i < boats.Length; i++) boats[i] = CreateBoat(source, hullMaterial, config.usvs[i]);
            new GameObject("Mission Data Collection").AddComponent<MissionRunner>().Bind(boats, overview);
            if (!EditorSceneManager.SaveScene(scene, ScenePath))
                throw new IOException("Could not save " + ScenePath);
            AssetDatabase.SaveAssets();
        }

        private static void OpenOrCreate()
        {
            if (AssetDatabase.LoadAssetAtPath<SceneAsset>(ScenePath) == null) BuildScene();
            else EditorSceneManager.OpenScene(ScenePath);
        }

        private static Camera CreateOverview()
        {
            var root = new GameObject("MainOcean Overview") { tag = "MainCamera" };
            Camera camera = root.AddComponent<Camera>();
            camera.fieldOfView = 51;
            camera.farClipPlane = 1600;
            root.transform.position = new Vector3(19, 10, -22);
            root.transform.LookAt(new Vector3(3, 0.1f, 2));
            root.AddComponent<AudioListener>();
            return camera;
        }

        private static void CreateLighting()
        {
            var sunObject = new GameObject("Sun");
            Light sun = sunObject.AddComponent<Light>();
            sun.type = LightType.Directional;
            sun.intensity = 1.15f;
            sun.color = new Color(1f, 0.96f, 0.88f);
            sun.shadows = LightShadows.Soft;
            sunObject.transform.rotation = Quaternion.Euler(48, -30, 0);
            RenderSettings.sun = sun;
            RenderSettings.ambientMode = AmbientMode.Trilight;
            RenderSettings.ambientSkyColor = new Color(0.60f, 0.72f, 0.84f);
            RenderSettings.ambientEquatorColor = new Color(0.42f, 0.53f, 0.62f);
            RenderSettings.ambientGroundColor = new Color(0.27f, 0.32f, 0.37f);
            RenderSettings.skybox = AssetDatabase.GetBuiltinExtraResource<Material>("Default-Skybox.mat");
            if (RenderSettings.skybox == null)
            {
                const string skyPath = "Assets/Materials/ProceduralSky.mat";
                Material sky = AssetDatabase.LoadAssetAtPath<Material>(skyPath);
                if (sky == null)
                {
                    sky = new Material(Shader.Find("Skybox/Procedural"));
                    AssetDatabase.CreateAsset(sky, skyPath);
                }
                RenderSettings.skybox = sky;
            }
        }

        private static void CreateOcean(Camera overview)
        {
            var root = new GameObject("Crest Ocean");
            root.SetActive(false);
            var ocean = root.AddComponent<OceanRenderer>();
            ocean.OceanMaterial = RequireAsset<Material>(CrestMaterial);
            ocean.ViewCamera = overview;
            var waves = new GameObject("Crest FFT Waves").AddComponent<ShapeFFT>();
            waves.transform.SetParent(root.transform, false);
            waves._weight = 0.35f;
            root.SetActive(true);
            PrefabUtility.SaveAsPrefabAssetAndConnect(root, "Assets/Prefabs/Environment/CrestOcean.prefab",
                InteractionMode.AutomatedAction);
        }

        private static Material CreateHullMaterial()
        {
            const string path = "Assets/Materials/WAM-V.mat";
            Material material = AssetDatabase.LoadAssetAtPath<Material>(path);
            if (material != null) return material;
            string normalPath = ModelDirectory + "WAM-V_Normal.png";
            var normalImporter = (TextureImporter)AssetImporter.GetAtPath(normalPath);
            normalImporter.textureType = TextureImporterType.NormalMap;
            normalImporter.SaveAndReimport();
            material = new Material(Shader.Find("Standard"));
            material.mainTexture = RequireAsset<Texture2D>(ModelDirectory + "WAM-V_Albedo.png");
            material.SetTexture("_BumpMap", RequireAsset<Texture2D>(normalPath));
            material.EnableKeyword("_NORMALMAP");
            material.SetFloat("_Glossiness", 0.32f);
            AssetDatabase.CreateAsset(material, path);
            return material;
        }

        private static UsvPlatform CreateBoat(GameObject source, Material hullMaterial, BoatConfig config)
        {
            var root = new GameObject(config.id);
            var platform = root.AddComponent<UsvPlatform>();
            var model = (GameObject)PrefabUtility.InstantiatePrefab(source);
            model.name = "VRX WAM-V";
            model.transform.SetParent(root.transform, false);
            Renderer[] renderers = model.GetComponentsInChildren<Renderer>();
            if (renderers.Length == 0) throw new InvalidDataException("VRX WAM-V imported without a mesh.");
            foreach (Renderer renderer in renderers) renderer.sharedMaterial = hullMaterial;
            Bounds dimensions = renderers[0].bounds;
            if (dimensions.size.z < 4 || dimensions.size.z > 6 || dimensions.size.y > 2)
                throw new InvalidDataException("Unexpected dimensions for the imported WAM-V: " + dimensions);

            var cameraObject = new GameObject(config.id + " RGB");
            cameraObject.transform.SetParent(root.transform, false);
            platform.RgbCamera = cameraObject.AddComponent<Camera>();
            platform.RgbCamera.nearClipPlane = 0.06f;
            platform.RgbCamera.farClipPlane = 1200;
            platform.ApplyCamera(config);
            platform.Commit(UsvMotionController.Legacy(config,0,50));
            PrefabUtility.SaveAsPrefabAssetAndConnect(root, $"Assets/Prefabs/USV/{config.id}.prefab",
                InteractionMode.AutomatedAction);
            return platform;
        }

        private static T RequireAsset<T>(string path) where T : UnityEngine.Object =>
            AssetDatabase.LoadAssetAtPath<T>(path) ?? throw new FileNotFoundException("Could not import " + path);

        private static void MonitorSmoke()
        {
            int result = SessionState.GetInt(SmokeKey + ".exitCode", -1);
            if (result >= 0 && !EditorApplication.isPlayingOrWillChangePlaymode)
            {
                SessionState.EraseInt(SmokeKey + ".exitCode");
                EditorApplication.Exit(result);
                return;
            }
            if (!SessionState.GetBool(SmokeKey, false)) return;
            if (DateTime.UtcNow > DateTime.Parse(SessionState.GetString(SmokeDeadline, ""), null,
                System.Globalization.DateTimeStyles.RoundtripKind))
            {
                StopSmoke(1, "MainOcean smoke test timed out.");
                return;
            }
            if (!EditorApplication.isPlaying) return;
            MissionRunner runner = UnityEngine.Object.FindFirstObjectByType<MissionRunner>();
            if (runner == null) return;
            if (!string.IsNullOrEmpty(runner.Error)) StopSmoke(1, runner.Error);
            else if (runner.Interrupted) StopSmoke(0,"V12 graceful stop "+runner.MissionDirectory);
            else if (runner.Completed) StopSmoke(0, "HMR-USV SMOKE PASS: " + runner.MissionDirectory);
        }

        private static void StopSmoke(int code, string message)
        {
            SessionState.SetBool(SmokeKey, false);
            if (code == 0) Debug.Log(message);
            else Debug.LogError(message);
            SessionState.SetInt(SmokeKey + ".exitCode", code);
            if (EditorApplication.isPlayingOrWillChangePlaymode) EditorApplication.ExitPlaymode();
        }
    }
}
