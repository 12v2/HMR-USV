using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using UnityEngine;

namespace HmrUsv
{
    [Serializable] internal sealed class VisualProfile
    {
        [Serializable] public class Weather
        {
            public string name;
            public float visibilityMeters,sunIntensity,sunElevation,sunAzimuth,reflection;
            public float waveWeight,windKph,roughness,shadowStrength;
        }
        public bool enabled;
        public string scenario,preset;
        public float trackingFov,trackingMaxFov,contextDegrees;
        public TrafficSpec[] extraTraffic;
        [NonSerialized] public int rgbScale=1;
        public Weather[] weather;
        public Weather Selected => weather.Single(w=>w.name==preset);

        public static VisualProfile Load(string root,string code)
        {
            var path=Path.Combine(root,"Configs","role14_visual.json");
            if(!File.Exists(path))return null;
            var p=JsonUtility.FromJson<VisualProfile>(File.ReadAllText(path));
            if(!p.enabled || p.scenario!=code)return null;
            p.preset=ResearchRecorder.Argument("-hmrWeather",p.preset);
            var w=p.Selected;
            if(p.trackingFov<35 || p.trackingMaxFov<p.trackingFov || p.trackingMaxFov>90 ||
                p.contextDegrees<0 || p.contextDegrees>18 || w.visibilityMeters<=0 || w.windKph<0)
                throw new InvalidDataException("Invalid Role14 visual profile");
            return p;
        }
        public void Atmosphere(ScenarioProfile layout,SeaProfile sea)
        {
            var w=Selected;
            layout.weather=w.name=="mist"?"mist":"clear";
            layout.light=w.name;
            layout.visibilityMeters=w.visibilityMeters;
            layout.waveWeight=w.waveWeight;
            layout.sunIntensity=w.sunIntensity;
            sea.sunElevation=w.sunElevation;
            sea.sunAzimuth=w.sunAzimuth;
            sea.reflection=w.reflection;
        }
    }

    // Only runtime meshes made by MaritimeMesh.Load. Preserve triangle positions,
    // sharp edges, palette boundaries and the separate mask rendering pass.
    internal sealed class Role14Presentation : IDisposable
    {
        [Serializable] class Binding
        {
            public string target_id,physical_instance_id,visual_asset;
            public int meshes,smoothed_vertices;
        }
        [Serializable] class Record
        {
            public VisualProfile profile;
            public List<Binding> actors=new List<Binding>();
            public int surface_variants;
            public float wind_kph,shadow_distance_m;
            public bool ocean_material,soft_shadows,surface_normals,opaque_water;
        }
        readonly Dictionary<Material,Material> surfaces=new Dictionary<Material,Material>();
        Crest.OceanRenderer ocean;
        Material original,water;
        float wind;
        Light sun;
        LightShadows originalShadows;
        float strength;
        readonly float distance=QualitySettings.shadowDistance;
        readonly ShadowQuality quality=QualitySettings.shadows;

