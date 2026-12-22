using UnityEditor;
using UnityEngine;
using UnityEngine.SceneManagement;
using System;
using System.IO;

namespace HmrUsv {
    [InitializeOnLoad]
    internal static class Role14PortMenu {
        const string View="HMR14.view",Port="HMR14.port",Pair="HMR14.pair",Shot="HMR14.shot";
        static Role14PortMenu(){
            EditorApplication.update+=Watch;
            EditorApplication.playModeStateChanged+=Transition;
        }
        [MenuItem("HMR-USV/Role14 Port/Collection", false, 11)]
        static void Collect()=>Run("Collection",false);
        [MenuItem("HMR-USV/Role14 Port/Demo", false, 12)]
        static void Demo()=>Run("Demo",false);
        [MenuItem("HMR-USV/Role14 Port/Debug", false, 13)]
        static void DebugRun()=>Run("Debug",false);
        [MenuItem("HMR-USV/Role14 Port/Compare A and B", false, 31)]
        static void Compare()=>Run("Baseline",true);
        [MenuItem("HMR-USV/Role14 Port/E1 - S02 High Detail Collection", false, 30)]
        static void E1()=>Run("Collection",false,true);
        [MenuItem("HMR-USV/Role14 Port/E2 - S02 Dense Harbor Collection", false, 10)]
        static void E2()=>Run("Collection",false,false,true);
        [MenuItem("HMR-USV/Role14 Port/E3-C - S02 Role Capture", false, 9)]
        static void E3C()=>Run("Collection",false,false,true,true);
        [MenuItem("HMR-USV/Role14 Port/F2 - S02 Recovery 60s %#F8", false, 8)]
        static void Recovery()=>Run("Collection",false,false,true,true,true);
        static void Run(string mode,bool pair,bool highDetail=false,bool denseHarbor=false,bool roleCapture=false,bool recovery=false){
            var s=SceneManager.GetActiveScene();
            if(EditorApplication.isPlayingOrWillChangePlaymode||s.path!="Assets/Scenes/MainOcean.unity"||s.isDirty||SceneManager.sceneCount!=1){
                Debug.LogWarning("Role14 requires clean MainOcean in edit mode.");return;
            }
            SessionState.SetBool("HMR14.F2",recovery);
            SessionState.SetBool("HMR14.E1",highDetail);
            SessionState.SetBool("HMR14.E2",denseHarbor);
            SessionState.SetBool("HMR14.E3C",roleCapture);
            SessionState.SetString(View,mode);SessionState.SetBool(Port,true);
            SessionState.SetBool(Pair,pair);SessionState.SetBool(Shot,false);
            Debug.Log("Role14 starting "+mode);
            EditorApplication.EnterPlaymode();
        }
        static void Transition(PlayModeStateChange state){
            if(state!=PlayModeStateChange.EnteredEditMode||!SessionState.GetBool(Port,false))return;
            EditorApplication.update-=Watch;
            EditorApplication.update+=Watch;
            bool next=SessionState.GetBool("HMR14.next",false);
            SessionState.EraseBool("HMR14.next");SessionState.EraseBool(Port);
            SessionState.EraseBool("HMR14.F2");
            SessionState.EraseBool("HMR14.E3C");SessionState.EraseBool("HMR14.E2");SessionState.EraseBool("HMR14.E1");SessionState.EraseBool(Pair);SessionState.EraseString(View);
            if(next)EditorApplication.delayCall+=()=>Run("Collection",true);
        }
        static void Watch(){
            if(Application.isBatchMode||EditorApplication.isCompiling||EditorApplication.isUpdating)return;
            if(!EditorApplication.isPlaying || !EditorApplication.isPlayingOrWillChangePlaymode || !SessionState.GetBool(Port,false))return;
            var r=UnityEngine.Object.FindFirstObjectByType<MissionRunner>();
            if(!r)return;
            if(SessionState.GetBool(Pair,false)&&!SessionState.GetBool(Shot,false)&&Time.timeSinceLevelLoad>9&&r.MissionDirectory!=null){
                SessionState.SetBool(Shot,true);
                ScreenCapture.CaptureScreenshot(Path.Combine(r.MissionDirectory,"GameView.png"));
            }
            if(!r.Ended)return;
            if(r.Completed&&SessionState.GetBool(Pair,false)&&SessionState.GetString(View,"")=="Baseline")
                SessionState.SetBool("HMR14.next",true);
            // Watch can run again before the transition completes.
            EditorApplication.update-=Watch;
            EditorApplication.ExitPlaymode();
        }
    }
}
