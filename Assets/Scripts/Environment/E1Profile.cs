using System;
using System.Collections.Generic;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Security.Cryptography;
using UnityEngine;
using UnityEngine.Rendering;

namespace HmrUsv
{
    // An explicit S02 collection variant. Normal Collection, Demo and V1.2 keep their catalogs.
    [Serializable] internal sealed class E1Profile
    {
        [Serializable] public class Entry
        {
            public string type, appearance, mesh, source, sha256, source_sha256, license;
            public int triangles, textures, materials;
            public float[] min_xyz, max_xyz;
        }
        public string scenario, version, replaceType, withType;
        public Entry[] assets;
        [NonSerialized] string sourceText;
        public static E1Profile Load(string root,string code,VisualProfile view,bool baseForE2=false)
        {
            bool active=ResearchRecorder.Argument("-hmrE1","0")=="1";
#if UNITY_EDITOR
            if(!Application.isBatchMode)active=UnityEditor.SessionState.GetBool("HMR14.E1",false);
#endif
            if(active && baseForE2)throw new InvalidDataException("Choose either E1 or E2");
            if(!active && !baseForE2)return null;
            var text=File.ReadAllText(Path.Combine(root,"Configs","role14_e1.json"));
            var p=JsonUtility.FromJson<E1Profile>(text);
            if(view==null || code!="S02" || p.scenario!=code || p.version!="E1.1" || p.assets.Length!=6 ||
               p.assets.Select(a=>a.mesh).Distinct().Count()!=6 || p.assets.Select(a=>a.type).Distinct().Count()!=6)
                throw new InvalidDataException("E1 requires S02 Role14 Collection and a complete catalog");
            p.sourceText=text;
            Verify(p.assets,"E1");
            return p;
        }
        internal static void Verify(Entry[] entries,string series)
        {
            using var sha=SHA256.Create();
            foreach(var e in entries){
                if(e.license!="CC0-1.0" || !e.mesh.StartsWith("library/"+series+"/",StringComparison.Ordinal) || e.mesh.Contains(".."))
                    throw new InvalidDataException("Unexpected catalog entry "+e.mesh);
                var file=Resources.Load<TextAsset>("Maritime/"+e.mesh.Substring(8));
                if(!file || BitConverter.ToString(sha.ComputeHash(file.bytes)).Replace("-","").ToLowerInvariant()!=e.sha256)
                    throw new InvalidDataException("Missing or changed mesh pack "+e.mesh);
            }
        }

        public string Traffic(string source)
        {
            var json=JsonUtility.FromJson<DynamicConfig>(source);
            // Change the actor type before V1.2 binds its hull, dynamics and semantic class.
            json.scenarios.Single().obstacles.Single(o=>o.type==replaceType).type=withType;
            return JsonUtility.ToJson(json,true);
        }

        public void Bind(DynamicConfig config)=>BindCatalog(config,assets);
        internal static void BindCatalog(DynamicConfig config,Entry[] entries)
        {
            foreach(var entry in entries.Where(v=>!string.IsNullOrEmpty(v.appearance))){
                var type=config.types.Single(t=>t.obstacle_type==entry.type);
                if(entry.appearance!=type.appearance)throw new InvalidDataException("E1 category mismatch");
                type.visual_asset=entry.mesh;
                var lo=entry.min_xyz;
                var hi=entry.max_xyz;
                float scale=Mathf.Min(type.width/(hi[0]-lo[0]),type.length/(hi[2]-lo[2]));
                type.height=(hi[1]-lo[1])*scale;
                if(!float.IsFinite(type.height)||type.height<=0)throw new InvalidDataException("E1 invalid bounds");
                type.visualSize=new Vector3(type.width,type.height,type.length);
            }
        }

        public void Facilities(ObjectRegistry registry,string dir)
        {
            foreach(var e in assets.Where(v=>string.IsNullOrEmpty(v.appearance))){
                var facility=registry.objects.Single(o=>o.kind=="obstacle" && o.object_type==e.type);
                facility.visual=e.mesh;
                facility.physical_instance_id+="-E1";
            }
            string folder=Directory.CreateDirectory(Path.Combine(dir,"EnvironmentMetadata")).FullName;
            File.WriteAllText(Path.Combine(folder,"role14_e1.json"),sourceText);
        }
    }

