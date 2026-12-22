using System;
using System.IO;
using System.Collections.Generic;
using System.Linq;
using System.Threading;
using System.Threading.Tasks;
using UnityEngine;
using UnityEngine.Rendering;
using UnityEngine.Experimental.Rendering;
using Clock=System.Diagnostics.Stopwatch;

namespace HmrUsv {
    [Serializable] internal class PortOptions {
        [Serializable] public class Level {public string name;public float jitter,trafficShift,speedFactor;public int distractors;}
        public string revision,mode,protocol_id,difficulty;
        public bool saveOverview,demoCapture,portTask,continuousNavigation;
        public bool activeObservation,waterAudit;
        public VisualProfile visual;
        public float framingWidth=24, framingHeight=13, recognitionMaxFov=48, inspectionRange=32;
        public int reportMemoryTicks=600,acquireTicks=150;
        public int coverageGrid=9, pursuitRefreshTicks=300, coastTicks=50, lostTicks=300;
        public float legMeters=32,searchSpeed=2.4f,observeSpeed=1.8f;
        public int queueLimit,layoutSeed,trafficSeed,missionSeed,environmentSeed;
        public int guideMaxTick,searchReportCooldownTicks=150,recognitionResetTicks=100;
        public string[] scenarios;
        public float sweepDeg,periodSeconds,approachRange,associationGate,range,scanArc;
        public Level[] levels;
        public bool Images=>mode!="Demo"||demoCapture;
        public bool Baseline=>mode=="Baseline";
        public bool AllowsScenario(string code)=>scenarios==null||scenarios.Length==0||scenarios.Contains(code);
        public static PortOptions Load(string root){
            var p=JsonUtility.FromJson<PortOptions>(File.ReadAllText(Path.Combine(root,"Configs/role14_port.json")));
            string choice=ResearchRecorder.Argument("-hmrView","");
#if UNITY_EDITOR
            if(!Application.isBatchMode)choice=UnityEditor.SessionState.GetString("HMR14.view","");
#endif
            if(choice!="")p.mode=choice;
            if(!new[]{"Collection","Demo","Debug","Baseline"}.Contains(p.mode)||p.queueLimit<2||p.queueLimit>32||
                p.periodSeconds<4||p.associationGate<=0||!new[]{"sensor_based","scripted_oracle"}.Contains(p.protocol_id)||
                (p.continuousNavigation && !(p.legMeters>=15 && p.legMeters<=100 && p.searchSpeed>0 && p.observeSpeed>=.65f)) ||
                (p.activeObservation && (!p.continuousNavigation || p.reportMemoryTicks<0 || p.acquireTicks<50 || p.acquireTicks>200 || p.acquireTicks>=p.lostTicks || p.coverageGrid<3 || p.coverageGrid>32 ||
                p.pursuitRefreshTicks<100 || p.coastTicks<20 || p.lostTicks<=p.coastTicks ||
                !(p.recognitionMaxFov>=28 && p.recognitionMaxFov<=90 && p.framingWidth>0 &&
                  p.framingHeight>0 && p.inspectionRange>0 && p.approachRange>0 && p.range>0))) ||
                p.guideMaxTick<0||p.searchReportCooldownTicks<0||p.recognitionResetTicks<0)
                throw new InvalidDataException("Bad Role14 port options");
            return p;
        }
        public Level Selected=>levels.Single(x=>x.name==difficulty);
        public void Layout(ScenarioBuilder world){
            world.SetSeed(layoutSeed);
            foreach(var obj in world.profile.pieces)if(obj.type=="warning_buoy"||obj.type=="channel_buoy"){
                obj.jitterX=Selected.jitter;obj.jitterZ=Selected.jitter;
            }
        }
        public string Routes(string json){
            var config=JsonUtility.FromJson<DynamicConfig>(json);
            var rng=new System.Random(trafficSeed);
            foreach(var o in config.scenarios[0].obstacles){
                float offset=(float)(2*rng.NextDouble()-1)*Selected.trafficShift;
                o.x+=offset;
                if(o.mode!="Voyage"||o.points==null)continue;
                for(int j=0;j<o.points.Length;j++){
                    o.points[j].x+=offset;
                    if(o.legSpeeds!=null&&j<o.legSpeeds.Length)o.legSpeeds[j]*=Selected.speedFactor;
                }
                o.speed*=Selected.speedFactor;
            }
            if(visual!=null && visual.extraTraffic?.Length>0){
                var scene=config.scenarios.Single();
                scene.obstacles=scene.obstacles.Concat(visual.extraTraffic).ToArray();
            }
            return JsonUtility.ToJson(config,true);
        }
    }

