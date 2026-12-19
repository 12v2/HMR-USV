using UnityEngine;
using System;
using System.IO;
using System.Collections.Generic;

namespace HmrUsv {
    // IMGUI draws after all camera passes. Nothing below creates a world renderer.
    internal sealed class PortDisplay:IDisposable {
        public int view;
        readonly PortOptions options;
        static readonly List<InstanceVisibility.Result>[] boxes={new List<InstanceVisibility.Result>(),new List<InstanceVisibility.Result>(),new List<InstanceVisibility.Result>()};
        static string[] masks=new string[3];
        public static void Reset(int i){boxes[i].Clear();masks[i]=null;}
        public static void Mark(int i,InstanceVisibility.Result r,string path){
            if(r.pixels>0){boxes[i].Add(r);if(masks[i]==null)masks[i]=path;}
        }
        readonly Dictionary<int,List<Vector3>> trails=new Dictionary<int,List<Vector3>>();
        readonly bool[] flags={false,false,false,false,false,false,false,false,false,false,false,false};
        readonly string[] names={"Grid","FOV","Safety","Truth","Contacts","Radio","Risk","Boxes","Masks","Occlusion","Tracks","Coverage"};
        readonly bool[] observed=new bool[256];
        public void Coverage(Camera camera,SeaProfile sea,float range){
            var r=sea.region;
            for(int j=0;j<256;j++){
                var p=new Vector3(r.x+((j%16+.5f)/16-.5f)*r.width,0,r.y+((j/16+.5f)/16-.5f)*r.height);
                var v=camera.WorldToViewportPoint(p);
                if(v.z>0&&v.x>=0&&v.x<=1&&v.y>=0&&v.y<=1&&Vector3.Distance(camera.transform.position,p)<=range)observed[j]=true;
            }
        }
        readonly Texture2D[] images=new Texture2D[3];
        readonly string[] paths=new string[3];
        bool panel;
        Camera cam;
        GUIStyle text,small;
        float fps;
        public PortDisplay(PortOptions p){
            options=p;panel=p.mode=="Debug";
            for(int i=0;i<3;i++)Reset(i);
        }
        public void UpdatePaths(UsvPlatform[] boats,DynamicFleet fleet,int tick){
            if(tick%10!=0)return;
            void Add(int i,Vector3 v){
                if(!trails.TryGetValue(i,out var list))trails[i]=list=new List<Vector3>();
                if(list.Count>0&&(list[list.Count-1]-v).sqrMagnitude<.09f)return;
                if(list.Count>=360)list.RemoveAt(0);
                list.Add(v);
            }
            for(int i=0;i<boats.Length;i++)Add(i,boats[i].transform.position);
            if(fleet!=null)for(int i=0;i<fleet.traffic.items.Length;i++)Add(i+3,fleet.traffic.items[i].body.position);
        }
        Vector2 P(Vector3 v){var p=cam.WorldToScreenPoint(v);return new Vector2(p.x,Screen.height-p.y);}
        void Fill(Rect r,Color c){GUI.color=c;GUI.DrawTexture(r,Texture2D.whiteTexture);GUI.color=Color.white;}
        void Line(Vector2 a,Vector2 b,Color c,float w=1){
            var old=GUI.matrix;var v=b-a;
            GUIUtility.RotateAroundPivot(Mathf.Atan2(v.y,v.x)*Mathf.Rad2Deg,a);
            Fill(new Rect(a.x,a.y-w/2,v.magnitude,w),c);GUI.matrix=old;
        }
        void Outline(Rect r,Color c){
            Fill(new Rect(r.x,r.y,r.width,1),c);Fill(new Rect(r.x,r.yMax,r.width,1),c);
            Fill(new Rect(r.x,r.y,1,r.height),c);Fill(new Rect(r.xMax,r.y,1,r.height),c);
        }
        Color Tone(string r)=>r=="environment_search"?new Color(.2f,.72f,1):r=="target_recognition"?new Color(1,.6f,.15f):new Color(.27f,1,.62f);
        void Trail(int i,Color color){
            if(!trails.TryGetValue(i,out var list))return;
            for(int j=1;j<list.Count;j++)Line(P(list[j-1]),P(list[j]),color,2);
        }
        public void Draw(Camera camera,UsvPlatform[] boats,MissionConfig cfg,DynamicFleet fleet,RoleChannel radio,CapturePipeline pipe,int tick,Rect[] rects,SeaProfile sea){
            if(pipe==null)return;
            cam=camera;
            if(text==null){
                text=new GUIStyle(GUI.skin.label){fontSize=14,fontStyle=FontStyle.Bold};
                small=new GUIStyle(GUI.skin.label){fontSize=12};
            }
            var bg=new Color(.018f,.065f,.115f,.89f);
            if(options.mode=="Debug")view=GUI.Toolbar(new Rect(Screen.width-320,10,306,26),view,new[]{"Map","01","02","03","Quad"});
            if(GUI.Button(new Rect(12,48,87,24),panel?"Layers  -":"Layers  +"))panel=!panel;
            if(panel)for(int j=0;j<names.Length;j++)flags[j]=GUI.Toggle(new Rect(15,80+j*22,110,22),flags[j],names[j]);
            if(Event.current.type!=EventType.Repaint)return;
            fps=Mathf.Lerp(fps,1f/Mathf.Max(.001f,Time.unscaledDeltaTime),.12f);
            Fill(new Rect(12,10,525,31),bg);
            GUI.Label(new Rect(22,14,520,25),$"HMR   /   {cfg.scenarioProfile}    {options.mode}    {tick/(float)cfg.simulationHz:F1} s    {fps:F0} fps    PNG {pipe.finished}    Queue {pipe.Depth}",text);
            if(view==0||view==4){
                if(sea!=null){
                    var r=sea.region;
                    var a=P(new Vector3(r.x-r.width/2,0,r.y+r.height/2));var b=P(new Vector3(r.x+r.width/2,0,r.y-r.height/2));
                    Outline(Rect.MinMaxRect(a.x,a.y,b.x,b.y),new Color(.6f,.95f,1,.65f));
                    if(flags[11])for(int k=0;k<256;k++){
                        float w=(b.x-a.x)/16,h=(b.y-a.y)/16;
                        Fill(new Rect(a.x+k%16*w,a.y+(15-k/16)*h,w,h),observed[k]?new Color(.2f,.83f,1,.23f):new Color(0,0,0,.27f));
                    }
                    if(flags[0])for(int j=1;j<16;j++){
                        float x=Mathf.Lerp(a.x,b.x,j/16f),y=Mathf.Lerp(a.y,b.y,j/16f);
                        Line(new Vector2(x,a.y),new Vector2(x,b.y),new Color(1,1,1,.24f));
                        Line(new Vector2(a.x,y),new Vector2(b.x,y),new Color(1,1,1,.24f));
                    }
                }
                if(fleet!=null)for(int j=0;j<fleet.traffic.items.Length;j++){
                    var t=fleet.traffic.items[j];
                    if(flags[10])Trail(3+j,Color.yellow);
                    var q=P(t.body.position);
                    if(flags[3])GUI.Label(new Rect(q.x,q.y,90,20),t.object_id,small);
                    if(flags[6])Outline(new Rect(q.x-12,q.y-12,24,24),Color.red);
                }
                for(int i=0;i<3;i++){
                    var b=cfg.usvs[i];Color c=Tone(b.role);var boat=boats[i];var pos=boat.transform.position;var pt=P(pos);
                    if(fleet!=null && fleet.agents[i].Controller.Path!=null){
                        var nodes=fleet.agents[i].Controller.Path.samples;
                        for(int k=1;k<nodes.Length;k+=3)Line(P(nodes[k-1].World),P(nodes[k].World),c);
                    }
                    Trail(i,c);
                    var forward=P(pos+boat.transform.forward*5)-pt;
                    Line(pt,pt+forward.normalized*17,c,3);Fill(new Rect(pt.x-4,pt.y-4,8,8),c);
                    Vector2 label=pt+new Vector2((i-1)*56-30,19+i*17);
                    Line(pt,label+new Vector2(30,0),c);
                    Fill(new Rect(label.x,label.y,62,19),bg);GUI.color=c;
                    GUI.Label(new Rect(label.x+5,label.y,61,19),b.id,small);GUI.color=Color.white;
                    if(flags[1])foreach(float x in new[]{0f,1f}){
                        var ray=boat.RgbCamera.ViewportPointToRay(new Vector3(x,.5f));
                        Line(pt,P(pos+ray.direction*80),c);
                    }
                    if(flags[2])Outline(new Rect(pt.x-10,pt.y-10,20,20),c);
                    if(flags[4] && radio?.Marker(i) is Vector2 m){
                        var q=P(new Vector3(m.x,0,m.y));Outline(new Rect(q.x-6,q.y-6,12,12),c);
                    }
                    if(flags[5]&&radio!=null)for(int j=0;j<3;j++)if(radio.HasLink(i,j,tick))Line(pt,P(boats[j].transform.position),Color.cyan);
                    float y=Screen.height*(view==4?2f/3:1)-97+i*28;
                    Fill(new Rect(12,y,395,26),bg);Fill(new Rect(12,y,4,26),c);
                    GUI.color=c;GUI.Label(new Rect(24,y+2,380,22),$"{b.id}   {b.role}    {radio?.Status(i)}   {boat.HeadingDeg:F0}°",small);GUI.color=Color.white;
                }
            }
            for(int i=0;i<3;i++){
                if(flags[9])GUI.Label(new Rect(126,80+i*21,270,21),$"{cfg.usvs[i].id}   visible {boxes[i].Count}   peer entries {radio?.Messages(i)}",small);
                if(view!=4 && view!=i+1)continue;
                var r=rects[i];var rect=new Rect(r.x*Screen.width,(1-r.yMax)*Screen.height,r.width*Screen.width,r.height*Screen.height);
                if(flags[7])foreach(var hit in boxes[i]){
                    var f=hit.bbox.Split(' ');var b=cfg.usvs[i].camera;
                    Outline(Rect.MinMaxRect(rect.x+rect.width*int.Parse(f[0])/b.width,rect.y+rect.height*int.Parse(f[1])/b.height,
                        rect.x+rect.width*int.Parse(f[2])/b.width,rect.y+rect.height*int.Parse(f[3])/b.height),Color.yellow);
                }
                if(flags[8]&&masks[i]!=null){
                    if(paths[i]!=masks[i] && File.Exists(masks[i])){
                        try{
                            if(!images[i])images[i]=new Texture2D(2,2);
                            if(images[i].LoadImage(File.ReadAllBytes(masks[i])))paths[i]=masks[i];
                        }catch(IOException){}
                    }
                    if(images[i]&&paths[i]==masks[i])GUI.DrawTexture(new Rect(rect.x+5,rect.y+5,160,90),images[i]);
                }
            }
        }
        public void Dispose(){foreach(var im in images)if(im)UnityEngine.Object.Destroy(im);}
    }
}
