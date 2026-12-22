using System;
using System.IO;
using System.Linq;
using UnityEngine;

namespace HmrUsv
{
    // Render a marked mesh twice, with and without the surrounding scene, at RGB resolution.
    internal sealed class InstanceVisibility : IDisposable
    {
        readonly Material marker;
        readonly RenderTexture rt;
        readonly Texture2D image;
        public InstanceVisibility(int width,int height)
        {
            marker=new Material(Shader.Find("Unlit/Color")){color=Color.magenta};
            rt=new RenderTexture(width,height,24,RenderTextureFormat.ARGB32);
            if(!rt.Create()) throw new IOException("Instance render texture allocation failed");
            image=new Texture2D(width,height,TextureFormat.RGB24,false);
        }
        Color32[] Read(Camera camera)
        {
            var p=CapturePipeline.Current;
            long t=CapturePipeline.Now;
            camera.Render();
            if(p!=null){p.renders++;p.renderMs+=CapturePipeline.Ms(t);}
            t=CapturePipeline.Now;
            RenderTexture.active=rt;
            image.ReadPixels(new Rect(0,0,rt.width,rt.height),0,0,false);
            if(p!=null){p.reads++;p.readMs+=CapturePipeline.Ms(t);}
            return image.GetPixels32();
        }
        static bool Mark(Color32 c)=>c.r>240 && c.g<15 && c.b>240;
        internal struct Result
        {
            public int pixels,reference; public float centerU,centerV;
            public string bbox;
            public bool truncated,waterPass,outside;
            public int waterReference,waterDisagreement;
            public float Ratio=>reference>0?(float)pixels/reference:0;
        }
        public Result Measure(Camera cam,Renderer[] mesh,string evidence)
        {
            var result=new Result();
            var box=mesh[0].bounds;
            foreach(var r in mesh)box.Encapsulate(r.bounds);
            if(!GeometryUtility.TestPlanesAABB(GeometryUtility.CalculateFrustumPlanes(cam),box))return result;
            var materials=mesh.Select(r=>r.sharedMaterials).ToArray();
            var blocks=mesh.Select(r=>{var b=new MaterialPropertyBlock();r.GetPropertyBlock(b);return b;}).ToArray();
            var layers=mesh.Select(r=>r.gameObject.layer).ToArray();
            int mask=cam.cullingMask;
            bool fog=RenderSettings.fog;
            var previous=cam.targetTexture; var active=RenderTexture.active;
            var rect=cam.rect; var aspect=cam.aspect; var flags=cam.clearFlags; var color=cam.backgroundColor;
            try
            {
                RenderSettings.fog=false;
                for(int i=0;i<mesh.Length;i++){
                    mesh[i].gameObject.layer=31;
                    mesh[i].sharedMaterials=Enumerable.Repeat(marker,materials[i].Length).ToArray();
                    mesh[i].SetPropertyBlock(null);
                }
                cam.targetTexture=rt;cam.rect=new Rect(0,0,1,1);cam.aspect=(float)rt.width/rt.height;
                cam.cullingMask=mask | (1<<31);
                var full=Read(cam);
                // Keep legacy R/G evidence intact. A third pass retains only Crest + the target.
                Color32[] wet=null;
                var options=CapturePipeline.Current?.options;
                if(options!=null && options.waterAudit && options.portTask && !options.Baseline){
                    var ocean=Crest.OceanRenderer.Instance;
                    int water=LayerMask.NameToLayer("Water");
                    if(ocean!=null && ocean.Tiles.Count>0 && water>=0 &&
                       (mask & (1<<water))!=0 && ocean.Tiles.All(t=>t!=null && t.gameObject.layer==water)){
                        cam.cullingMask=(1<<31)|(1<<water);
                        wet=Read(cam);
                        result.waterPass=true;
                    }
                }
                cam.cullingMask=1<<31;cam.clearFlags=CameraClearFlags.SolidColor;cam.backgroundColor=Color.black;
                var reference=Read(cam);
                int xmin=rt.width,ymin=rt.height,xmax=-1,ymax=-1;
                for(int i=0;i<reference.Length;i++){
                    bool shape=Mark(reference[i]),seen=shape && Mark(full[i]);
                    reference[i]=new Color32((byte)(shape?255:0),(byte)(seen?255:0),0,255);
                    if(!shape)continue;
                    result.reference++;
                    if(wet!=null){
                        if(Mark(wet[i]))result.waterReference++;
                        else if(seen)result.waterDisagreement++;
                    }
                    int x=i%rt.width,y=rt.height-1-i/rt.width;
                    result.truncated|=x==0||y==0||x==rt.width-1||y==rt.height-1;
                    if(!seen)continue;
                    result.pixels++;xmin=Math.Min(xmin,x);xmax=Math.Max(xmax,x);ymin=Math.Min(ymin,y);ymax=Math.Max(ymax,y);
                }
                // Confirm edge contact with a 25% wider isolated frustum. Preserve the legacy edge flag.
                if(result.truncated && result.waterPass){
                    float original=cam.fieldOfView;
                    try{
                        cam.fieldOfView=2*Mathf.Atan(1.25f*Mathf.Tan(original*Mathf.Deg2Rad*.5f))*Mathf.Rad2Deg;
                        var wide=Read(cam);
                        for(int k=0;k<wide.Length;k++){
                            if(!Mark(wide[k]))continue;
                            int x=k%rt.width,y=k/rt.width;
                            if(x+.5f<rt.width*.1f || x+.5f>rt.width*.9f ||
                               y+.5f<rt.height*.1f || y+.5f>rt.height*.9f){
                                result.outside=true;break;
                            }
                        }
                    }finally{cam.fieldOfView=original;}
                }
                if(result.pixels>0){
                    result.bbox=$"{xmin} {ymin} {xmax+1} {ymax+1}";
                    result.centerU=(xmin+xmax+1f)/(2*rt.width);
                    result.centerV=(ymin+ymax+1f)/(2*rt.height);
                }
                if(result.reference>0){
                    Directory.CreateDirectory(Path.GetDirectoryName(evidence));
                    var pipeline=CapturePipeline.Current;
                    if(pipeline!=null&&!pipeline.options.Baseline){
                        var bytes=pipeline.Rent(reference.Length*4);
                        for(int k=0;k<reference.Length;k++){
                            int j=k*4;bytes[j]=reference[k].r;bytes[j+1]=reference[k].g;bytes[j+2]=0;bytes[j+3]=255;
                        }
                        pipeline.QueuePixels(evidence,rt.width,rt.height,bytes);
                    }else{
                        image.SetPixels32(reference);image.Apply(false);
                        if(pipeline!=null)pipeline.Sync(evidence,image);else File.WriteAllBytes(evidence,image.EncodeToPNG());
                    }
                }
                return result;
            }
            finally{
                RenderSettings.fog=fog;
                cam.targetTexture=previous;cam.rect=rect;cam.aspect=aspect;cam.cullingMask=mask;
                cam.clearFlags=flags;cam.backgroundColor=color;RenderTexture.active=active;
                for(int i=0;i<mesh.Length;i++){mesh[i].sharedMaterials=materials[i];mesh[i].SetPropertyBlock(blocks[i]);mesh[i].gameObject.layer=layers[i];}
            }
        }
        public void Dispose(){rt.Release();UnityEngine.Object.Destroy(rt);UnityEngine.Object.Destroy(image);UnityEngine.Object.Destroy(marker);}
    }
}
