using System;
using System.IO;
using System.Linq;
using System.Globalization;
using System.Collections.Generic;
using System.Security.Cryptography;
using UnityEngine;

namespace HmrUsv
{
    [Serializable] public class ResearchSettings
    {
        public string experimentId, batchId, scenarioId, scenarioVersion, domain;
        public float sunIntensity, waveWeight, gpsHorizontalSigma, gpsVerticalSigma;
        public int trajectoryHz;
    }

    // Scene-state recorder. No dependency on an inference provider.
    internal sealed class ResearchRecorder : IDisposable
    {
        readonly StreamWriter poses, tracks, tasks, rgbPoses;
        private int rgbPoseFrame;

        [Serializable]
        private sealed class RgbPose
        {
            public string mission_id, scenario_id, target_id, timestamp_utc;
            public string usv_id = "SCENE", sensor_id = "rgb_target_pose";
            public int simulation_tick, frame_id;
            public float x, y, z, qx, qy, qz, qw, vx, vy, vz, ax, ay, az, heading_deg;
        }
        readonly string mission, scenario;
        readonly Transform[] targets;
        readonly Dictionary<Transform,DynamicObstacle> traffic;
        public static string Argument(string key, string fallback)
        {
            var args = Environment.GetCommandLineArgs();
            int index = Array.IndexOf(args, key);
            return index >= 0 && index+1 < args.Length ? args[index+1] : fallback;
        }
        internal static StreamWriter Table(string root,string path,string header)
        {
            string file = Path.Combine(root,path);
            Directory.CreateDirectory(Path.GetDirectoryName(file));
            var writer = new StreamWriter(file);
            writer.WriteLine(header);
            return writer;
        }
        internal const string Keys = "mission_id,scenario_id,usv_id,sensor_id,frame_id,timestamp_utc";
        internal static string Numbers(params float[] values) =>
            string.Join(",",values.Select(v=>v.ToString("R",CultureInfo.InvariantCulture)));

