// BC7 双分区：MODE 1（不透明，RGB 6 位 + 子集共用末位，3 位索引）、MODE 7（带透明，RGBA 5 位 + 各自末位，2 位索引）
StructuredBuffer<uint> I:register(t0); RWStructuredBuffer<uint4> O:register(u0); RWStructuredBuffer<float> E:register(u1); cbuffer B:register(b0){uint W,H,pad0,pad1;}
static const uint PT[64]={52428,34952,61166,60616,51328,65260,65224,60544,51200,65516,65152,59392,65512,65280,65520,61440,63248,142,28928,2254,140,29456,12544,36046,2188,12560,26214,13932,6120,4080,29070,14748,43690,61680,23130,13260,15420,21930,38550,42330,29646,5064,12876,15324,27030,49980,39270,1632,626,1252,20032,10016,51510,37740,14790,25500,37686,40134,33150,59160,52464,4044,30532,60962};
static const uint AN[64]={15,15,15,15,15,15,15,15,15,15,15,15,15,15,15,15,15,2,8,2,2,8,8,15,2,8,2,2,8,8,2,2,15,15,6,8,2,8,15,15,2,8,2,2,2,15,15,6,6,2,6,8,15,15,2,2,15,15,15,15,15,2,2,15};

#if MODE==1
#define NI 8
#define IB 3
#define NP 2
#define QM 127.0
#define QX 63
static const float wt[8]={0,9,18,27,37,46,55,64};
float4 ex(uint4 c,uint p){uint4 x=c*2+p; float4 r=(x<<1)|(x>>6); r.w=255; return r;}
#else
#define NI 4
#define IB 2
#define NP 4
#define QM 63.0
#define QX 31
static const float wt[4]={0,21,43,64};
float4 ex(uint4 c,uint p){uint4 x=c*2+p; return (x<<2)|(x>>4);}
#endif
void put(inout uint4 o,inout uint pos,uint v,uint n){uint k=pos>>5,s=pos&31; uint4 m=uint4(k==0,k==1,k==2,k==3); o|=m*(v<<s); uint h=s?(v>>(32-s)):0; o|=uint4(0,m.xyz)*h; pos+=n;}
static float4 px[16];
float4 axis(float4x4 cv,float4 a,uint n){[loop]for(uint i=0;i<n;i++){a=mul(cv,a); float q=max(max(abs(a.x),abs(a.y)),max(abs(a.z),abs(a.w))); a=q>0?a/q:a;} return a;}
float resid(uint mask){float n=0; float4 m=0; uint i; [loop]for(i=0;i<16;i++)if((mask>>i)&1){m+=px[i];n++;} m/=n; float4x4 cv=0; [loop]for(i=0;i<16;i++)if((mask>>i)&1){float4 d=px[i]-m; cv[0]+=d.x*d;cv[1]+=d.y*d;cv[2]+=d.z*d;cv[3]+=d.w*d;}
 float tr=cv[0].x+cv[1].y+cv[2].z+cv[3].w; if(tr<1e-3)return 0; float4 a=cv[0]; float bd=cv[0].x; if(cv[1].y>bd){bd=cv[1].y;a=cv[1];} if(cv[2].z>bd){bd=cv[2].z;a=cv[2];} if(cv[3].w>bd)a=cv[3];
 a=axis(cv,a,3); float4 b=mul(cv,a); return max(0,tr-dot(a,b)/max(dot(a,a),1e-9));}