    // Main thread owns cameras and readback handles. Worker tasks only see copied pixel arrays.
    [Serializable] internal sealed class CapturePipeline {
        public static CapturePipeline Current;
        public static long Now=>Clock.GetTimestamp();
        public static double Ms(long t)=>(Now-t)*1000.0/Clock.Frequency;
        public int rgb,mask,overview,reads,renders,backpressure,peakQueue,submitted,finished,displayFrames,asyncRequests;
        public long peakWorkingSet,allocatedMainBytes;
        public double elapsed,simulation,rtf,fps,maxFrameMs,p95FrameMs,readMs,encodeMs,writeMs,pressureMs,maskMs,renderMs,asyncCompletionMs;
        public string mode, gpuMs="unavailable";
        public PortOptions options;
        [NonSerialized] public int tick;
        public int Depth=>submitted-Volatile.Read(ref finished);
        readonly List<double> frames=new List<double>();
        readonly Queue<Work> work=new Queue<Work>();
        readonly Dictionary<int,Stack<byte[]>> pool=new Dictionary<int,Stack<byte[]>>();
        readonly object gate=new object();
        long start,last,alloc;
        string folder;
        class Work {
            public string path;
            public int width,height;
            public RenderTexture rt;
            public bool flipY;
            public AsyncGPUReadbackRequest request;
            public long posted;
            public Task task;
            public byte[] bytes;
        }
        public CapturePipeline(PortOptions settings,string root){
            options=settings;mode=settings.mode;folder=root;
            File.WriteAllText(Path.Combine(root,"capture_settings.json"),JsonUtility.ToJson(settings,true));
            Current=this;
        }
        public void Begin(){
            start=last=Now;alloc=GC.GetAllocatedBytesForCurrentThread();
        }
        public void Display(){
            if(start==0)return;
            frames.Add(Ms(last));last=Now;displayFrames++;
            if(displayFrames%20==1){
                try{using(var proc=System.Diagnostics.Process.GetCurrentProcess()){
                    proc.Refresh();peakWorkingSet=Math.Max(peakWorkingSet,proc.WorkingSet64);
                }}catch(NotSupportedException){peakWorkingSet=-1;}
            }
        }
        public byte[] Rent(int n){
            if(!pool.TryGetValue(n,out var stack))pool[n]=stack=new Stack<byte[]>();
            return stack.Count>0?stack.Pop():new byte[n];
        }
        public void Return(byte[] bytes){
            var stack=pool[bytes.Length];if(stack.Count<options.queueLimit)stack.Push(bytes);
        }
        public void Sync(string path,Texture2D image){
            long time=Now;var data=image.EncodeToPNG();double encode=Ms(time);
            time=Now;File.WriteAllBytes(path,data);
            lock(gate){encodeMs+=encode;writeMs+=Ms(time);}
            submitted++;Interlocked.Increment(ref finished);Count(path);
        }
        void Count(string path){
            if(path.Contains("Masks"))mask++;
            else if(path.Contains("Overview")||path.EndsWith("MainOcean.png"))overview++;
            else rgb++;
        }
        // UV conventions do not specify the row order of raw readback buffers.
        // Probe the exact rendered frame against ReadPixels, which is also the mask convention.
        public bool? ProbeRows(RenderTexture rt,Texture2D reference){
            RenderTexture.active=rt;
            reference.ReadPixels(new Rect(0,0,rt.width,rt.height),0,0,false);
            var sync=reference.GetRawTextureData<byte>(); // RGB24, no mipmaps
            var request=AsyncGPUReadback.Request(rt,0,TextureFormat.RGBA32);
            request.WaitForCompletion();
            if(request.hasError)return null;
            var gpu=request.GetData<byte>();
            long same=0,reverse=0;
            for(int y=0;y<rt.height;y+=Math.Max(1,rt.height/48))
                for(int x=0;x<rt.width;x+=Math.Max(1,rt.width/64))
                    for(int k=0;k<3;k++){
                        int v=sync[3*(y*rt.width+x)+k];
                        same+=Math.Abs(v-gpu[4*(y*rt.width+x)+k]);
                        reverse+=Math.Abs(v-gpu[4*((rt.height-1-y)*rt.width+x)+k]);
                    }
            if(Math.Min(same,reverse)*2>=Math.Max(same,reverse))return null;
            Debug.Log($"Role14 RGB {rt.name}: graphicsUVStartsAtTop={SystemInfo.graphicsUVStartsAtTop}, direct={same}, reverse={reverse}, flipY={reverse<same}");
            return reverse<same;
        }
        public void AsyncRgb(string path,RenderTexture rt,bool flip){
            Room();var w=new Work{path=path,width=rt.width,height=rt.height,rt=rt,flipY=flip,posted=Now};
            w.request=AsyncGPUReadback.Request(rt,0,TextureFormat.RGBA32);
            asyncRequests++;Add(w);
        }
        public void WaitForRenderTexture(RenderTexture rt){
            if(rt==null)return;
            foreach(var w in work)if(w.task==null && w.rt==rt)Copy(w);
        }
        public void QueuePixels(string path,int width,int height,byte[] data){
            Room();var w=new Work{path=path,width=width,height=height,bytes=data};
            Add(w);StartWorker(w);
        }
        void Add(Work w){work.Enqueue(w);submitted++;peakQueue=Math.Max(peakQueue,work.Count);}
        void Room(){
            Pump(false);
            if(work.Count<options.queueLimit)return;
            long timer=Now;backpressure++;CompleteOne();pressureMs+=Ms(timer);
        }
        void StartWorker(Work w){
            w.task=Task.Run(()=>{
                long t=Now;
                if(w.flipY && w.height>1){
                    int stride=w.width*4;
                    var row=new byte[stride];
                    for(int y=0,half=w.height/2;y<half;y++){
                        int top=y*stride,bot=(w.height-1-y)*stride;
                        Buffer.BlockCopy(w.bytes,top,row,0,stride);
                        Buffer.BlockCopy(w.bytes,bot,w.bytes,top,stride);
                        Buffer.BlockCopy(row,0,w.bytes,bot,stride);
                    }
                }
                var png=ImageConversion.EncodeArrayToPNG(w.bytes,GraphicsFormat.R8G8B8A8_UNorm,(uint)w.width,(uint)w.height);
                if(png==null||png.Length==0)throw new IOException(w.path);
                double enc=Ms(t);t=Now;
                using(var f=new FileStream(w.path,FileMode.CreateNew,FileAccess.Write))f.Write(png,0,png.Length);
                lock(gate){encodeMs+=enc;writeMs+=Ms(t);Count(w.path);}
                Interlocked.Increment(ref finished);
            });
        }
        void Copy(Work w){
            long t=Now;
            if(!w.request.done)w.request.WaitForCompletion();
            if(w.request.hasError){w.rt=null;throw new IOException("GPU readback "+w.path);}
            var bytes=w.request.GetData<byte>();
            w.bytes=Rent(bytes.Length);bytes.CopyTo(w.bytes);w.rt=null;
            asyncCompletionMs+=Ms(w.posted);readMs+=Ms(t);reads++;StartWorker(w);
        }
        void CompleteOne(){
            var w=work.Dequeue();
            try{
                if(w.task==null)Copy(w);
                w.task.GetAwaiter().GetResult();
            }finally{
                w.rt=null;
                if(w.bytes!=null){Return(w.bytes);w.bytes=null;}
            }
        }
        public void Pump(bool drain){
            foreach(var w in work)if(w.task==null && (drain||w.request.done))Copy(w);
            while(work.Count>0 && (drain||work.Peek().task?.IsCompleted==true))CompleteOne();
        }
        public void End(double seconds){
            Exception failure=null;
            while(work.Count>0)try{CompleteOne();}catch(Exception e){failure=e;}
            Current=null;
            if(start!=0){
                elapsed=Ms(start)/1000;simulation=seconds;rtf=simulation/elapsed;fps=displayFrames/elapsed;
                allocatedMainBytes=GC.GetAllocatedBytesForCurrentThread()-alloc;
                frames.Sort();if(frames.Count>0){maxFrameMs=frames.Last();p95FrameMs=frames[(int)Math.Ceiling(.95*frames.Count)-1];}
            }
            File.WriteAllText(Path.Combine(folder,"performance.json"),JsonUtility.ToJson(this,true));
            if(failure!=null||finished!=submitted)throw new IOException("Incomplete capture",failure);
        }
    }
}
