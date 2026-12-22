using System;
using System.IO;
using System.Linq;
using UnityEngine;

namespace HmrUsv
{
    // Scenario setup only. This object is never passed to a vessel's perception or planning.
    [Serializable] internal sealed class E2Profile
    {
        [Serializable] public sealed class TrafficOverlay
        {
            public float containerEastShift;
            public Vector2 tugReturnOffset;
            public TrafficSpec[] additional;
        }
        [Serializable] public sealed class Lighting
        {
            public string sun,haze,sky,equator,ground,waterColor,grazingColor;
            public float shadowDistance,skyExposure,skyThickness,glintBoost,glintFalloff;
            public float normalScale,normalStrength,normalOverall;
        }
        public string version,scenario,baseCatalog;
        public int rgbScale;
        public TrafficOverlay traffic;
        public Lighting light;
        public VisualProfile.Weather[] weather;
        public E1Profile.Entry[] assets;
        [NonSerialized] string source;

        public static E2Profile Load(string root,string code,VisualProfile v)
        {
            bool enabled=ResearchRecorder.Argument("-hmrE2","0")=="1";
#if UNITY_EDITOR
            if(!Application.isBatchMode)enabled=UnityEditor.SessionState.GetBool("HMR14.E2",false);
#endif
            if(!enabled)return null;
            var json=File.ReadAllText(Path.Combine(root,"Configs","role14_e2.json"));
            var p=JsonUtility.FromJson<E2Profile>(json);
            if(v==null || code!="S02" || p.scenario!=code || p.version!="E2.0" || p.baseCatalog!="E1.1" ||
               p.traffic?.additional==null || p.light==null || p.weather==null ||
               p.traffic.additional.Length<4 || p.traffic.additional.Length>6 ||
               (p.rgbScale!=1 && p.rgbScale!=2) || p.assets?.Length!=5 ||
               p.assets.Select(e=>e.mesh).Distinct().Count()!=5 || p.assets.Select(e=>e.type).Distinct().Count()!=5)
                throw new InvalidDataException("E2 requires S02 Role14 Collection and a complete profile");
            E1Profile.Verify(p.assets,"E2");
            v.weather=p.weather;
            v.rgbScale=p.rgbScale;
            var w=v.Selected;
            if(!(w.visibilityMeters>0 && w.windKph>=0 && w.sunIntensity>0 && w.waveWeight>=0 &&
                 w.shadowStrength>=0 && w.shadowStrength<=1 && p.light.shadowDistance>0))
                throw new InvalidDataException("Invalid E2 weather");
            p.source=json;
            return p;
        }

        public string Traffic(string baseline)
        {
            var c=JsonUtility.FromJson<DynamicConfig>(baseline);
            var scene=c.scenarios.Single();
            var original=scene.obstacles;
            if(scene.map!="S02" || original.Length!=6 || original[0].type!="Tug" ||
               original[0].points.Length!=4 || original[2].type!="ContainerShip" || original[2].mode!="Stationary")
                throw new InvalidDataException("Unexpected E1 vessel order or route");
            // Clear the western channel mark on the return leg and the stack yard at berth.
            original[0].points[2]+=traffic.tugReturnOffset;
            original[2].x+=traffic.containerEastShift;
            foreach(var s in traffic.additional){
                bool stationary=s.mode=="Stationary" && s.speed==0;
                bool moving=s.mode=="WaypointMotion" && s.speed>0 && s.points?.Length>0;
                if((!stationary && !moving) || s.variantFrom!=0 || !float.IsFinite(s.x+s.z+s.heading+s.speed))
                    throw new InvalidDataException("Invalid E2 movement: "+s.type);
            }
            scene.obstacles=original.Concat(traffic.additional).ToArray();
            return JsonUtility.ToJson(c,true);
        }

        public void Facilities(ObjectRegistry registry,string dir)
        {
            foreach(var e in assets.Where(a=>string.IsNullOrEmpty(a.appearance))){
                var matches=registry.objects.Where(o=>o.kind=="obstacle" && o.object_type==e.type).ToArray();
                if(matches.Length==0)throw new InvalidDataException("Missing E2 facility "+e.type);
                foreach(var o in matches){
                    o.visual=e.mesh;
                    o.physical_instance_id+="-E2";
                }
            }
            foreach(var o in registry.objects.Where(x=>x.visual=="quay" || x.visual=="shore"))
                o.physical_instance_id+="-E2";
            File.WriteAllText(Path.Combine(dir,"EnvironmentMetadata","role14_e2.json"),source);
        }
    }

