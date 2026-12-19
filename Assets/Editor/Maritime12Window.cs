using UnityEditor;
using UnityEngine;
using UnityEngine.SceneManagement;

namespace HmrUsv
{
    public sealed class Maritime12Window : EditorWindow
    {
        static readonly string[] Areas = { "S01 开阔海域", "S02 商业港口", "S03 渔业港口", "S04 狭窄航道",
            "S05 沿海岛礁", "S06 工业港区", "S07 海上风电场", "S08 多船交通区", "S09 搜索救援区域", "S10 复杂海况" };
        static readonly string[] Presets = { "survey", "5min", "15min", "30min" };
        static readonly string[] Durations = { "32 秒   原始相机", "5 分钟   长时", "15 分钟   长时", "30 分钟   长时" };
        string Key => "HMR-USV.profile." + Application.dataPath;
        string Selection => "Sea12_" + Areas[area].Substring(0,3) + "_" + Presets[duration];
        int area, duration;

        [MenuItem("HMR-USV/Scene Dataset/Maritime V1.2")]
        public static void Open() => GetWindow<Maritime12Window>("Maritime V1.2");

        void OnEnable()
        {
            minSize = new Vector2(390, 280);
            var selected = EditorPrefs.GetString(Key, "mission").Split('_');
            if (selected.Length != 3 || selected[0] != "Sea12") return;
            area = Mathf.Max(0, System.Array.FindIndex(Areas, x => x.StartsWith(selected[1])));
            duration = Mathf.Max(0, System.Array.IndexOf(Presets, selected[2]));
        }

        string rawFolder;
        void OnFocus() => rawFolder = null;
        void OnGUI()
        {
            if (string.IsNullOrEmpty(rawFolder))
            {
                try { rawFolder = System.IO.Path.Combine(StoragePaths.Load().Raw, "MaritimeV12"); }
                catch (System.Exception ex) { EditorGUILayout.HelpBox(ex.Message, MessageType.Error); return; }
            }
            EditorGUILayout.LabelField("采集目录  " + rawFolder, EditorStyles.wordWrappedLabel);
            EditorGUILayout.Space(8);
            EditorGUILayout.LabelField("HMR-USV   /   多角色海事采集", EditorStyles.boldLabel);
            EditorGUILayout.LabelField("当前播放配置", EditorPrefs.GetString(Key, "mission"));
            area = EditorGUILayout.Popup("海域", area, Areas);
            duration = EditorGUILayout.Popup("仿真时长", duration, Durations);
            EditorGUILayout.HelpBox(duration == 0
                ? "保留场景原始相机规格。前 18 秒执行航行任务，之后驻留观测。"
                : "长时档降低 RGB 分辨率与帧率，保留 GPS、IMU 频率。前 18 秒执行航行任务，之后驻留观测。建议先采集 5 分钟并核对磁盘空间。", MessageType.Info);
            bool ocean = SceneManager.GetActiveScene().name == "MainOcean";
            if (!ocean) EditorGUILayout.HelpBox("先打开 Assets/Scenes/MainOcean.unity。", MessageType.Warning);
            using (new EditorGUI.DisabledScope(EditorApplication.isPlayingOrWillChangePlaymode || EditorApplication.isCompiling))
            {
                using (new EditorGUI.DisabledScope(!ocean))
                    if (GUILayout.Button("选择并开始采集", GUILayout.Height(32)))
                    {
                        EditorPrefs.SetString(Key, Selection);
                        EditorApplication.isPlaying = true;
                    }
                if (GUILayout.Button("恢复原始 mission 配置")) EditorPrefs.SetString(Key, "mission");
                if (GUILayout.Button("打开 Maritime V1 配置")) SeaCollectionWindow.Open();
            }
        }
    }
}
