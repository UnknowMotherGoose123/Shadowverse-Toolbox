// BC7 模式 5：颜色和透明度各用一套 2 位索引，四种通道轮换
StructuredBuffer<uint> I:register(t0); RWStructuredBuffer<uint4> O:register(u0); RWStructuredBuffer<float> E:register(u1); cbuffer B:register(b0){uint W,H,pad0,pad1;}
static const float wt[4]={0,21,43,64};
void put(inout uint4 o,inout uint pos,uint v,uint n){uint k=pos>>5,s=pos&31; uint4 m=uint4(k==0,k==1,k==2,k==3); o|=m*(v<<s); uint h=s?(v>>(32-s)):0; o|=uint4(0,m.xyz)*h; pos+=n;}
float3 ex(uint3 x){return (x<<1)|(x>>6);}
[numthreads(64,1,1)] void main(uint3 id:SV_DispatchThreadID,uint3 g:SV_GroupID){
 uint b=g.y*65535*64+id.x,bw=W/4; if(b>=bw*(H/4))return; float best=E[b]; if(best<=SKIP)return; uint bx=(b%bw)*4,by=(b/bw)*4,i,j; float4 q[16]; [unroll]for(i=0;i<16;i++){uint c=I[(by+i/4)*W+bx+i%4]; q[i]=float4(c&255,(c>>8)&255,(c>>16)&255,c>>24);}
 uint4 o=0; bool hit=false;
 [loop]for(uint ro=0;ro<4;ro++){ float3 p[16]; float a[16]; float3 m=0; float al=255,ah=0; [unroll]for(i=0;i<16;i++){float4 v=q[i]; if(ro==1)v=v.wyzx; else if(ro==2)v=v.xwzy; else if(ro==3)v=v.xywz; p[i]=v.xyz;a[i]=v.w;m+=p[i];al=min(al,v.w);ah=max(ah,v.w);} m/=16;
  uint A0=0,A1=0,ai[16]; float ab=1e30,x0=al,x1=ah; [unroll]for(i=0;i<16;i++)ai[i]=0;
  [loop]for(uint s=0;s<3;s++){uint u0=(uint)clamp(round(x0),0,255),u1=(uint)clamp(round(x1),0,255); float er=0; uint ti[16]; [loop]for(i=0;i<16;i++){float bd=1e30;uint bi=0;[unroll]for(j=0;j<4;j++){float d=a[i]-floor(((64-wt[j])*u0+wt[j]*u1+32)/64); d*=d; if(d<bd){bd=d;bi=j;}} er+=bd;ti[i]=bi;} if(er<ab){ab=er;A0=u0;A1=u1;ai=ti;} float c0=0,c1=0,c2=0,xx=0,yy=0;[loop]for(i=0;i<16;i++){float w=wt[ti[i]]/64,r=1-w;c0+=r*r;c1+=r*w;c2+=w*w;xx+=r*a[i];yy+=w*a[i];} float D=c0*c2-c1*c1; if(ab<=0||abs(D)<1e-6)break; x0=(xx*c2-yy*c1)/D;x1=(yy*c0-xx*c1)/D;}
  if(ab>=best)continue; float3x3 cv=0; [unroll]for(i=0;i<16;i++){float3 d=p[i]-m;cv[0]+=d.x*d;cv[1]+=d.y*d;cv[2]+=d.z*d;} float3 ax=cv[0]; float bd=cv[0].x; if(cv[1].y>bd){bd=cv[1].y;ax=cv[1];} if(cv[2].z>bd)ax=cv[2]; [loop]for(i=0;i<6;i++){ax=mul(cv,ax);float z=max(abs(ax.x),max(abs(ax.y),abs(ax.z)));ax=z>0?ax/z:ax;}
  float L=dot(ax,ax),t0=0,t1=0; if(L>1e-6)[loop]for(i=0;i<16;i++){float t=dot(p[i]-m,ax)/L;t0=min(t0,t);t1=max(t1,t);} float3 e0=clamp(m+ax*t0,0,255),e1=clamp(m+ax*t1,0,255); uint3 C0=0,C1=0; uint ci[16]; [unroll]for(i=0;i<16;i++)ci[i]=0; float cb=1e30;
  [loop]for(uint it=0;it<ITER;it++){uint3 u0=(uint3)clamp(round(e0*127/255),0,127),u1=(uint3)clamp(round(e1*127/255),0,127); float3 v0=ex(u0),v1=ex(u1); float er=0;uint ti[16];[loop]for(i=0;i<16;i++){float bb=1e30;uint bi=0;[unroll]for(j=0;j<4;j++){float3 d=p[i]-floor(((64-wt[j])*v0+wt[j]*v1+32)/64);float e=dot(d,d);if(e<bb){bb=e;bi=j;}}er+=bb;ti[i]=bi;} if(er<cb){cb=er;C0=u0;C1=u1;ci=ti;} float c0=0,c1=0,c2=0;float3 xx=0,yy=0;[loop]for(i=0;i<16;i++){float w=wt[ti[i]]/64,r=1-w;c0+=r*r;c1+=r*w;c2+=w*w;xx+=r*p[i];yy+=w*p[i];} float D=c0*c2-c1*c1;if(cb<=0||abs(D)<1e-6)break;e0=clamp((xx*c2-yy*c1)/D,0,255);e1=clamp((yy*c0-xx*c1)/D,0,255);}
  if(cb+ab>=best)continue; best=cb+ab; hit=true; if(ci[0]>1){uint3 t=C0;C0=C1;C1=t;[unroll]for(i=0;i<16;i++)ci[i]=3-ci[i];} if(ai[0]>1){uint t=A0;A0=A1;A1=t;[unroll]for(i=0;i<16;i++)ai[i]=3-ai[i];}
  o=0;uint pos=0;put(o,pos,32,6);put(o,pos,ro,2);[unroll]for(i=0;i<3;i++){put(o,pos,C0[i],7);put(o,pos,C1[i],7);}put(o,pos,A0,8);put(o,pos,A1,8);[unroll]for(i=0;i<16;i++)put(o,pos,ci[i],i?2:1);[unroll]for(i=0;i<16;i++)put(o,pos,ai[i],i?2:1);}
 if(hit){O[b]=o;E[b]=best;}
}
