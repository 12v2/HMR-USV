using UnityEditor;
using UnityEngine;
using UnityEngine.SceneManagement;
namespace HmrUsv
{
    public sealed class SeaCollectionWindow : EditorWindow
    {
        readonly string[] choices={"S01 开阔海域","S02 商业港口","S03 渔业港口","S04 狭窄航道","S05 沿海岛礁","S06 工业港区","S07 海上风电场","S08 多船交通区","S09 搜索救援区域","S10 复杂海况"};
        int index;
        string Key=>"HMR-USV.profile."+Application.dataPath;
        [MenuItem("HMR-USV/Scene Dataset/Maritime V1")]
        public static void Open()=>GetWindow<SeaCollectionWindow>("Maritime V1");
        string rawFolder;
        void OnFocus() => rawFolder = null;
        void OnGUI()
        {
            if (string.IsNullOrEmpty(rawFolder))
            {
                try { rawFolder = System.IO.Path.Combine(StoragePaths.Load().Raw, "MaritimeV1"); }
                catch (System.Exception ex) { EditorGUILayout.HelpBox(ex.Message, MessageType.Error); return; }
            }
            EditorGUILayout.LabelField("采集目录  " + rawFolder, EditorStyles.wordWrappedLabel);
            EditorGUILayout.LabelField("HMR-USV   /   三艇数据采集",EditorStyles.boldLabel);
            EditorGUILayout.LabelField("当前配置",EditorPrefs.GetString(Key,"mission"));
            index=EditorGUILayout.Popup("海域",index,choices);
            EditorGUILayout.HelpBox("仅用于 MainOcean。每次播放写入独立航次，保存三艇第一视角、俯视图和几何标注。",MessageType.Info);
            using(new EditorGUI.DisabledScope(EditorApplication.isPlayingOrWillChangePlaymode)){
                if(GUILayout.Button("选择此配置"))EditorPrefs.SetString(Key,"Sea_"+choices[index].Substring(0,3));
                using(new EditorGUI.DisabledScope(SceneManager.GetActiveScene().name!="MainOcean"))
                    if(GUILayout.Button("选择并开始采集")){
                        EditorPrefs.SetString(Key,"Sea_"+choices[index].Substring(0,3));
                        EditorApplication.isPlaying=true;
                    }
                if(GUILayout.Button("恢复原始 mission 配置"))EditorPrefs.SetString(Key,"mission");
            }
        }
    }
}
