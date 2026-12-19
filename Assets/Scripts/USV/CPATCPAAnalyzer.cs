using UnityEngine;
namespace HmrUsv
{
    public static class CPATCPAAnalyzer
    {
        // Forward CV CPA, TCPA in seconds, -1 TTC for no disk intersection.
        public static void Compute(Vector2 p,Vector2 v,float radius,out float cpa,out float tcpa,out float ttc){
            float vv=v.sqrMagnitude,pv=Vector2.Dot(p,v),c=p.sqrMagnitude-radius*radius;
            tcpa=vv<1e-7f?0:Mathf.Max(0,-pv/vv);
            cpa=(p+v*tcpa).magnitude;
            float disc=pv*pv-vv*c;
            ttc=c<=0?0:vv<1e-7f || pv>=0 || disc<0?-1:(-pv-Mathf.Sqrt(disc))/vv;
        }
    }
}
