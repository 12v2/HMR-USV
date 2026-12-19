using System;
using System.IO;
using System.Linq;
using UnityEngine;

namespace HmrUsv
{
    [Serializable] internal class MaritimeLibrary
    {
        [Serializable] internal class Visual { public string id,mesh,appearance; public float width,length,height; }
        [Serializable] internal class Hull { public string id; public float length,width; }
        [Serializable] internal class Drive { public string id; public float acceleration,maxSpeed,maxTurnDeg; }
        [Serializable] internal class Entry { public string type,visual,hull,drive; }
        public Visual[] visuals;
        public Hull[] hulls;
        public Drive[] drives;
        public Entry[] entries;

        public void SetVisualSizes(DynamicConfig config){
            foreach(var t in config.types){
                var id=entries.Single(e=>e.type==t.obstacle_type).visual;
                var g=visuals.Single(x=>x.id==id);
                t.visualSize=new Vector3(g.width,g.height,g.length);
            }
        }
        public static string Bind(SeaProfile profile,string file,out MaritimeLibrary library){
            var catalog=JsonUtility.FromJson<MaritimeLibrary>(File.ReadAllText(Path.Combine(profile.root,"library.json")));
            library=catalog;
            var c=JsonUtility.FromJson<DynamicConfig>(file);
            c.types=c.scenarios.Single().obstacles.Select(s=>s.type).Distinct().Select(id=>{
                var e=catalog.entries.Single(v=>v.type==id);
                var g=catalog.visuals.Single(v=>v.id==e.visual);
                var h=catalog.hulls.Single(v=>v.id==e.hull);
                var d=catalog.drives.Single(v=>v.id==e.drive);
                if(g.height<=0 || g.width<=0 || g.length<=0 || g.width>h.width || g.length>h.length)
                    throw new InvalidDataException("Visual exceeds physical envelope "+id);
                return new DynamicType{obstacle_type=id,appearance=g.appearance,visual_asset=g.mesh,
                    height=g.height,width=h.width,length=h.length,collision_profile="circumscribed_disk",
                    maxSpeed=d.maxSpeed,maxTurnDeg=d.maxTurnDeg,acceleration=d.acceleration};
            }).ToArray();
            return JsonUtility.ToJson(c,true);
        }
    }

    [Serializable] internal class BridgeDecks
    {
        [Serializable] internal class Deck {
            public string scenario,asset,id;
            public float x,z,span,width,clearance,height;
        }
        public Deck[] spans;
        public static void Install(SeaProfile scene,ScenarioBuilder world,MaritimeView renderer,DynamicObstacle[] traffic){
            var source=JsonUtility.FromJson<BridgeDecks>(File.ReadAllText(Path.Combine(scene.root,"clearances.json")));
            foreach(var b in source.spans.Where(x=>x.scenario==scene.scenario)){
                var piers=world.registry.objects.Where(o=>o.object_type=="pier" && Mathf.Abs(o.position.z-b.z)<.2f).ToArray();
                if(piers.Length!=2 || piers.Any(p=>Mathf.Abs(p.position.x-b.x)>b.span/2 || p.position.y+p.size.y/2<b.clearance)
                   || b.clearance<5 || traffic.Any(t=>t.type.height+1>b.clearance))
                    throw new InvalidDataException("Bridge air draft / support failed "+b.id);
                renderer.Spawn(new MaritimeObject{object_id=b.id,object_type="bridge_deck",kind="overhead",visual="library/"+b.asset,
                    local_size=new Vector3(b.span,b.height,b.width),position=new Vector3(b.x,b.clearance+b.height/2,b.z),collider="box"});
            }
        }
    }
}
