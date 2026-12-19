using System;
using System.IO;
using UnityEngine;
using UnityEngine.Rendering;

namespace HmrUsv
{
    // Static exports from the CC0 sources in Configs/MaritimeV1/assets.json.
    // Preserve palette boundaries. No runtime network, model code or image synthesis.
    internal static class MaritimeMesh
    {
        public static Mesh Load(string id, Transform parent, Vector3 size, float centre, Func<string,Material> palette, float x=0,float z=0)
        {
            var file=Resources.Load<TextAsset>("Maritime/"+id);
            if(!file)throw new FileNotFoundException("Missing marine mesh "+id);
            using var reader=new BinaryReader(new MemoryStream(file.bytes));
            int n=reader.ReadInt32();
            if(n<1 || n>512)throw new InvalidDataException(id);
            var colors=new Material[n];
            var triangles=new int[n][];
            var vertices=new System.Collections.Generic.List<Vector3>();
            for(int k=0;k<n;k++){
                colors[k]=palette("#"+BitConverter.ToString(reader.ReadBytes(3)).Replace("-",""));
                int count=reader.ReadInt32();
                if(count<3 || count%3!=0 || count>3000000)throw new InvalidDataException(id);
                triangles[k]=new int[count];
                for(int j=0;j<count;j++){
                    triangles[k][j]=vertices.Count;
                    vertices.Add(new Vector3(reader.ReadSingle(),reader.ReadSingle(),reader.ReadSingle()));
                }
            }
            if(reader.BaseStream.Position!=reader.BaseStream.Length)throw new InvalidDataException(id);
            var mesh=new Mesh{name=id,indexFormat=IndexFormat.UInt32};
            mesh.SetVertices(vertices);
            mesh.subMeshCount=n;
            for(int k=0;k<n;k++)mesh.SetTriangles(triangles[k],k);
            mesh.RecalculateNormals(); mesh.RecalculateBounds();
            var child=new GameObject(id).transform;
            child.SetParent(parent,false);
            var b=mesh.bounds;
            child.localScale=new Vector3(size.x/b.size.x,size.y/b.size.y,size.z/b.size.z);
            child.localPosition=new Vector3(x,centre,z)-Vector3.Scale(b.center,child.localScale);
            child.gameObject.AddComponent<MeshFilter>().sharedMesh=mesh;
            child.gameObject.AddComponent<MeshRenderer>().sharedMaterials=colors;
            return mesh;
        }
    }
}
