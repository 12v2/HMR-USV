using System;
using System.IO;
using System.Text;
using System.Linq;
using System.Collections.Generic;
using UnityEngine;
namespace HmrUsv
{
    // One immutable commit per segment. Raw recorders keep their original filenames and schemas.
    // Byte ranges address the continuously written raw streams; image payloads are never duplicated.
    internal sealed class SegmentJournal
    {
        [Serializable] sealed class Part {
            public string path;
            public long first_byte,end_exclusive;
        }
        [Serializable] sealed class Commit {
            public string mission_id,scenario_id,usv_id="SCENE",role_id="environment",sensor_id="segment",timestamp_utc,status;
            public int frame_id,simulation_tick,start_tick,end_exclusive;
            public long free_bytes,working_set,managed_bytes;
            public double wall_seconds;
            public Part[] streams;
        }
        readonly Dictionary<string,long> offsets=new Dictionary<string,long>();
        readonly string root,folder,scenario;
        readonly DriveInfo drive;
        readonly int period,interval;
        readonly long reserve;
        readonly Action flush;
        readonly System.Diagnostics.Stopwatch watch=System.Diagnostics.Stopwatch.StartNew();
        int from,number;
        public int LastComplete {get;private set;}=-1;
        string lastUtc="";
        public SegmentJournal(string root,string scenario,CapturePlan plan,Action flush)
        {
            this.root=root;this.scenario=scenario;this.flush=flush;
            drive=new DriveInfo(Path.GetPathRoot(root));
            reserve=(long)plan.reserveMiB*1024*1024;
            folder=Directory.CreateDirectory(Path.Combine(root,"Segments")).FullName;
            period=plan.segmentSeconds*50;interval=plan.flushSeconds*50;
            Guard();
        }
        void Guard(){
            if(drive.AvailableFreeSpace<reserve)throw new IOException("V12 low disk reserve reached");
        }
        public void Complete(int tick,string utc){
            LastComplete=tick;lastUtc=utc;
            if((tick+1)%period==0)Seal("segment");
            else if((tick+1)%interval==0)flush();
            if((tick+1)%interval==0)Guard();
        }
        IEnumerable<string> Streams(string dir){
            foreach(var f in Directory.EnumerateFiles(dir))
                if(f.EndsWith(".jsonl",StringComparison.OrdinalIgnoreCase)||f.EndsWith(".csv",StringComparison.OrdinalIgnoreCase))yield return f;
            foreach(var sub in Directory.EnumerateDirectories(dir)){
                var name=Path.GetFileName(sub);
                if(name=="Segments" || name=="Masks" || name=="Provenance")continue;
                if(name=="RGB"){yield return Path.Combine(sub,"frames.csv");continue;}
                foreach(var f in Streams(sub))yield return f;
            }
        }
        public void Seal(string status){
            if(LastComplete<from)return;
            flush();
            var parts=new List<Part>();
            foreach(string file in Streams(root).OrderBy(v=>v)){
                var rel=Path.GetRelativePath(root,file).Replace('\\','/');
                long length=new FileInfo(file).Length;
                offsets.TryGetValue(rel,out long start);
                if(length<start)throw new IOException("Stream truncated "+rel);
                parts.Add(new Part{path=rel,first_byte=start,end_exclusive=length});
            }
            using var proc=System.Diagnostics.Process.GetCurrentProcess();
            var item=new Commit{mission_id=Path.GetFileName(root),scenario_id=scenario,frame_id=number+1,
                simulation_tick=LastComplete,timestamp_utc=lastUtc,start_tick=from,end_exclusive=LastComplete+1,
                status=status,streams=parts.ToArray(),free_bytes=drive.AvailableFreeSpace,working_set=proc.WorkingSet64,
                managed_bytes=GC.GetTotalMemory(false),wall_seconds=watch.Elapsed.TotalSeconds};
            string final=Path.Combine(folder,$"part_{number+1:D5}.json");
            using(var output=new FileStream(final+".partial",FileMode.CreateNew,FileAccess.Write)){
                var bytes=Encoding.UTF8.GetBytes(JsonUtility.ToJson(item,true));
                output.Write(bytes,0,bytes.Length);output.Flush(true);
            }
            File.Move(final+".partial",final);
            foreach(var p in parts)offsets[p.path]=p.end_exclusive;
            from=LastComplete+1;number++;
        }
    }
}
