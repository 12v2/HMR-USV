using System;
using System.IO;
using UnityEngine;

namespace HmrUsv
{
    internal sealed class RgbCapture : IDisposable
    {
        private const int PoolSize = 3;
        private readonly Camera camera;
        private readonly RenderTexture[] targets;
        private readonly Texture2D pixels;
        private int slot;
        private bool? flipRows;

        public RgbCapture(Camera camera, int width, int height)
        {
            this.camera = camera;
            targets = new RenderTexture[PoolSize];
            pixels = new Texture2D(width, height, TextureFormat.RGB24, false);
            for (int i = 0; i < PoolSize; i++)
            {
                var rt = new RenderTexture(width, height, 24, RenderTextureFormat.ARGB32)
                    { name = $"{camera.name} RGB {i}" };
                if (!rt.Create())
                {
                    UnityEngine.Object.Destroy(rt);
                    for (int j = 0; j < i; j++)
                    {
                        targets[j].Release();
                        UnityEngine.Object.Destroy(targets[j]);
                    }
                    UnityEngine.Object.Destroy(pixels);
                    throw new InvalidOperationException("Could not allocate render target for " + camera.name);
                }
                targets[i] = rt;
            }
        }

        public void Save(string path)
        {
            Rect previousRect = camera.rect;
            float previousAspect = camera.aspect;
            RenderTexture previousTarget = camera.targetTexture;
            RenderTexture previousActive = RenderTexture.active;
            var p=CapturePipeline.Current;
            bool asyncMode=p!=null && !p.options.Baseline && SystemInfo.supportsAsyncGPUReadback;
            RenderTexture target=targets[asyncMode?slot:0];
            if(asyncMode){
                slot=(slot+1)%targets.Length;
                p.WaitForRenderTexture(target);
            }
            try
            {
                camera.targetTexture = target;
                camera.rect = new Rect(0, 0, 1, 1);
                camera.aspect = (float)target.width / target.height;
                long t=CapturePipeline.Now;
                int scale=p?.options.visual?.rgbScale??1;
                if(scale==2){
                    // RGB only. Render at twice each dimension and average each 2x2 footprint.
                    // The masks use their own native, unfiltered render targets.
                    var hi=RenderTexture.GetTemporary(target.width*2,target.height*2,24,RenderTextureFormat.ARGB32);
                    try{
                        hi.filterMode=FilterMode.Bilinear;
                        camera.targetTexture=hi;
                        camera.Render();
                        Graphics.Blit(hi,target);
                    }finally{
                        camera.targetTexture=target;
                        RenderTexture.ReleaseTemporary(hi);
                    }
                }else camera.Render();
                if(p!=null){p.renders++;p.renderMs+=CapturePipeline.Ms(t);}
                if(asyncMode){
                    if(!flipRows.HasValue){
                        flipRows=p.ProbeRows(target,pixels);
                        // Symmetric or unverified frames use the reference, never a guessed orientation.
                        if(!flipRows.HasValue){p.Sync(path,pixels);return;}
                    }
                    p.AsyncRgb(path,target,flipRows.Value);return;
                }
                RenderTexture.active = target;
                t=CapturePipeline.Now;
                pixels.ReadPixels(new Rect(0,0,target.width,target.height),0,0,false);
                if(p!=null){p.readMs+=CapturePipeline.Ms(t);p.reads++;p.Sync(path,pixels);}
                else File.WriteAllBytes(path,pixels.EncodeToPNG());
            }
            finally
            {
                RenderTexture.active = previousActive;
                camera.targetTexture = previousTarget;
                camera.rect = previousRect;
                camera.aspect = previousAspect;
            }
        }

        public void Dispose()
        {
            var p = CapturePipeline.Current;
            if (targets != null)
            {
                foreach (var rt in targets)
                {
                    if (!rt) continue;
                    p?.WaitForRenderTexture(rt);
                    rt.Release();
                    UnityEngine.Object.Destroy(rt);
                }
            }
            if (pixels) UnityEngine.Object.Destroy(pixels);
        }
    }
}
