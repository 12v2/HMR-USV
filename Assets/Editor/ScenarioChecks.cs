using System;
using System.IO;
using System.Linq;
using UnityEngine;

namespace HmrUsv
{
    public static class ScenarioChecks
    {
        static void Assert(bool ok,string why){ if(!ok)throw new InvalidDataException(why); }
        static void Reject(Action action,string expected)
        {
            try {action();}
            catch(InvalidDataException ex) when(ex.Message.Contains(expected)){return;}
            throw new Exception("Did not reject "+expected);
        }
        public static void Run()
        {
            Stage2Profiles.CheckMissionProfiles();
            string root=Path.GetFullPath(Path.Combine(Application.dataPath,".."));
            string json=File.ReadAllText(Path.Combine(root,MissionConfig.RelativePath));
            MissionConfig Base()=>MissionConfig.Parse(json);
            for(int i=1;i<=8;i++){
                string id=$"S{i:00}";
                string last=null;
                for(int seed=0;seed<3;seed++){
                    string snapshot=null;
                    for(int pass=0;pass<2;pass++){
                        var m=Base();
                        var b=new ScenarioBuilder(root,id,m);
                        // Seed override is applied before any positions are generated.
                        b.SetSeed(b.profile.seed+seed);
                        b.Generate();
                        var replay=MissionConfig.Parse(m.ToReplayJson());
                        Assert(replay.search.trial==null && replay.search.seed==b.profile.seed,"mission round trip");
                        var all=b.registry.objects;
                        if(pass==0)Assert(WaterwayMap.Summarize(b.registry).south_to_north,"no connected passage "+id);
                        Assert(all.Count==m.search.targetCount+m.search.minObstacles,"counts");
                        Assert(all.Select(o=>o.physical_instance_id).Distinct().Count()==all.Count,"identity");
                        Assert(all.All(o=>!o.Blocks || !WaterwayMap.HitsRoute(m,o.Footprint,4)),"route");
                        string current=JsonUtility.ToJson(b.registry);
                        if(pass==0)snapshot=current; else Assert(current==snapshot,"unstable layout");
                        string pos=JsonUtility.ToJson(all.First(o=>o.kind=="target").position);
                        if(pass==1){Assert(pos!=last,"seed had no effect");last=pos;}
                    }
                }
                Debug.Log("P1 CHECK "+id+" three seeds x two runs passed");
            }
            var cfg=Base();
            var scene=new ScenarioBuilder(root,"S04",cfg);
            scene.Generate();
            var reg=scene.registry;
            var cut=new MaritimeObject{object_id="test",physical_instance_id="cut",navigation="blocked",size=Vector3.one};
            Reject(()=>reg.Add(cut,cfg),"obstructed route");
            cut.position=Vector3.right*230;
            Reject(()=>reg.Add(cut,cfg),"outside boundary");
            cut.position=Vector3.right*150;
            Reject(()=>reg.Add(cut,cfg),"overlap");
            cut.object_id=reg.objects[0].object_id;
            Reject(()=>reg.Add(cut,cfg),"duplicate");
            var bad=new ScenarioBuilder(root,"S04",Base());
            bad.profile.pieces.First(p=>p.type=="pier").width=50;
            Reject(()=>bad.Generate(),"obstructed route");
            var boats=cfg.usvs;
            boats[0].start=Vector3.zero;boats[1].start=new Vector3(-20,0,20);
            boats[1].headingDeg=90;cfg.durationSeconds=6;
            Assert(WaterwayMap.HitsRoute(cfg,WaterwayMap.Box(new Vector3(0,0,10),Vector3.one),4),"P0 stationary");
            Reject(()=>WaterwayMap.CheckFleet(cfg,4),"Simultaneous hull conflict");
            boats[1].start=new Vector3(-80,0,20);
            WaterwayMap.CheckFleet(cfg,4);
            boats[0].start=Vector3.forward*198;
            Reject(()=>WaterwayMap.CheckFleet(cfg,4),"outside waterway");
            Debug.Log("P1 CHECK PASS safety probes and legacy profiles");
        }
    }
}