    // Save the state before ScenarioBuilder and SeaProfile apply their settings.
    internal sealed class E2Lighting : IDisposable
    {
        readonly Color sky=RenderSettings.ambientSkyColor,ground=RenderSettings.ambientGroundColor,
                       horizon=RenderSettings.ambientEquatorColor,fog=RenderSettings.fogColor;
        readonly Material previousSky=RenderSettings.skybox;
        readonly bool previousFog=RenderSettings.fog;
        readonly FogMode mode=RenderSettings.fogMode;
        readonly float start=RenderSettings.fogStartDistance,end=RenderSettings.fogEndDistance,
                       reflection=RenderSettings.reflectionIntensity;
        readonly Light sun=RenderSettings.sun;
        readonly Color sunlight=RenderSettings.sun.color;
        readonly Quaternion rotation=RenderSettings.sun.transform.rotation;
        readonly float intensity=RenderSettings.sun.intensity;
        static Color Parse(string html)
        {
            if(!ColorUtility.TryParseHtmlString(html,out var c))throw new InvalidDataException("E2 palette "+html);
            return c;
        }
        [Serializable] class Settings
        {
            public string version,preset,rendering;
            public float fogNear,fogFar,shadowRange,sunIntensity,normalStrength;
            public bool fog,opaqueOcean;
            public int rgbScale;
        }
        public void Apply(E2Profile e2,VisualProfile visual,string mission)
        {
            var l=e2.light;
            var skybox=RenderSettings.skybox;
            if(skybox && skybox!=previousSky){
                if(skybox.HasProperty("_Exposure"))skybox.SetFloat("_Exposure",l.skyExposure*visual.Selected.sunIntensity/1.32f);
                if(skybox.HasProperty("_AtmosphereThickness"))skybox.SetFloat("_AtmosphereThickness",l.skyThickness);
                if(skybox.HasProperty("_GroundColor"))skybox.SetColor("_GroundColor",Parse(l.ground));
            }
            RenderSettings.ambientSkyColor=Parse(l.sky);
            RenderSettings.ambientEquatorColor=Parse(l.equator);
            RenderSettings.ambientGroundColor=Parse(l.ground);
            RenderSettings.fogColor=Parse(l.haze);
            RenderSettings.fogStartDistance=Mathf.Min(52,visual.Selected.visibilityMeters*.15f);
            sun.color=Parse(l.sun);
            QualitySettings.shadowDistance=l.shadowDistance;
            // This is the temporary material owned and restored by Role14Presentation.
            var ocean=UnityEngine.Object.FindFirstObjectByType<Crest.OceanRenderer>();
            var mat=ocean?ocean.OceanMaterial:null;
            if(!mat || mat.IsKeywordEnabled("_TRANSPARENCY_ON"))throw new InvalidDataException("E2 requires opaque Crest");
            void Set(string k,float value){if(mat.HasProperty(k))mat.SetFloat(k,value);}
            Set("_DirectionalLightBoost",l.glintBoost);
            Set("_DirectionalLightFallOff",l.glintFalloff);
            Set("_NormalsScale",l.normalScale);
            Set("_NormalsStrength",l.normalStrength);
            Set("_NormalsStrengthOverall",l.normalOverall);
            if(mat.HasProperty("_Diffuse"))mat.SetColor("_Diffuse",Parse(l.waterColor));
            if(mat.HasProperty("_DiffuseGrazing"))mat.SetColor("_DiffuseGrazing",Parse(l.grazingColor));
            var data=new Settings{version=e2.version,preset=visual.preset,rgbScale=visual.rgbScale,
                rendering="RGB spatial supersampling; native binary instance pass",
                shadowRange=QualitySettings.shadowDistance,opaqueOcean=true,fog=RenderSettings.fog,
                fogNear=RenderSettings.fogStartDistance,fogFar=RenderSettings.fogEndDistance,
                sunIntensity=sun.intensity,normalStrength=mat.GetFloat("_NormalsStrength")};
            File.WriteAllText(Path.Combine(mission,"EnvironmentMetadata","e2_rendering.json"),JsonUtility.ToJson(data,true));
        }
        public void Dispose()
        {
            var current=RenderSettings.skybox;
            RenderSettings.skybox=previousSky;
            if(current && current!=previousSky && current.hideFlags==HideFlags.DontSave)UnityEngine.Object.Destroy(current);
            RenderSettings.ambientSkyColor=sky;
            RenderSettings.ambientGroundColor=ground;
            RenderSettings.ambientEquatorColor=horizon;
            RenderSettings.fogColor=fog;RenderSettings.fogMode=mode;
            RenderSettings.fogStartDistance=start;RenderSettings.fogEndDistance=end;
            RenderSettings.fog=previousFog;RenderSettings.reflectionIntensity=reflection;
            if(sun){sun.color=sunlight;sun.intensity=intensity;sun.transform.rotation=rotation;}
        }
    }
}