    // E101 is an offline export. The same indexed mesh is rendered for RGB and the instance pass.
    internal sealed class E1Meshes : IDisposable
    {
        readonly List<UnityEngine.Object> generated=new List<UnityEngine.Object>();
        T Own<T>(T obj) where T:UnityEngine.Object
        {
            generated.Add(obj);
            obj.hideFlags=HideFlags.DontSave;
            return obj;
        }
        static int Count(BinaryReader r,int limit)
        {
            int n=r.ReadInt32();
            if(n<=0||n>limit)throw new InvalidDataException("Invalid E1 count "+n);
            return n;
        }
        // Sharing immutable geometry leaves each instance its own renderer, transform and mask pass.
        readonly Dictionary<string,(Mesh mesh,Material[] surfaces)> cache=new Dictionary<string,(Mesh,Material[])>();
        (Mesh mesh,Material[] surfaces) Load(string id)
        {
            if(cache.TryGetValue(id,out var resource))return resource;
            var shader=Resources.Load<Shader>("Maritime/E1/MaritimeSurface");
            if(!shader || !shader.isSupported || !SystemInfo.SupportsTextureFormat(TextureFormat.BC7))
                throw new NotSupportedException("E1 requires a BC7-capable GPU and Built-in Standard lighting");
            var file=Resources.Load<TextAsset>("Maritime/"+id);
            using var zipped=new GZipStream(new MemoryStream(file.bytes),CompressionMode.Decompress);
            using var r=new BinaryReader(zipped);
            if(r.ReadUInt32()!=0x31303145)throw new InvalidDataException("Invalid E101 pack");
            int n=Count(r,500000);
            int parts=Count(r,64);
            var textures=new Texture2D[Count(r,64)];
            Vector3 Vec()=>new Vector3(r.ReadSingle(),r.ReadSingle(),r.ReadSingle());
            Color RGB()=>new Color(r.ReadSingle(),r.ReadSingle(),r.ReadSingle(),1);
            var points=new Vector3[n];var normals=new Vector3[n];var uv=new Vector2[n];var colors=new Color[n];
            for(int i=0;i<n;i++){
                points[i]=Vec();normals[i]=Vec();uv[i]=new Vector2(r.ReadSingle(),r.ReadSingle());colors[i]=RGB();
            }
            for(int i=0;i<textures.Length;i++){
                bool srgb=r.ReadInt32()==1;
                int bytes=Count(r,16000000), w=Count(r,2048), h=Count(r,2048), levels=Count(r,13);
                var tex=Own(new Texture2D(w,h,TextureFormat.BC7,levels,!srgb));
                tex.name=id+"-"+i;
                tex.wrapMode=TextureWrapMode.Repeat;
                tex.filterMode=FilterMode.Trilinear;
                tex.anisoLevel=4;
                tex.LoadRawTextureData(r.ReadBytes(bytes));
                tex.Apply(false,true);
                textures[i]=tex;
            }
            var mesh=Own(new Mesh{name=id,indexFormat=IndexFormat.UInt32});
            mesh.vertices=points;mesh.normals=normals;mesh.uv=uv;mesh.colors=colors;mesh.subMeshCount=parts;
            var surfaces=new Material[parts];
            int tris=0;
            for(int i=0;i<parts;i++){
                var mat=Own(new Material(shader){name=id+"-mat"+i});
                int color=r.ReadInt32(),normal=r.ReadInt32(),mr=r.ReadInt32();
                if(color>=0)mat.SetTexture("_MainTex",textures[color]);
                if(normal>=0)mat.SetTexture("_Detail",textures[normal]);
                if(mr>=0)mat.SetTexture("_MetalRough",textures[mr]);
                mat.SetVector("_TintLinear",RGB());
                mat.SetFloat("_Metal",r.ReadSingle());
                mat.SetFloat("_Rough",r.ReadSingle());
                float bump=r.ReadSingle();
                mat.SetFloat("_Strength",normal>=0?bump:0f);
                mat.SetVector("_EmitLinear",RGB());
                surfaces[i]=mat;
                int count=Count(r,1500000);
                if(count%3!=0)throw new InvalidDataException("Broken triangles");
                var indices=new int[count];
                Buffer.BlockCopy(r.ReadBytes(count*4),0,indices,0,count*4);
                mesh.SetTriangles(indices,i,false);
                tris+=count/3;
            }
            if(zipped.ReadByte()!=-1)throw new InvalidDataException("Unexpected E1 bytes");
            mesh.RecalculateBounds();mesh.RecalculateTangents();
            cache.Add(id,(mesh,surfaces));
            Debug.Log($"Loaded {id} triangles={tris} materials={parts} maps={textures.Length}");
            return (mesh,surfaces);
        }

        public void Spawn(string id,Transform body,BoxCollider hull,bool traffic)
        {
            Place(id,body,hull.size,Vector3.zero,traffic?hull:null);
        }

        // The available envelope is in body-local axes. For facilities, offset.y is the world deck height.
        public void Place(string id,Transform body,Vector3 size,Vector3 offset,BoxCollider hull=null)
        {
            var (mesh,surfaces)=Load(id);
            bool traffic=hull!=null;
            var b=mesh.bounds;
            var child=new GameObject(id).transform;
            child.SetParent(body,false);
            float scale=Mathf.Min(size.x/b.size.x,size.z/b.size.z);
            if(!traffic)scale=Mathf.Min(scale,size.y/b.size.y);
            child.localScale=Vector3.one*scale;
            // Traffic body origin is +0.15 m. Source vessel origins lie on the waterline.
            float y=traffic?-.15f:offset.y-body.position.y-b.min.y*scale;
            child.localPosition=new Vector3(offset.x-b.center.x*scale,y,offset.z-b.center.z*scale);
            if(traffic)hull.center=Vector3.up*(y+b.center.y*scale);
            child.gameObject.AddComponent<MeshFilter>().sharedMesh=mesh;
            child.gameObject.AddComponent<MeshRenderer>().sharedMaterials=surfaces;
            Debug.Log($"Placed {body.name} {id} size={b.size*scale:F3} scale={scale:F6}");
        }

        public void Dispose()
        {
            foreach(var obj in generated)if(obj)UnityEngine.Object.Destroy(obj);
            generated.Clear();cache.Clear();
        }
    }
}
