using System;
using System.IO;
using System.Linq;
using System.Collections.Generic;
using UnityEngine;

namespace HmrUsv
{
    [Serializable] public class ScenarioPiece
    {
        public string type, instanceId;
        public float x,z, width,depth,height,jitterX,jitterZ,heading;
    }
    [Serializable] public class ScenarioProfile
    {
        public string id, difficulty, distribution, weather, light, seaState, targetMotion;
        public int version,seed,targetCount,scatterCount;
        public float areaMeters, laneSpacing, startZ, speed, hullRadius, clearance;
        public float minTargetDistance,maxTargetDistance,scatterHalfWidth,scatterHalfDepth;
        public float sunIntensity,waveWeight,visibilityMeters;
        public string[] scatterTypes;
        public ScenarioPiece[] pieces;
    }
    public sealed class ScenarioBuilder
    {
        public readonly ScenarioProfile profile;
        public readonly ObjectRegistry registry;
        public readonly string profileJson,catalogJson;
        readonly Dictionary<string,MaritimeType> types;
        readonly MissionConfig mission;
        System.Random layoutRandom, targetRandom;
        int obstacles,targets;
        static void Require(bool ok,string error)
        {
            if(!ok)throw new InvalidDataException("P1: "+error);
        }
        public ScenarioBuilder(string root,string key,MissionConfig m,bool collection=false,bool extended=false)
        {
            Require(System.Text.RegularExpressions.Regex.IsMatch(key,collection?@"^S(0[1-9]|10)$":@"^S0[1-8]$"),"unknown scenario");
            Require(m.search!=null && m.search.trial==null,"use mission.json without a scripted trial");
            mission=m;
            profileJson=File.ReadAllText(Path.Combine(root,"Configs",extended?"MaritimeV12/Layouts":collection?"MaritimeV1/Layouts":"Scenarios",key+".json"));
            catalogJson=File.ReadAllText(Path.Combine(root,"Configs",extended?"MaritimeV12/object_catalog.json":collection?"MaritimeV1/object_catalog.json":"object_catalog.json"));
            profile=JsonUtility.FromJson<ScenarioProfile>(profileJson);
            var catalog=JsonUtility.FromJson<MaritimeCatalog>(catalogJson);
            Require(catalog.version==1 && catalog.types.Length>=24,"catalog version or length");
            types=catalog.types.ToDictionary(t=>t.type);
            foreach(var t in types.Values)
                Require(ObjectRegistry.Positive(t.size) && new[]{"blocked","advisory","zone"}.Contains(t.policy)
                    && ColorUtility.TryParseHtmlString(t.color,out _),"invalid catalog type "+t.type);
            var s=profile;
            Require(s.version==1 && s.id==key && s.seed!=0 && s.areaMeters>20 && s.areaMeters<=1200
                && (collection?s.targetCount==0:s.targetCount>0) && s.targetCount<=100 && s.scatterCount>=0 && s.scatterCount<=500
                && s.speed>=0 && s.laneSpacing>0 && s.hullRadius>=3 && s.clearance>=0
                && s.minTargetDistance>=0 && s.maxTargetDistance>s.minTargetDistance
                && s.scatterHalfWidth>0 && s.scatterHalfDepth>0 && s.targetMotion==(collection?"dynamic_traffic":"stationary")
                && s.sunIntensity>=0 && s.waveWeight>=0 && s.visibilityMeters>0
                && new[]{"Easy","Medium","Hard","Extreme"}.Contains(s.difficulty)
                && new[]{"uniform","clustered","corridor"}.Contains(s.distribution)
                && s.pieces!=null && s.scatterTypes.Length>0,"invalid profile "+key);
            var search=m.search;
            search.seed=s.seed; search.areaMeters=s.areaMeters; search.targetCount=s.targetCount;
            search.minObstacles=search.maxObstacles=s.scatterCount+s.pieces.Length;
            for(int i=0;i<3;i++){
                var b=m.usvs[i];
                b.start=new Vector3((i-1)*s.laneSpacing,b.start.y,s.startZ);
                b.headingDeg=0; b.speedMetersPerSecond=s.speed;
            }
            registry=new ObjectRegistry{generator=extended?"MaritimeV1.2":collection?"MaritimeV1":"P1.1",scenario_id=key,seed=s.seed,area_m=s.areaMeters,difficulty=s.difficulty,
                distribution=s.distribution,hull_radius_m=s.hullRadius,clearance_m=s.clearance};
        }

        public void SetSeed(int seed)
        {
            Require(seed!=0 && registry.objects.Count==0,"invalid seed override");
            registry.seed=profile.seed=mission.search.seed=seed;
        }

        static float Offset(System.Random rng,float half)=>(float)(rng.NextDouble()*2-1)*half;

