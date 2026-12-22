using System;
using System.IO;
using UnityEngine;
using UnityEditor;

namespace HmrUsv
{
    public static class StorageChecks
    {
        static void Require(bool condition, string msg)
        {
            if (!condition) throw new InvalidDataException(msg);
        }

        [MenuItem("HMR-USV/Advanced/Check storage paths")]
        public static void Run()
        {
            Require(!EditorApplication.isPlayingOrWillChangePlaymode,"Exit Play mode first");
            var config = StoragePaths.Load();
            Require(Directory.Exists(config.Raw), "Storage unavailable");
            string folder = Path.GetFullPath(Path.Combine(Application.dataPath, "..", "Configs"));
            int count=0;
            foreach (var file in Directory.GetFiles(folder, "*.json"))
            {
                string text=File.ReadAllText(file);
                if (!text.TrimStart().StartsWith("{") || !text.Contains("\"collectionRoot\"")) continue;
                var mission=MissionConfig.Parse(text);
                Require(mission.collectionRoot==config.Raw && mission.usvs.Length==3, file);
                Require(MissionConfig.Parse(mission.ToReplayJson()).collectionRoot==mission.collectionRoot, "Replay path");
                count++;
            }
            Require(count>=7,"Missing mission profiles");
            string test=config.Collection("@raw/Validation/Stage2Validation/Raw");
            Require(config.Collection(test)==test, "Round-trip failure");
            Require(config.Experiment("@experiments/Reports")==Path.Combine(config.Experiments,"Reports"),"Report path");
            foreach (string invalid in new[]{"@raw/../escape","@models","@raw//child","@raw/CON","@raw/abc.","@raw/b:c",config.Experiments})
            {
                bool denied=false;
                try {config.Collection(invalid);}catch(InvalidDataException){denied=true;}
                Require(denied, "Unsafe path accepted "+invalid);
            }
            string next=Path.Combine(config.root,"AlternateRoot");
            config.root=next;
            Require(config.Collection("@raw/MaritimeV12/S08")==Path.Combine(next,config.raw,"MaritimeV12","S08"),"Relocation failed");
            Debug.Log("HMR STORAGE CHECK PASS profiles="+count+" original="+StoragePaths.Load().Raw+" no Play Mode");
        }
    }
}

