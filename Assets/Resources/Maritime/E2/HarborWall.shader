Shader "HMR/HarborWall"
{
    Properties
    {
        _Base("Concrete",Color)=(.53,.52,.48,1)
        _Wet("Tidal band",Color)=(.20,.26,.24,1)
    }
    SubShader
    {
        Tags { "RenderType"="Opaque" "Queue"="Geometry" }
        CGPROGRAM
        #pragma surface surf Standard fullforwardshadows addshadow
        #pragma target 3.5
        fixed4 _Base,_Wet;
        struct Input {float3 worldPos;float3 worldNormal;};
        float noise21(float2 x)
        {
            float3 p=frac(x.xyx*float3(.1031,.1030,.0973));
            p+=dot(p,p.yzx+33.33);
            return frac((p.x+p.y)*p.z);
        }
        float valueNoise(float2 p)
        {
            float2 f=frac(p),i=floor(p);
            f=f*f*(3-2*f);
            return lerp(lerp(noise21(i),noise21(i+float2(1,0)),f.x),
                        lerp(noise21(i+float2(0,1)),noise21(i+1),f.x),f.y);
        }
        void surf(Input IN,inout SurfaceOutputStandard o)
        {
            float3 p=IN.worldPos;
            float2 uv=abs(IN.worldNormal.y)>.9?p.xz:float2(abs(IN.worldNormal.z)>.9?p.x:p.z,p.y);
            float patina=valueNoise(uv*float2(.46,1.2));
            float stains=valueNoise(uv*float2(4,.45));
            float wet=1-smoothstep(.2,.96,p.y+.18*(patina-.5));
            float jointDist=abs(frac(uv.x*.25+.5)-.5)*4;
            float aa=max(.015,fwidth(uv.x));
            float groove=(1-smoothstep(.006,.014+aa,jointDist))*.015/aa;
            float variation=.84+.14*patina+.15*stains-.22*groove;
            o.Albedo=lerp(_Base.rgb,_Wet.rgb,wet)*variation;
            o.Smoothness=.15+.39*wet;
            o.Metallic=0;o.Alpha=1;
        }
        ENDCG
    }
    FallBack Off
}
