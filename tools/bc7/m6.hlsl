// BC7 模式 6 编码：每块 16 像素，主轴 + 最小二乘迭代，端点 4 种末位全试，索引穷举
StructuredBuffer<uint> I:register(t0); RWStructuredBuffer<uint4> O:register(u0); RWStructuredBuffer<float> E:register(u1);
cbuffer B:register(b0){uint W,H,pad0,pad1;}
static const float w4[16]={0,4,9,13,17,21,26,30,34,38,43,47,51,55,60,64};
void put(inout uint4 o,inout uint pos,uint v,uint n){uint k=pos>>5,s=pos&31; uint4 m=uint4(k==0,k==1,k==2,k==3); o|=m*(v<<s); uint h=s?(v>>(32-s)):0; o|=uint4(0,m.xyz)*h; pos+=n;}
[numthreads(64,1,1)] void main(uint3 id:SV_DispatchThreadID,uint3 g:SV_GroupID,uint gi:SV_GroupIndex){
 uint b=g.y*65535*64+id.x; uint bw=W/4; if(b>=bw*(H/4))return; uint bx=(b%bw)*4,by=(b/bw)*4,i,j;
 float4 p[16]; float4 m=0,lo=255,hi=0;
 [unroll]for(i=0;i<16;i++){uint c=I[(by+i/4)*W+bx+i%4]; p[i]=float4(c&255,(c>>8)&255,(c>>16)&255,c>>24); m+=p[i]; lo=min(lo,p[i]); hi=max(hi,p[i]);}
 m/=16; float4x4 cv=0; [unroll]for(i=0;i<16;i++){float4 d=p[i]-m; cv[0]+=d.x*d;cv[1]+=d.y*d;cv[2]+=d.z*d;cv[3]+=d.w*d;}
 float4 ax=hi-lo; [unroll]for(i=0;i<8;i++){ax=mul(cv,ax); float q=max(max(abs(ax.x),abs(ax.y)),max(abs(ax.z),abs(ax.w))); ax=q>0?ax/q:ax;}
 float L=dot(ax,ax); float t0=0,t1=0; if(L>1e-6){[unroll]for(i=0;i<16;i++){float t=dot(p[i]-m,ax)/L; t0=min(t0,t); t1=max(t1,t);}}
 float4 e0=clamp(m+ax*t0,0,255),e1=clamp(m+ax*t1,0,255);
 float best=1e30; uint4 q0=0,q1=0; uint P0=0,P1=0; uint ix[16]; [unroll]for(i=0;i<16;i++)ix[i]=0;
 [loop]for(uint it=0;it<ITER;it++){
  float rb=1e30; uint ri[16]; [unroll]for(i=0;i<16;i++)ri[i]=0;
  [loop]for(uint k=0;k<4;k++){
   uint a0=k&1,a1=k>>1; uint4 u0=(uint4)clamp(round((e0-a0)/2),0,127),u1=(uint4)clamp(round((e1-a1)/2),0,127); float4 v0=u0*2+a0,v1=u1*2+a1;
   float4 pal[16]; [unroll]for(j=0;j<16;j++)pal[j]=floor(((64-w4[j])*v0+w4[j]*v1+32)/64);
   float err=0; uint ti[16]; [loop]for(i=0;i<16;i++){float bd=1e30; uint bi=0; [unroll]for(j=0;j<16;j++){float4 d=p[i]-pal[j]; float e=dot(d,d); if(e<bd){bd=e;bi=j;}} err+=bd; ti[i]=bi;}
   if(err<rb){rb=err; ri=ti;}
   if(err<best){best=err;q0=u0;q1=u1;P0=a0;P1=a1;ix=ti;}
  }
  if(best<=0)break;
  float aa=0,ab=0,bb=0; float4 x=0,y=0; [unroll]for(i=0;i<16;i++){float s=w4[ri[i]]/64,r=1-s; aa+=r*r;ab+=r*s;bb+=s*s;x+=r*p[i];y+=s*p[i];}
  float D=aa*bb-ab*ab; if(abs(D)<1e-6)break; e0=clamp((x*bb-y*ab)/D,0,255); e1=clamp((y*aa-x*ab)/D,0,255);
 }
 if(ix[0]>7){uint4 t=q0;q0=q1;q1=t;uint s=P0;P0=P1;P1=s;[unroll]for(i=0;i<16;i++)ix[i]=15-ix[i];}
 uint4 o=0; uint pos=0; put(o,pos,64,7); [unroll]for(i=0;i<4;i++){put(o,pos,q0[i],7);put(o,pos,q1[i],7);} put(o,pos,P0,1);put(o,pos,P1,1); put(o,pos,ix[0],3); [unroll]for(i=1;i<16;i++)put(o,pos,ix[i],4);
 O[b]=o; E[b]=best;
}
