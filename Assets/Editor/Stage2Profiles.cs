using System.IO;
using UnityEditor;
using UnityEngine;
namespace HmrUsv
{
    internal sealed class Stage2Profiles : EditorWindow
    {
        const string ProfilePrefix = "HMR-USV.profile.";
        static readonly (string label, string key)[] Profiles =
        {
            ("Baseline", "mission"),
            ("P2d  ·  D01 Crossing", "P2d_D01"),
            ("P2d  ·  D02 Reciprocal traffic", "P2d_D02"),
            ("P2d  ·  D03 Overtaking", "P2d_D03"),
            ("P2d  ·  D04 Harbor crossings", "P2d_D04"),
            ("P2d  ·  D05 Sudden turn", "P2d_D05"),
            ("P2d  ·  D06 Sudden entry", "P2d_D06"),
            ("P2d  ·  D07 Channel encounter", "P2d_D07"),
            ("P2d  ·  D08 Dense traffic", "P2d_D08"),
            ("P2a  ·  Three control modes - S01", "P2a_S01"),
            ("P2b  ·  S01 Curves and arcs", "P2b_S01"),
            ("P2b  ·  S02 Harbor transit", "P2b_S02"),
            ("P2b  ·  S04 Narrow channel", "P2b_S04"),
            ("P2c  ·  S01 Global planning", "P2c_S01"),
            ("P2c  ·  S02 Harbor detour", "P2c_S02"),
            ("P2c  ·  S04 Channel transit", "P2c_S04"),
            ("P1  ·  S01 Open sea", "P1_S01"),
            ("P1  ·  S02 Commercial harbor", "P1_S02"),
            ("P1  ·  S03 Coastal islands", "P1_S03"),
            ("P1  ·  S04 Narrow channel", "P1_S04"),
            ("P1  ·  S05 Vessel concentration", "P1_S05"),
            ("P1  ·  S06 Mixed obstacles", "P1_S06"),
            ("P1  ·  S07 Rough weather", "P1_S07"),
            ("P1  ·  S08 Mixed waters", "P1_S08"),
            ("Shared observation", "overlap"),
            ("Occlusion and reappearance", "occlusion"),
            ("Handoff - group A", "handoff-A"),
            ("Handoff - group B", "handoff-B"),
            ("Handoff - group C", "handoff-C"),
        };
        static readonly string[] Labels = System.Array.ConvertAll(Profiles, item => item.label);
        [SerializeField] int selected;

        [MenuItem("HMR-USV/Advanced/Next Play Mode")]
        static void OpenProfiles()
        {
            var win = GetWindow<Stage2Profiles>("历史航行预设");
            win.minSize = new Vector2(360, 165);
            var key = EditorPrefs.GetString(ProfilePrefix + Application.dataPath, "mission");
            win.selected = System.Array.FindIndex(Profiles, item => item.key == key);
        }

        void OnGUI()
        {
            string current = EditorPrefs.GetString(ProfilePrefix + Application.dataPath, "mission");
            EditorGUILayout.LabelField("当前预设", current);
            EditorGUILayout.HelpBox("选择历史任务并应用后，下次普通播放沿用该配置。此窗口不会直接开始采集。", MessageType.Info);
            selected = EditorGUILayout.Popup(selected, Labels);
            using (new EditorGUI.DisabledScope(selected < 0 || selected >= Profiles.Length ||
                                              EditorApplication.isPlayingOrWillChangePlaymode))
                if (GUILayout.Button("应用到下次播放")) Select(Profiles[selected].key);
        }
        static void Select(string profile)
        {
            EditorPrefs.SetString(ProfilePrefix + Application.dataPath,profile);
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
    }
}
