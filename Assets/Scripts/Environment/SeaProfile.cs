using System;
using System.IO;
using System.Linq;
using UnityEngine;

namespace HmrUsv
{
    [Serializable] internal class SeaRole
    {
        public string id,objective,evidence,action;
        public int minPixels;
    }
    [Serializable] internal class RoleCatalog { public int version; public SeaRole[] roles; }
    [Serializable] internal class SeaBoat { public string id,role; public RgbConfig camera; public Vector3 goal; }
    [Serializable] internal class SeaRegion { public float x,y,width,height; }
    [Serializable] internal class SeaProfile
    {
        public int version;
        public string revision,scenario,title,channel,shoreline,sunColor,fogColor;
        public float sunElevation,sunAzimuth,reflection,durationSeconds;
        public SeaRegion region;
        public SeaBoat[] boats;
        [NonSerialized] public RoleCatalog assignments;
        [NonSerialized] public string root;

        public static SeaProfile Load(string project,string code,MissionConfig mission,bool extended=false)
        {
            if(!System.Text.RegularExpressions.Regex.IsMatch(code,@"^S(0[1-9]|10)$"))throw new InvalidDataException(code);
            var dir=Path.Combine(project,"Configs",extended?"MaritimeV12":"MaritimeV1");
            var p=JsonUtility.FromJson<SeaProfile>(File.ReadAllText(Path.Combine(dir,code+".json")));
            p.root=dir;
            p.assignments=JsonUtility.FromJson<RoleCatalog>(File.ReadAllText(Path.Combine(dir,"roles.json")));
            if(p.version!=1 || p.scenario!=code || p.boats.Length!=3 || p.region.width<=0 || p.region.height<=0 ||
                p.assignments.version!=1 || p.assignments.roles.Length!=3 || p.boats.Select(v=>v.role).Distinct().Count()!=3)
                throw new InvalidDataException("MaritimeV1 configuration "+code);
            mission.durationSeconds=p.durationSeconds;
            mission.overviewTimeSeconds=Math.Min(mission.overviewTimeSeconds,p.durationSeconds*.5);
            foreach(var b in mission.usvs){
                var setup=p.boats.Single(x=>x.id==b.id);
                p.assignments.roles.Single(x=>x.id==setup.role && x.minPixels>0);
                b.camera=setup.camera;
                b.role=setup.role;
            }
            return p;
        }

        public void Apply(ResearchSettings settings)
        {
            if(!ColorUtility.TryParseHtmlString(sunColor,out var sunlight) || !ColorUtility.TryParseHtmlString(fogColor,out var mist))
                throw new InvalidDataException("Invalid atmosphere palette");
            RenderSettings.sun.transform.rotation=Quaternion.Euler(sunElevation,sunAzimuth,0);
            RenderSettings.sun.color=sunlight;
            RenderSettings.fogColor=mist;
            RenderSettings.reflectionIntensity=reflection;
            if(RenderSettings.skybox!=null){
                var sky=new Material(RenderSettings.skybox){hideFlags=HideFlags.DontSave};
                if(sky.HasProperty("_Exposure"))sky.SetFloat("_Exposure",Mathf.Clamp(settings.sunIntensity,.5f,1.5f));
                if(sky.HasProperty("_SkyTint"))sky.SetColor("_SkyTint",Color.Lerp(Color.gray,mist,.23f));
                RenderSettings.skybox=sky;
            }
            settings.scenarioVersion=revision;
            settings.experimentId=(revision=="MaritimeV1.2"?"MaritimeV12-":"MaritimeV1-")+scenario;
            settings.batchId=ResearchRecorder.Argument("-hmrSeaBatch","SeaCollection");
        }
        public void Archive(string dir)
        {
            if(revision=="MaritimeV1.2"){
                string extra=Directory.CreateDirectory(Path.Combine(dir,"SceneComplexityMetadata")).FullName;
                foreach(string f in new[]{"library.json","capture.json","clearances.json"})File.Copy(Path.Combine(root,f),Path.Combine(extra,f));
            }
            string target=Directory.CreateDirectory(Path.Combine(dir,"EnvironmentMetadata")).FullName;
            foreach(var name in new[]{scenario+".json","roles.json","assets.json"})
                File.Copy(Path.Combine(root,name),Path.Combine(target,name));
        }
    }
}
