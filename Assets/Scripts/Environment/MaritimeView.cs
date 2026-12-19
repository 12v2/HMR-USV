using System;
using System.Collections.Generic;
using UnityEngine;

namespace HmrUsv
{
    // Original P1 proxies and VRX craft remain available alongside opt-in CC0 meshes.
    internal sealed class MaritimeView
    {
        readonly Transform parent, vessel;
        readonly bool harbor;
        readonly Dictionary<string,Material> materials=new Dictionary<string,Material>();
        readonly Shader standard=Shader.Find("Standard");

        public MaritimeView(Transform parent,Transform source,string scenario)
        {
            this.parent=parent;vessel=source;harbor=scenario=="S02"||scenario=="S08";
        }

        Material Surface(string html)
        {
            if(materials.TryGetValue(html,out var surface))return surface;
            if(!ColorUtility.TryParseHtmlString(html,out var color))throw new ArgumentException(html);
            surface=new Material(standard){name="P1 "+html,color=color,hideFlags=HideFlags.DontSave};
            surface.SetFloat("_Glossiness",.19f);
            materials.Add(html,surface);
            return surface;
        }
        readonly List<Mesh> meshes=new List<Mesh>();
        public void Dispose(){foreach(var mesh in meshes)UnityEngine.Object.Destroy(mesh);foreach(var m in materials.Values)UnityEngine.Object.Destroy(m);materials.Clear();}