        static int Smooth(Mesh mesh)
        {
            var points=mesh.vertices;
            var normals=mesh.normals;
            var result=(Vector3[])normals.Clone();
            int changed=0;
            for(int k=0;k<mesh.subMeshCount;k++){
                var groups=new Dictionary<Vector3,List<int>>();
                foreach(int i in mesh.GetTriangles(k)){
                    if(!groups.TryGetValue(points[i],out var list))groups.Add(points[i],list=new List<int>());
                    list.Add(i);
                }
                foreach(var group in groups.Values){
                    if(group.Count<2 || group.Count>64)continue;
                    foreach(int i in group){
                        Vector3 sum=Vector3.zero;
                        foreach(int j in group)if(Vector3.Dot(normals[i],normals[j])>.766f)sum+=normals[j];
                        if(sum.sqrMagnitude>0 && Vector3.Dot(normals[i],sum.normalized)<.99999f){
                            result[i]=sum.normalized;
                            changed++;
                        }
                    }
                }
            }
            if(changed>0)mesh.normals=result;
            return changed;
        }
        Material Surface(Material src)
        {
            if(surfaces.TryGetValue(src,out var m))return m;
            m=new Material(src){hideFlags=HideFlags.DontSave};
            Color.RGBToHSV(src.color,out _,out float saturation,out float value);
            // Palette-based appearance heuristic only, never a semantic annotation.
            bool dark=value<.23f, neutral=!dark && saturation<.12f && value<.78f;
            m.SetFloat("_Metallic",neutral?.38f:.04f);
            m.SetFloat("_Glossiness",dark?.23f:neutral?.49f:.36f);
            surfaces.Add(src,m);
            return m;
        }
        public void Apply(VisualProfile profile,DynamicFleet fleet,SeaProfile sea,string mission)
        {
            var record=new Record{profile=profile};
            foreach(var actor in fleet.traffic.items){
                var binding=new Binding{target_id=actor.object_id,physical_instance_id=actor.physical_instance_id,
                                        visual_asset=actor.type.visual_asset};
                record.actors.Add(binding);
                if(!actor.body || string.IsNullOrEmpty(binding.visual_asset))continue;
                var asset=binding.visual_asset.StartsWith("library/")?binding.visual_asset.Substring(8):binding.visual_asset;
                foreach(var mf in actor.body.GetComponentsInChildren<MeshFilter>()){
                    var mesh=mf.sharedMesh;
                    if(!mesh || mesh.name!=asset)continue;
                    binding.meshes++;
                    if(asset.StartsWith("E1/",StringComparison.Ordinal) || asset.StartsWith("E2/",StringComparison.Ordinal))continue; // Authored normals and PBR.
                    binding.smoothed_vertices+=Smooth(mesh);
                    var r=mf.GetComponent<MeshRenderer>();
                    r.sharedMaterials=r.sharedMaterials.Select(Surface).ToArray();
                }
            }
            record.surface_variants=surfaces.Count;
            var w=profile.Selected;
            sun=RenderSettings.sun;
            if(!sun)sun=UnityEngine.Object.FindFirstObjectByType<Light>();
            if(sun && sun.type==LightType.Directional){
                originalShadows=sun.shadows;strength=sun.shadowStrength;
                sun.shadows=LightShadows.Soft;sun.shadowStrength=w.shadowStrength;
                QualitySettings.shadows=ShadowQuality.All;
                QualitySettings.shadowDistance=Mathf.Max(distance,125);
                record.soft_shadows=true;
            }
            record.shadow_distance_m=QualitySettings.shadowDistance;
            ocean=UnityEngine.Object.FindFirstObjectByType<Crest.OceanRenderer>();
            if(ocean){
                wind=ocean._globalWindSpeed;
                ocean._globalWindSpeed=w.windKph;
                record.wind_kph=ocean.WindSpeedKPH;
                original=ocean.OceanMaterial;
                if(original){
                    water=new Material(original){hideFlags=HideFlags.DontSave};
                    if(water.HasProperty("_Roughness"))water.SetFloat("_Roughness",w.roughness);
                    // Keep submerged geometry out of RGB as it is already excluded from masks.
                    water.SetFloat("_Transparency",0);
                    water.DisableKeyword("_TRANSPARENCY_ON");
                    record.opaque_water=!water.IsKeywordEnabled("_TRANSPARENCY_ON");
                    if(water.GetTexture("_Normals")){
                        water.SetFloat("_ApplyNormalMapping",1);
                        water.EnableKeyword("_APPLYNORMALMAPPING_ON");
                        water.SetFloat("_NormalsStrength",.22f);
                        water.SetFloat("_NormalsScale",12f);
                        record.surface_normals=water.IsKeywordEnabled("_APPLYNORMALMAPPING_ON");
                    }
                    water.SetFloat("_NormalsStrengthOverall",.92f);
                    if(water.HasProperty("_Specular"))water.SetFloat("_Specular",.74f);
                    if(water.HasProperty("_Diffuse"))water.SetColor("_Diffuse",new Color(.055f,.19f,.235f));
                    if(water.HasProperty("_DiffuseGrazing"))water.SetColor("_DiffuseGrazing",new Color(.13f,.31f,.36f));
                    ocean.OceanMaterial=water;
                    record.ocean_material=true;
                }
            }
            var dir=Directory.CreateDirectory(Path.Combine(mission,"EnvironmentMetadata"));
            File.WriteAllText(Path.Combine(dir.FullName,"visual_profile.json"),JsonUtility.ToJson(record,true));
        }

        public void Dispose()
        {
            if(ocean){
                ocean._globalWindSpeed=wind;
                if(water && ocean.OceanMaterial==water)ocean.OceanMaterial=original;
            }
            if(water)UnityEngine.Object.Destroy(water);
            if(sun && sun.type==LightType.Directional){sun.shadows=originalShadows;sun.shadowStrength=strength;}
            QualitySettings.shadows=quality;
            QualitySettings.shadowDistance=distance;
            foreach(var m in surfaces.Values)UnityEngine.Object.Destroy(m);
        }
    }
}

