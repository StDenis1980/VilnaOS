// SPDX-License-Identifier: GPL-3.0-or-later
uniform sampler2D uTex0, uTex1, uTex2, uTex3, uTex4;
// Animation the way hand-drawn films do it: the lines are "redrawn" a few times a second
vec2 boil(vec2 uv,float k){ float s=floor(uTime*5.0); return uv+k*(vec2(noise(uv*vec2(140.0,90.0)+s*7.3),noise(uv*vec2(140.0,90.0)+s*3.1+9.0))-0.5); }
float graphite(){ return 0.72+0.55*noise(gl_FragCoord.xy*0.55); }                 // paper tooth
vec3 pen(vec3 col,float a){ return mix(col,vec3(0.17,0.17,0.20),clamp(a*graphite(),0.0,1.0)); }
void main(){
  vec2 uv=gl_FragCoord.xy/uRes; float asp=uRes.x/uRes.y, t=uTime, aa=1.5/uRes.y;
  vec2 p=vec2(uv.x*asp,uv.y);
  float hz=0.38, water=smoothstep(hz,hz-0.012,uv.y), depth=clamp((hz-uv.y)/hz,0.0,1.0);
  vec2 w=uv;
  w.x+=water*depth*0.0075*sin(uv.y*190.0/(0.4+depth)-t*1.6+noise(p*6.0)*5.0);     // the lake stirs
  vec3 col=texture2D(uTex0,boil(w,0.0009)).rgb;
  // clouds: soft hatching that drifts
  vec2 cq=vec2(p.x*1.5-t*0.018,p.y*4.2);
  float cl=smoothstep(0.50,0.78,fbm(cq+0.7*fbm(cq*2.0)))*smoothstep(0.66,0.80,uv.y);
  vec2 h=rot(0.5)*vec2(p.x-t*0.012,p.y);
  float st=smoothstep(0.55,0.95,noise(vec2(h.x*18.0,h.y*330.0)));
  col=pen(col,cl*st*0.55);
  // shimmer: short bright gaps and dark strokes travelling across the water
  float row=floor(uv.y*210.0), seg=noise(vec2(p.x*22.0-t*(0.5+hash(row))*0.9+hash(row*3.0)*40.0,row));
  float thin=smoothstep(0.5,0.1,abs(fract(uv.y*210.0)-0.5));
  col=mix(col,vec3(0.95,0.94,0.90),water*thin*smoothstep(0.76,0.90,seg)*0.75);
  col=pen(col,water*thin*smoothstep(0.24,0.08,seg)*0.35*(1.0-depth*0.5));
  // the boat crosses slowly and rocks, with its reflection and wake
  float bx=mod(0.62*asp-t*0.006+0.2,asp+0.4)-0.2, by=0.285+0.0025*sin(t*1.1);
  vec2 q=rot(0.025*sin(t*0.8))*(p-vec2(bx,by))/0.27;
  vec2 bu=q+vec2(0.5,0.34);
  if(bu.x>0.0&&bu.x<1.0&&bu.y>0.0&&bu.y<1.0) col=over(col,texture2D(uTex4,boil(bu,0.006)));
  vec2 ru=vec2(q.x+0.5+0.03*sin(p.y*260.0-t*2.0), 0.34-q.y*1.1-0.04);
  if(q.y<-0.05&&ru.x>0.0&&ru.x<1.0&&ru.y>0.0&&ru.y<1.0) col=mix(col,vec3(0.22,0.22,0.25),texture2D(uTex4,ru).a*0.28*thin*graphite());
  float wk=p.x-bx-0.085;
  if(wk>0.0&&wk<0.35) col=pen(col,smoothstep(0.0028,0.0,abs(abs(p.y-(by-0.032))-wk*0.07))*(1.0-wk/0.35)*0.6*step(0.35,noise(vec2(p.x*90.0+t*3.0,1.0))));
  // birds, two quick strokes each
  for(int i=0;i<6;i++){
    float f=float(i), s=0.012+0.005*hash(f+2.0);
    vec2 c=vec2(mod(0.5+t*0.020+0.055*f,asp+0.3)-0.15, 0.80+0.05*hash(f+7.0)+0.006*sin(t*0.7+f));
    vec2 b=(p-c)/s; float ax=abs(b.x);
    if(ax<1.3){ float y=sin(floor(t*8.0)/8.0*6.0+f*1.7)*0.45*ax+0.35*ax-0.25*ax*ax;
      col=pen(col,smoothstep(aa,-aa,(abs(b.y-y)-0.16*(1.2-ax))*s)); } }
  float gust=0.6+0.4*sin(t*0.5)+0.3*sin(t*0.23+1.0);
  col=over(col,texture2D(uTex1,boil(uv,0.0007)));
  float th=clamp((uv.y-0.30)/0.30,0.0,1.0);
  vec2 rustle=vec2(noise(p*30.0+vec2(t*1.5,0.0))-0.5,noise(p*30.0+vec2(5.0,t*1.3))-0.5)*0.006*gust;
  vec4 cr=texture2D(uTex2,boil(uv,0.0016)+rustle-vec2(sin(t*1.1-p.y*3.0)*0.0035*th*gust/asp,0.0));
  col=mix(col,col*(1.0-cr.a)+cr.rgb,1.0);
  float rh=clamp((uv.y-0.03)/0.22,0.0,1.0);
  col=over(col,texture2D(uTex3,boil(uv,0.0009)-vec2((sin(t*1.5-p.x*9.0)+0.4*sin(t*2.9-p.x*17.0))*0.0065*rh*rh*gust/asp,0.0)));
  vec2 v=uv-0.5; col*=1.0-0.22*dot(v,v);
  gl_FragColor=vec4(col,1.0);
}