        public ResearchRecorder(string root,ResearchSettings settings,Transform parent,DynamicObstacle[] vessels=null)
        {
            mission=Path.GetFileName(root);
            scenario=settings.scenarioId;
            traffic=vessels?.ToDictionary(o=>o.body);
            targets=traffic!=null?traffic.Keys.ToArray():parent.Cast<Transform>().Where(t=>t.name.StartsWith("Target_",StringComparison.Ordinal)).ToArray();
            using(var inventory=Table(root,"Provenance/objects.csv","object_id,mesh,material"))
                foreach(Transform obj in parent)
                    foreach(var renderer in obj.GetComponentsInChildren<MeshRenderer>())
                        inventory.WriteLine($"{obj.name},{renderer.GetComponent<MeshFilter>()?.sharedMesh?.name},{renderer.sharedMaterial?.name}");
            var sun=RenderSettings.sun;
            using(var environment=Table(root,"Provenance/environment.csv","unity,graphics_backend,sun_intensity,sun_r,sun_g,sun_b,sun_qx,sun_qy,sun_qz,sun_qw,crest_fft_weight,skybox"))
            {
                var rot=sun.transform.rotation;
                environment.WriteLine($"{Application.unityVersion},{SystemInfo.graphicsDeviceType},"+
                    Numbers(sun.intensity,sun.color.r,sun.color.g,sun.color.b,rot.x,rot.y,rot.z,rot.w,
                    UnityEngine.Object.FindFirstObjectByType<Crest.ShapeFFT>()._weight)+","+RenderSettings.skybox?.name);
            }
            poses=Table(root,"GroundTruth/cameras.csv",Keys+",width,height,fx,fy,cx,cy,vfov_deg,hfov_deg,mount_x,mount_y,mount_z,mount_qx,mount_qy,mount_qz,mount_qw,world_x,world_y,world_z,world_qx,world_qy,world_qz,world_qw");
            tracks=Table(root,"TargetTrajectories/poses.csv",Keys+",target_id,x,y,z,qx,qy,qz,qw,vx,vy,vz,ax,ay,az,heading_deg");
            rgbPoses = new StreamWriter(Path.Combine(root, "TargetTrajectories", "rgb_poses.jsonl"));
            tasks=Table(root,"Task/events.csv",Keys+",event,role");
            string project=Path.GetFullPath(Path.Combine(Application.dataPath,".."));
            using var hashes=Table(root,"Provenance/sha256.csv","sha256,project_relative_path");
            using var sha=SHA256.Create();
            foreach(string folder in new[]{"Assets","Packages","ProjectSettings","ExternalAssets/LICENSES"})
            foreach(string file in Directory.EnumerateFiles(Path.Combine(project,folder),"*",SearchOption.AllDirectories).OrderBy(x=>x))
            {
                using var stream=File.OpenRead(file);
                hashes.WriteLine(BitConverter.ToString(sha.ComputeHash(stream)).Replace("-","").ToLowerInvariant()+",\""+Path.GetRelativePath(project,file).Replace("\"","\"\"")+"\"");
            }
            File.Copy(Path.Combine(project,"Assets/Scenes/MainOcean.unity"),Path.Combine(root,"Provenance/MainOcean.unity"));
            File.Copy(Path.Combine(project,"ExternalAssets/LICENSES/SOURCES.md"),Path.Combine(root,"Provenance/SOURCES.md"));
        }
        public void Event(string boat,string role,int frame,string utc,string action) =>
            tasks.WriteLine($"{mission},{scenario},{boat},task,{frame},{utc},{action},{role}");
        public void Camera(Camera cam,string boat,int frame,string utc,int w,int h)
        {
            Transform t=cam.transform;
            float fy=h/(2*Mathf.Tan(cam.fieldOfView*Mathf.Deg2Rad/2));
            float hfov=2*Mathf.Atan(w/(2*fy))*Mathf.Rad2Deg;
            var a=t.localPosition; var b=t.localRotation; var c=t.position; var d=t.rotation;
            poses.WriteLine($"{mission},{scenario},{boat},rgb,{frame},{utc},{w},{h},"+
                Numbers(fy,fy,(w-1)*.5f,(h-1)*.5f,cam.fieldOfView,hfov,a.x,a.y,a.z,b.x,b.y,b.z,b.w,c.x,c.y,c.z,d.x,d.y,d.z,d.w));
        }
        public void Targets(int tick, int trajectoryInterval, bool capturesRgb, string utc)
        {
            // One snapshot per RGB tick even when all three cameras observe at once.
            if (capturesRgb) rgbPoseFrame++;
            foreach(var t in targets)
            {
                var p=t.position; var q=t.rotation;
                var m=t.GetComponent<SceneMotion>();
                var v=m==null?Vector3.zero:m.Velocity;
                var a=m==null?Vector3.zero:m.Acceleration;
                if(traffic!=null){
                    var state=traffic[t].state;
                    if(state.simulation_tick!=tick)throw new InvalidDataException("Uncommitted traffic tick");
                    v=MovingPose.World(state.velocity);a=MovingPose.World(state.acceleration);
                }
                if (tick % trajectoryInterval == 0)
                {
                    int frame = tick / trajectoryInterval + 1;
                    tracks.WriteLine($"{mission},{scenario},SCENE,target_pose,{frame},{utc},{t.name},"+Numbers(p.x,p.y,p.z,q.x,q.y,q.z,q.w,v.x,v.y,v.z,a.x,a.y,a.z,t.eulerAngles.y));
                }
                if (capturesRgb)
                {
                    rgbPoses.WriteLine(JsonUtility.ToJson(new RgbPose
                    {
                        mission_id = mission, scenario_id = scenario, target_id = t.name,
                        frame_id = rgbPoseFrame, simulation_tick = tick, timestamp_utc = utc,
                        x = p.x, y = p.y, z = p.z, qx = q.x, qy = q.y, qz = q.z, qw = q.w,
                        vx = v.x, vy = v.y, vz = v.z, ax = a.x, ay = a.y, az = a.z,
                        heading_deg = t.eulerAngles.y
                    }));
                }
            }
        }
        internal void FlushCapture(){poses.Flush();tracks.Flush();rgbPoses.Flush();tasks.Flush();}
        public void Dispose(){ poses.Dispose(); tracks.Dispose(); rgbPoses.Dispose(); tasks.Dispose(); }
    }
}