        MaritimeObject Make(string type,bool target,Vector3 position,float yaw,ScenarioPiece piece=null)
        {
            Require(types.TryGetValue(type,out var t),"unknown object type "+type);
            Require(t.visual!="pending","visual resource not approved: "+type);
            var size=t.size;
            if(piece!=null){
                Require(piece.width>=0 && piece.height>=0 && piece.depth>=0 && piece.jitterX>=0 && piece.jitterZ>=0,
                    "negative geometry dimensions");
                if(piece.width>0)size.x=piece.width;
                if(piece.height>0)size.y=piece.height;
                if(piece.depth>0)size.z=piece.depth;
            }
            if(t.visual=="wamv")Require(size==new Vector3(2.6f,1.5f,5.2f) && t.policy=="blocked","invalid vessel footprint");
            string id=target?$"Target_{targets+1:00}":$"Obstacle_{obstacles+1:00}";
            position.y=t.visual=="wamv"?-.06f : t.visual=="reef"? -size.y*.5f-.2f : size.y*.35f;
            // Transform a local box into its conservative world-axis projection.
            float c=Mathf.Abs(Mathf.Cos(yaw*Mathf.Deg2Rad)),s=Mathf.Abs(Mathf.Sin(yaw*Mathf.Deg2Rad));
            var extent=new Vector3(c*size.x+s*size.z,size.y,s*size.x+c*size.z);
            return new MaritimeObject{object_id=id, physical_instance_id=string.IsNullOrWhiteSpace(piece?.instanceId)?
                $"{profile.id}-{profile.seed}-{id}":piece.instanceId,object_type=t.type,category=t.category,
                kind=target?"target":"obstacle",visual=t.visual,color=t.color,movable=t.mobility!="fixed" && t.mobility!="region",
                motion_state=t.mobility=="region"?"region":"stationary",navigation=t.policy,
                collider=t.mobility=="region"?"trigger":"box",ground_truth_ref="GroundTruth/objects.jsonl#"+id,
                position=position,size=extent,local_size=size,heading=yaw,
                collider_center=position+(t.visual=="wamv"?Vector3.up*.65f:Vector3.zero)};
        }

        public void Generate()
        {
            Require(registry.objects.Count==0,"already generated");
            var p=profile;
            layoutRandom=new System.Random(p.seed);
            targetRandom=new System.Random(unchecked(p.seed*7919+17));
            WaterwayMap.CheckFleet(mission,p.hullRadius+p.clearance);
            foreach(var spec in p.pieces){
                var pos=new Vector3(spec.x+Offset(layoutRandom,spec.jitterX),0,spec.z+Offset(layoutRandom,spec.jitterZ));
                var item=Make(spec.type,false,pos,spec.heading,spec);
                registry.Add(item,mission);
                obstacles++;
            }
            for(int i=0;i<p.targetCount;i++) Place(true);
            for(int i=0;i<p.scatterCount;i++) Place(false);
        }

        void Place(bool target)
        {
            var p=profile;
            var rng=target?targetRandom:layoutRandom;
            string type=target?"usv":p.scatterTypes[rng.Next(p.scatterTypes.Length)];
            string reason="target distance";
            for(int attempt=0;attempt<1500;attempt++){
                float x=Offset(rng,p.scatterHalfWidth),z=Offset(rng,p.scatterHalfDepth);
                if(p.distribution=="clustered" && !target){
                    x=x*.34f+Mathf.Sign(x)*.52f*p.scatterHalfWidth;
                    z=z*.42f+Mathf.Sign(z)*.48f*p.scatterHalfDepth;
                }
                if(p.distribution=="corridor" && !target)
                    x=Mathf.Sign(x)*(.58f*p.scatterHalfWidth+.42f*Mathf.Abs(x));
                var pos=new Vector3(x,0,z);
                if(target){
                    float distance=mission.usvs.Min(b=>Vector2.Distance(new Vector2(x,z),new Vector2(b.start.x,b.start.z)));
                    if(distance<p.minTargetDistance || distance>p.maxTargetDistance)continue;
                }
                var item=Make(type,target,pos,(float)rng.NextDouble()*360f);
                reason=registry.Conflict(item,mission);
                if(reason!=null)continue;
                registry.Add(item,mission);
                if(target)targets++;else obstacles++;
                return;
            }
            throw new InvalidDataException($"P1 {p.id} seed {p.seed}: cannot place {type}, last constraint: {reason}");
        }

        public void ApplyEnvironment(Camera overview)
        {
            RenderSettings.fog=profile.visibilityMeters<1200;
            if(!RenderSettings.fog)return;
            overview.gameObject.AddComponent<OverviewFogScope>();
            RenderSettings.fogMode=FogMode.Linear;
            RenderSettings.fogColor=new Color(.66f,.73f,.78f);
            RenderSettings.fogStartDistance=profile.visibilityMeters*.15f;
            RenderSettings.fogEndDistance=profile.visibilityMeters;
        }

        public void Archive(string directory)
        {
            Directory.CreateDirectory(Path.Combine(directory,"GroundTruth"));
            Directory.CreateDirectory(Path.Combine(directory,"Task"));
            File.WriteAllLines(Path.Combine(directory,"Task","role_assignment.jsonl"),
                mission.usvs.Select(b=>JsonUtility.ToJson(new Assignment{usv_id=b.id,role_id=b.role})));
            File.WriteAllText(Path.Combine(directory,"navigation.json"),JsonUtility.ToJson(WaterwayMap.Summarize(registry),true));
            File.WriteAllText(Path.Combine(directory,"scenario.json"),JsonUtility.ToJson(profile,true));
            File.WriteAllText(Path.Combine(directory,"scenario_source.json"),profileJson);
            File.WriteAllText(Path.Combine(directory,"object_catalog.json"),catalogJson);
            File.WriteAllText(Path.Combine(directory,"waterway.json"),JsonUtility.ToJson(registry,true));
            File.WriteAllLines(Path.Combine(directory,"GroundTruth","objects.jsonl"),
                registry.objects.Select(o=>JsonUtility.ToJson(o)));
        }
        [Serializable] private class Assignment{ public string usv_id,role_id; }
    }
}
