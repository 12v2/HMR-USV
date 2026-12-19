using System;
using System.IO;
using UnityEngine;

namespace HmrUsv
{
    internal sealed class RgbCapture : IDisposable
    {
        private readonly Camera camera;
        private readonly RenderTexture target;
        private readonly Texture2D pixels;

        public RgbCapture(Camera camera, int width, int height)
        {
            this.camera = camera;
            target = new RenderTexture(width, height, 24, RenderTextureFormat.ARGB32)
                { name = camera.name + " RGB" };
            if (!target.Create())
            {
                UnityEngine.Object.Destroy(target);
                throw new InvalidOperationException("Could not allocate render target for " + camera.name);
            }
            pixels = new Texture2D(width, height, TextureFormat.RGB24, false);
        }

        public void Save(string path)
        {
            Rect previousRect = camera.rect;
            float previousAspect = camera.aspect;
            RenderTexture previousTarget = camera.targetTexture;
            RenderTexture previousActive = RenderTexture.active;
            try
            {
                camera.targetTexture = target;
                camera.rect = new Rect(0, 0, 1, 1);
                camera.aspect = (float)target.width / target.height;
                var p=CapturePipeline.Current;
                long t=CapturePipeline.Now;
                camera.Render();
                if(p!=null){p.renders++;p.renderMs+=CapturePipeline.Ms(t);}
                if(p!=null && !p.options.Baseline && SystemInfo.supportsAsyncGPUReadback){
                    p.AsyncRgb(path,target);return;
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
            target.Release();
            UnityEngine.Object.Destroy(target);
            UnityEngine.Object.Destroy(pixels);
        }
    }
}
