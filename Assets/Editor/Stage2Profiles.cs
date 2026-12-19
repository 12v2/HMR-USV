using System.IO;
using UnityEditor;
using UnityEngine;
namespace HmrUsv
{
    internal static class Stage2Profiles
    {
        const string Menu="HMR-USV/Next Play Mode/";
        static void Select(string profile)
        {
            EditorPrefs.SetString("HMR-USV.profile."+Application.dataPath,profile);
            Debug.Log("Next MainOcean profile: "+profile);
        }
        // Batch entry point for regression checks using the real Unity JSON parser.
        public static void CheckMissionProfiles()
        {
            var directory = Path.Combine(Application.dataPath, "..", "Configs");
            string baseline = File.ReadAllText(Path.Combine(directory, "mission.json"));
            void Check(bool ok, string message)
            {
                if (!ok) throw new InvalidDataException(message);
            }

            var search = MissionConfig.Parse(baseline).search;
            Check(search != null && search.trial == null, "Baseline must run as an ordinary search.");
            // Rename the existing field so the optional-object cases can use the same boat config.
            string fixture = baseline.Replace("\"search\"", "\"originalSearch\"");
            Check(MissionConfig.Parse(fixture).search == null, "Missing search must stay absent.");
            string WithTrial(string value) => fixture.Insert(fixture.IndexOf('{') + 1,
                "\"search\":{\"trial\":" + value + "},");
            Check(MissionConfig.Parse(WithTrial("null")).search.trial == null, "Null trial must stay absent.");
            Check(MissionConfig.Parse(WithTrial("{}")).search.trial != null,
                "An explicitly empty trial must reach role validation.");
            foreach (var group in new[] { "A", "B", "C" })
            {
                var json = File.ReadAllText(Path.Combine(directory, $"handoff-{group}.json"));
                var trial = MissionConfig.Parse(json).search?.trial;
                Check(trial?.roleGroup == group && trial.targets.Length > 0,
                    $"Handoff {group} must retain its role group and targets.");
            }
            Debug.Log("HMR-USV mission profile checks passed.");
        }

        [MenuItem(Menu+"Baseline")] static void Baseline()=>Select("mission");
        [MenuItem(Menu+"P2d/D01 Crossing")] static void Dynamic1()=>Select("P2d_D01");
        [MenuItem(Menu+"P2d/D02 Reciprocal traffic")] static void Dynamic2()=>Select("P2d_D02");
        [MenuItem(Menu+"P2d/D03 Overtaking")] static void Dynamic3()=>Select("P2d_D03");
        [MenuItem(Menu+"P2d/D04 Harbor crossings")] static void Dynamic4()=>Select("P2d_D04");
        [MenuItem(Menu+"P2d/D05 Sudden turn")] static void Dynamic5()=>Select("P2d_D05");
        [MenuItem(Menu+"P2d/D06 Sudden entry")] static void Dynamic6()=>Select("P2d_D06");
        [MenuItem(Menu+"P2d/D07 Channel encounter")] static void Dynamic7()=>Select("P2d_D07");
        [MenuItem(Menu+"P2d/D08 Dense traffic")] static void Dynamic8()=>Select("P2d_D08");
        [MenuItem(Menu+"P2a/Three control modes - S01")] static void MotionDemo()=>Select("P2a_S01");
        [MenuItem(Menu+"P2b/S01 Curves and arcs")] static void Curves()=>Select("P2b_S01");
        [MenuItem(Menu+"P2b/S02 Harbor transit")] static void Transit()=>Select("P2b_S02");
        [MenuItem(Menu+"P2b/S04 Narrow channel")] static void Narrow()=>Select("P2b_S04");
        [MenuItem(Menu+"P2c/S01 Global planning")] static void PlanSea()=>Select("P2c_S01");
        [MenuItem(Menu+"P2c/S02 Harbor detour")] static void PlanHarbor()=>Select("P2c_S02");
        [MenuItem(Menu+"P2c/S04 Channel transit")] static void PlanChannel()=>Select("P2c_S04");
        [MenuItem(Menu+"P1/S01 Open sea")] static void OpenSea()=>Select("P1_S01");
        [MenuItem(Menu+"P1/S02 Commercial harbor")] static void Harbor()=>Select("P1_S02");
        [MenuItem(Menu+"P1/S03 Coastal islands")] static void Coast()=>Select("P1_S03");
        [MenuItem(Menu+"P1/S04 Narrow channel")] static void Channel()=>Select("P1_S04");
        [MenuItem(Menu+"P1/S05 Vessel concentration")] static void Fleet()=>Select("P1_S05");
        [MenuItem(Menu+"P1/S06 Mixed obstacles")] static void Obstacles()=>Select("P1_S06");
        [MenuItem(Menu+"P1/S07 Rough weather")] static void Rough()=>Select("P1_S07");
        [MenuItem(Menu+"P1/S08 Mixed waters")] static void Mixed()=>Select("P1_S08");
        [MenuItem(Menu+"Shared observation")] static void Overlap()=>Select("overlap");
        [MenuItem(Menu+"Occlusion and reappearance")] static void Occlusion()=>Select("occlusion");
        [MenuItem(Menu+"Handoff - group A")] static void GroupA()=>Select("handoff-A");
        [MenuItem(Menu+"Handoff - group B")] static void GroupB()=>Select("handoff-B");
        [MenuItem(Menu+"Handoff - group C")] static void GroupC()=>Select("handoff-C");
    }
}
