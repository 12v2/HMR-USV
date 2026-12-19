using System;
using System.IO;
using System.Linq;
using UnityEngine;
namespace HmrUsv
{
    [Serializable] internal sealed class CapturePlan
    {
        [Serializable] public class Preset {
            public string name;
            public int seconds,overviewWidth,overviewHeight;
            public int[] widths,heights,hz;
        }
        public Preset[] presets;
        public int segmentSeconds,flushSeconds,reserveMiB;
        public float surveyYaw,scanSeconds,rangeThreshold,cellMeters,viewBaseline;
        [NonSerialized] public int stopAfter;
        [NonSerialized] public Preset selected;
        public static CapturePlan Apply(SeaProfile scene,MissionConfig m,string name){
            var p=JsonUtility.FromJson<CapturePlan>(File.ReadAllText(Path.Combine(scene.root,"capture.json")));
            var f=p.selected=p.presets.Single(s=>s.name==name);
            if(m.simulationHz!=50 || f.seconds<10 || f.seconds>1800 || p.flushSeconds<1 || p.segmentSeconds<p.flushSeconds ||
               p.reserveMiB<100 || p.scanSeconds<1 || p.cellMeters<1 || p.viewBaseline<0 || p.rangeThreshold<=0)
                throw new InvalidDataException("Invalid Maritime V1.2 collection settings");
            p.stopAfter=int.Parse(ResearchRecorder.Argument("-hmrStopTick","0"));
            if(f.widths!=null && f.widths.Length!=0){
                for(int i=0;i<3;i++){
                    var cam=m.usvs[i].camera;
                    cam.width=f.widths[i];cam.height=f.heights[i];cam.hz=f.hz[i];
                }
                m.overviewWidth=f.overviewWidth;m.overviewHeight=f.overviewHeight;
            }
            return p;
        }
        public void PointCamera(UsvPlatform[] platforms,MissionConfig m,int tick){
            for(int i=0;i<3;i++){
                var b=m.usvs[i];
                if(b.role!="environment_search")continue;
                float azimuth=b.camera.yawDeg+surveyYaw*Mathf.Sin(tick*2*Mathf.PI/(50*scanSeconds));
                platforms[i].RgbCamera.transform.localRotation=Quaternion.Euler(b.camera.pitchDeg,azimuth,0);
            }
        }
    }
}
