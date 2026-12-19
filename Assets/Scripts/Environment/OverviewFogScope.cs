using UnityEngine;

namespace HmrUsv
{
    // Built-in camera callbacks keep the monitoring view clear without changing onboard RGB.
    public sealed class OverviewFogScope : MonoBehaviour
    {
        bool previous, changed;
        void OnPreRender(){ previous=RenderSettings.fog; RenderSettings.fog=false; changed=true; }
        void OnPostRender(){ if(changed)RenderSettings.fog=previous; changed=false; }
        void OnDisable()=>OnPostRender();
    }
}
