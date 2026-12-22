Shader "HMR/Maritime E1"
{
    Properties
    {
        _MainTex("Albedo",2D)="white" {}
        _Detail("Tangent normal",2D)="bump" {}
        _MetalRough("Metallic roughness",2D)="white" {}
        _TintLinear("Linear tint",Vector)=(1,1,1,1)
        _EmitLinear("Linear emission",Vector)=(0,0,0,1)
        _Metal("Metal",Float)=0
        _Rough("Rough",Float)=1
        _Strength("Normal strength",Float)=0
    }
    SubShader
    {
        Tags {"RenderType"="Opaque" "Queue"="Geometry"}
        Cull Back
        CGPROGRAM
        #pragma surface surf Standard fullforwardshadows addshadow
        #pragma target 3.5
        sampler2D _MainTex, _MetalRough, _Detail;
        half4 _TintLinear, _EmitLinear;
        half _Metal,_Rough,_Strength;
        struct Input {float2 uv_MainTex; float4 color : COLOR;};
        void surf(Input IN,inout SurfaceOutputStandard o)
        {
            half3 tint=_TintLinear.rgb * IN.color.rgb;
            half3 emission=_EmitLinear.rgb;
            #ifdef UNITY_COLORSPACE_GAMMA
                tint=LinearToGammaSpace(tint);
                emission=LinearToGammaSpace(emission);
            #endif
            half3 mr=tex2D(_MetalRough,IN.uv_MainTex).rgb;
            o.Albedo=tex2D(_MainTex,IN.uv_MainTex).rgb*tint;
            o.Metallic=saturate(_Metal*mr.b);
            o.Smoothness=saturate(1-_Rough*mr.g);
            o.Emission=emission;
            half3 n=tex2D(_Detail,IN.uv_MainTex).xyz*2-1;
            o.Normal=_Strength>0 ? normalize(half3(n.xy*_Strength,max(0.01h,n.z))) : half3(0,0,1);
            o.Alpha=1;
        }
        ENDCG
    }
    FallBack Off
}