float fit(uint mask,out uint4 q0,out uint4 q1,out uint P0,out uint P1,inout uint ix[16]){
 float n=0; float4 m=0,lo=255,hi=0; uint i,j; q0=q1=0;P0=P1=0; [loop]for(i=0;i<16;i++)if((mask>>i)&1){m+=px[i];n++;lo=min(lo,px[i]);hi=max(hi,px[i]);} m/=n; float4x4 cv=0; [loop]for(i=0;i<16;i++)if((mask>>i)&1){float4 d=px[i]-m; cv[0]+=d.x*d;cv[1]+=d.y*d;cv[2]+=d.z*d;cv[3]+=d.w*d;}
 float4 ax=axis(cv,hi-lo,1); {float4 a=cv[0]; float bd=cv[0].x; if(cv[1].y>bd){bd=cv[1].y;a=cv[1];} if(cv[2].z>bd){bd=cv[2].z;a=cv[2];} if(cv[3].w>bd)a=cv[3]; ax=axis(cv,a,6);}
 float L=dot(ax,ax),t0=0,t1=0; if(L>1e-6)[loop]for(i=0;i<16;i++)if((mask>>i)&1){float t=dot(px[i]-m,ax)/L; t0=min(t0,t);t1=max(t1,t);}
 float4 e0=clamp(m+ax*t0,0,255),e1=clamp(m+ax*t1,0,255); float best=1e30;
 [loop]for(uint it=0;it<ITER;it++){ float rb=1e30; uint ri[16]; [unroll]for(i=0;i<16;i++)ri[i]=0;
  [loop]for(uint k=0;k<NP;k++){ uint a0=k&1,a1=NP==2?a0:k>>1; uint4 u0=(uint4)clamp(round((e0*QM/255-a0)/2),0,QX),u1=(uint4)clamp(round((e1*QM/255-a1)/2),0,QX); float4 v0=ex(u0,a0),v1=ex(u1,a1); float4 pal[NI]; [unroll]for(j=0;j<NI;j++)pal[j]=floor(((64-wt[j])*v0+wt[j]*v1+32)/64);
   float err=0; uint ti[16]; [loop]for(i=0;i<16;i++){ti[i]=0; if((mask>>i)&1){float bd=1e30; uint bi=0; [unroll]for(j=0;j<NI;j++){float4 d=px[i]-pal[j]; float e=dot(d,d); if(e<bd){bd=e;bi=j;}} err+=bd; ti[i]=bi;}}
   if(err<rb){rb=err;ri=ti;} if(err<best){best=err;q0=u0;q1=u1;P0=a0;P1=a1;[unroll]for(i=0;i<16;i++)if((mask>>i)&1)ix[i]=ti[i];}}
  if(best<=0)break; float aa=0,ab=0,bb=0; float4 x=0,y=0; [loop]for(i=0;i<16;i++)if((mask>>i)&1){float s=wt[ri[i]]/64,r=1-s; aa+=r*r;ab+=r*s;bb+=s*s;x+=r*px[i];y+=s*px[i];} float D=aa*bb-ab*ab; if(abs(D)<1e-6)break; e0=clamp((x*bb-y*ab)/D,0,255);e1=clamp((y*aa-x*ab)/D,0,255);}
 return best;}
[numthreads(64,1,1)] void main(uint3 id:SV_DispatchThreadID,uint3 g:SV_GroupID){
 uint b=g.y*65535*64+id.x,bw=W/4; if(b>=bw*(H/4))return; float best=E[b]; if(best<=SKIP)return; uint bx=(b%bw)*4,by=(b/bw)*4,i,j; float am=255; [unroll]for(i=0;i<16;i++){uint c=I[(by+i/4)*W+bx+i%4]; px[i]=float4(c&255,(c>>8)&255,(c>>16)&255,c>>24); am=min(am,px[i].w);}
 if((am==255)!=(MODE==1))return;
 float re[TOP]; uint rp[TOP]; [unroll]for(i=0;i<TOP;i++){re[i]=1e30;rp[i]=0;}
 [loop]for(uint p=0;p<64;p++){float r=resid(PT[p])+resid(~PT[p]&0xffff); uint wi=0; [unroll]for(i=1;i<TOP;i++)if(re[i]>re[wi])wi=i; if(r<re[wi]){re[wi]=r;rp[wi]=p;}}
 uint4 o=0; bool hit=false;
 [loop]for(uint c=0;c<TOP;c++){ if(re[c]>=best)continue; uint pt=PT[rp[c]]; uint ix[16]; [unroll]for(i=0;i<16;i++)ix[i]=0; uint4 a0,a1,b0,b1; uint pa0,pa1,pb0,pb1; float er=fit(~pt&0xffff,a0,a1,pa0,pa1,ix); if(er>=best)continue; er+=fit(pt,b0,b1,pb0,pb1,ix); if(er>=best)continue; best=er; hit=true; uint an=AN[rp[c]];
  if(ix[0]>=NI/2){uint4 t=a0;a0=a1;a1=t;uint s=pa0;pa0=pa1;pa1=s;[unroll]for(i=0;i<16;i++)if(!((pt>>i)&1))ix[i]=NI-1-ix[i];}
  if(ix[an]>=NI/2){uint4 t=b0;b0=b1;b1=t;uint s=pb0;pb0=pb1;pb1=s;[unroll]for(i=0;i<16;i++)if((pt>>i)&1)ix[i]=NI-1-ix[i];}
  o=0; uint pos=0; 
#if MODE==1
  put(o,pos,2,2);put(o,pos,rp[c],6);[unroll]for(i=0;i<3;i++){put(o,pos,a0[i],6);put(o,pos,a1[i],6);put(o,pos,b0[i],6);put(o,pos,b1[i],6);} put(o,pos,pa0,1);put(o,pos,pb0,1);
#else
  put(o,pos,128,8);put(o,pos,rp[c],6);[unroll]for(i=0;i<4;i++){put(o,pos,a0[i],5);put(o,pos,a1[i],5);put(o,pos,b0[i],5);put(o,pos,b1[i],5);} put(o,pos,pa0,1);put(o,pos,pa1,1);put(o,pos,pb0,1);put(o,pos,pb1,1);
#endif
  [unroll]for(i=0;i<16;i++)put(o,pos,ix[i],(i==0||i==an)?IB-1:IB);}
 if(hit){O[b]=o;E[b]=best;}
}
