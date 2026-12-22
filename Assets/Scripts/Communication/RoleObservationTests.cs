#if UNITY_EDITOR
using System;
using UnityEngine;

namespace HmrUsv
{
    internal sealed partial class RoleChannel
    {
        // Opt-in, isolated rule checks. No scene objects, journals or simulation state are used.
        [RuntimeInitializeOnLoadMethod(RuntimeInitializeLoadType.BeforeSceneLoad)]
        static void CheckObservationRules()
        {
            if (!Application.isBatchMode || Array.IndexOf(Environment.GetCommandLineArgs(), "-hmrCheckObservation") < 0) return;
            var options = new PortOptions { coastTicks=50, lostTicks=300 };
            var contact = new Cue { x=1, z=3, vx=2, sample=100 };
            var a = new Agent { cue=contact, priorFix=contact, priorLocal="USV_03-L10", stage=2 };
            var hit = new Hit { pos=new Vector2(2,3), vel=new Vector2(2,0), sample=125 };
            void Require(bool condition, string name)
            {
                if (!condition) throw new InvalidOperationException("Role14 observation test failed: "+name);
            }
            Require(a.SameTrack(hit,50),"repeat request");
            a.reports[0]=contact;
            Require(a.Recent(hit,600,10),"report cooldown");
            hit.pos=new Vector2(32,3);
            Require(!a.SameTrack(hit,50) && !a.Recent(hit,600,10),"different contact");
            a.stage=1; a.requestTick=110;
            Require(!Gap(a,170,options) && a.stage==1 && a.state=="RECEIVE_TRACK_REQUEST","acquisition is not loss");
            a.local=a.priorLocal;
            Confirm(a,18,true);
            Require(a.state!="ACQUIRE_TARGET" && a.stage==2,"track continuity across new task");
            Require(!Gap(a,120,options) && a.state=="PREDICT_CONTACT","coast");
            Require(Gap(a,150,options) && a.stage==3,"loss notice");
            Require(!Gap(a,160,options) && a.state=="SEARCH_LAST_BEARING","sweep without duplicate notice");
            Confirm(a,18,true);
            Require(a.state=="REACQUIRE" && a.stage==2 && a.local=="USV_03-L10","reacquisition");
            Require(!Gap(a,401,options) && a.state=="TRACK_FAILED" && a.stage==6,"expired");
            Debug.Log("Role14 observation rule checks passed (10)");
        }
    }
}
#endif