        public Transform Spawn(MaritimeObject o)
        {
            Transform body;
            if(o.visual=="wamv")body=UnityEngine.Object.Instantiate(vessel,parent);
            else {body=new GameObject(o.object_id).transform;body.SetParent(parent,false);}
            body.name=o.object_id;
            body.SetPositionAndRotation(o.position,Quaternion.Euler(0,o.heading,0));
            var collider=body.gameObject.AddComponent<BoxCollider>();
            collider.size=o.local_size;
            if(o.visual=="wamv")collider.center=Vector3.up*.65f;
            collider.isTrigger=o.collider=="trigger";
            var size=o.local_size;
            if(o.visual.StartsWith("library/",StringComparison.Ordinal)){
                if(o.kind=="traffic")collider.center=Vector3.up*(size.y*.35f-.15f);
                void Detail(string asset,float x,float y,float z,float w,float h,float d){
                    meshes.Add(MaritimeMesh.Load(asset,body,Vector3.Scale(size,new Vector3(w,h,d)),size.y*y,
                        Surface,x*size.x,z*size.z));
                }
                if(o.object_type=="island"){
                    // Composite landform and vegetation use the same local frame as the collision proxy.
                    float sign=o.position.x<0?-1:1;
                    Detail("platform_beach",0,-.34f,0,1,.24f,1);
                    Detail("platform_grass",0,-.25f,0,.84f,.12f,.78f);
                    Detail("rock_largeC",.11f*sign,-.11f,.07f,.44f,.41f,.46f);
                    Detail("rock_largeF",-.06f*sign,-.05f,.14f,.38f,.57f,.38f);
                    Detail("rock_largeA",-.26f*sign,-.16f,-.03f,.27f,.2f,.37f);
                    for(int j=0;j<7;j++){
                        float h=.30f+.084f*((j*3+o.object_id.Length)%4);
                        Detail(j%2==0?"tree_palmBend":"tree_palmDetailedTall",
                            sign*(j-3)*.095f,-.225f+h/2,-.23f+.04f*(j%3),.16f,h,.17f);
                    }
                }else if(o.object_type=="warehouse" || o.object_type=="tank" || o.object_type=="chimney"){
                    Detail("platform_stone",0,-.34f,0,1,.26f,1);
                    Detail(o.visual.Substring(8),0,.12f,0,.85f,.76f,.83f);
                }else meshes.Add(MaritimeMesh.Load(o.visual.Substring(8),body,size,collider.center.y,Surface));
                return body;
            }
            void Part(PrimitiveType shape,string paint,float x,float y,float z,float w,float h,float d)
            {
                var go=GameObject.CreatePrimitive(shape);
                var c=go.GetComponent<Collider>(); c.enabled=false; UnityEngine.Object.Destroy(c);
                go.transform.SetParent(body,false);
                go.transform.localPosition=Vector3.Scale(new Vector3(x,y,z),size);
                go.transform.localScale=Vector3.Scale(new Vector3(w,shape==PrimitiveType.Cylinder?h*.5f:h,d),size);
                go.GetComponent<Renderer>().sharedMaterial=Surface(paint);
            }
            void Block(string paint,float x,float y,float z,float w,float h,float d) =>
                Part(PrimitiveType.Cube,paint,x,y,z,w,h,d);
            void Drum(string paint,float y,float w,float h) =>
                Part(PrimitiveType.Cylinder,paint,0,y,0,w,h,w);
            const string dark="#354A56",white="#ECE7D9",yellow="#E9A829",steel="#81949D";
            string col=o.color;
            switch(o.visual){
                case "region": case "wamv": break;
                case "shore":
                    Block("#636F73",0,-.32f,0,1,.36f,1);
                    Block(col,0,-.12f,0,.98f,.12f,1);
                    // Low industrial skyline on the landward side.
                    int count=Mathf.Max(1,(int)(size.z/31));
                    for(int i=0;i<count;i++){
                        float z=(i+.5f)/count-.5f,h=.24f+.12f*(i%3);
                        Block(i%2==0?white:steel,0,h/2-.06f,z,.57f,h,.67f/count);
                        Block(dark,0,h-.04f,z,.6f,.04f,.71f/count);
                        Block("#344D61",-Mathf.Sign(o.position.x)*.285f,h*.44f,z,.009f,.055f,.59f/count);
                    }
                    break;
                case "quay":
                    // Waterline is -0.35 in normalized coordinates.
                    Block(col,0,-.405f,0,1,.19f,1);
                    Block("#697175",0,-.304f,0,.97f,.012f,.95f);
                    for(int i=0;i<5;i++){
                        float x=(i-2)*.19f;
                        Block(i%2==0?"#B14B34":"#386482",x,-.24f,.15f,.15f,.115f,.24f);
                        Block(yellow,x,-.295f,-.43f,.12f,.006f,.03f);
                        Block(dark,x,-.347f,-.49f,.04f,.108f,.02f);
                    }
                    if(harbor){
                        const string crane="#E28A29";
                        foreach(float x in new[]{-.27f,.27f}){
                            foreach(float z in new[]{-.26f,.32f}){
                                Block(dark,x,-.265f,z,.057f,.068f,.1f);
                                Block(crane,x,.045f,z,.028f,.58f,.053f);
                            }
                            Block(crane,x,.32f,.03f,.04f,.075f,.68f);
                        }
                        Block(crane,0,.38f,-.26f,.92f,.056f,.064f);
                        Block(crane,0,.38f,.32f,.92f,.056f,.064f);
                        Block(dark,-.15f,.404f,.03f,.11f,.034f,.68f);
                        Block(white,.22f,.274f,-.26f,.09f,.084f,.12f);
                        Block("#2F5265",.22f,.283f,-.324f,.075f,.038f,.01f);
                        foreach(float x in new[]{-.19f,-.11f})
                            Block(dark,x,.224f,-.26f,.005f,.26f,.012f);
                        Block(yellow,-.15f,.09f,-.26f,.16f,.03f,.075f);
                    }
                    break;
                case "pier":
                    Drum(dark,-.34f,1,.32f); Drum(col,.09f,.66f,.61f);
                    Drum(yellow,-.135f,.69f,.08f);
                    Block(col,0,.435f,0,1,.13f,.97f);
                    break;
                case "island":
                    Part(PrimitiveType.Sphere,"#9D927F",0,-.27f,0,1,.46f,1);
                    Part(PrimitiveType.Sphere,col,-.09f,-.08f,.01f,.77f,.69f,.93f);
                    Part(PrimitiveType.Sphere,"#597855",.09f,.08f,-.1f,.6f,.84f,.57f);
                    Part(PrimitiveType.Sphere,"#797D73",.22f,-.1f,.16f,.47f,.54f,.6f);
                    break;
                case "rock": case "reef":
                    Part(PrimitiveType.Sphere,col,-.13f,0,0,.74f,1,.89f);
                    Part(PrimitiveType.Sphere,"#605F58",.16f,-.15f,.15f,.68f,.7f,.7f);
                    break;
                case "mooring":
                    Drum(dark,-.35f,1,.3f); Drum(col,.06f,.65f,.56f); Drum(yellow,.42f,.89f,.16f);
                    break;
                case "pen": case "ring":
                    foreach(int i in new[]{-1,1}){
                        Block(col,i*.46f,-.19f,0,.08f,.62f,1);
                        Block(col,0,-.19f,i*.46f,.84f,.62f,.08f);
                        if(o.visual=="pen")foreach(int j in new[]{-1,1})
                            Block(white,i*.46f,.2f,j*.46f,.035f,.6f,.035f);
                    }
                    break;
                case "net":
                    Block(white,0,.18f,0,1,.12f,.16f);
                    for(int i=-8;i<=8;i++)Block(col,i*.06f,-.13f,0,.009f,.74f,.1f);
                    break;
                case "log":
                    Part(PrimitiveType.Sphere,col,0,0,0,1,1,1);
                    break;
                case "barrel":
                    Drum(col,0,.91f,1);Drum(white,.25f,1,.09f);Drum(dark,-.25f,1,.08f);
                    break;
                case "container":
                    Block(col,0,0,0,1,1,.92f);
                    for(int i=-8;i<=8;i++)Block("#85372A",i*.059f,0,0,.013f,.96f,1);
                    break;
                case "debris":
                    Block(col,0,-.3f,0,1,.4f,1);
                    Block(white,.17f,.19f,0,.62f,.6f,.6f);
                    break;
                default:throw new InvalidOperationException("Missing visual "+o.visual);
            }
            return body;
        }
    }
}
