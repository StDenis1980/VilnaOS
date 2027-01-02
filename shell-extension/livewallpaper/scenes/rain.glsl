// SPDX-License-Identifier: GPL-3.0-or-later
uniform sampler2D uTex0, uTex1;
// still drops: returns the offset from the drop centre (in radii) and a mask
vec3 beads(vec2 p, float cell, float seed, float keep){
  vec2 q=p/cell, id=floor(q), f=q-id-0.5; float h=hash2(id+seed);
  if(h<keep) return vec3(0.0);
  vec2 o=(vec2(hash2(id+seed+1.0),hash2(id+seed+2.0))-0.5)*0.5;
  float life=fract(uTime*(0.004+0.006*hash2(id+seed+4.0))+h*13.0);
  float r=(0.10+0.24*hash2(id+seed+3.0))*smoothstep(0.0,0.03,life)*(1.0-smoothstep(0.75,1.0,life));
  vec2 d=f-o; d.y*=0.92+0.16*hash2(id+seed+5.0);
  d+=(noise(id+d*5.0)-0.5)*0.07;
  return vec3(d/max(r,0.001), smoothstep(1.0,0.82,length(d)/max(r,0.001)));
}
// one running drop in each 13 s window: two or three in half a minute
vec4 runner(vec2 p, out float trail){
  trail=0.0;
  float per=13.0, n=floor((uTime+5.0)/per), a=fract((uTime+5.0)/per)*per/8.0, asp=uRes.x/uRes.y;
  float h=hash(n*7.31+1.0), x0=(0.06+0.62*hash(n*3.17+2.0))*asp;
  float fade=1.0-smoothstep(1.0,1.6,a);                         // the wiped trail mists over again
  float s=clamp(a,0.0,1.0); s=s*s*(1.6-0.6*s)+0.035*sin(s*30.0+h*6.0)*s*(1.0-s);
  float y=1.10-1.30*s;
  float cx=x0+0.020*sin(p.y*17.0+h*40.0)+0.007*sin(p.y*53.0+h*9.0);
  float r=0.022+0.008*h;
  vec2 d=vec2(p.x-cx,p.y-y); d.y*=d.y>0.0?0.60:1.0;
  float m=a<1.0?smoothstep(1.0,0.82,length(d)/r):0.0;
  float above=p.y-y, in_=step(0.0,above)*fade;
  trail=in_*smoothstep(r*0.85,r*0.25,abs(p.x-cx))*(1.0-0.6*smoothstep(0.2,1.2,above));
  vec2 out_=d/r;
  float seg=r*1.5, k=floor(p.y/seg), hk=hash(k*5.3+n);
  vec2 bd=vec2(p.x-cx-(hk-0.5)*r*0.5, p.y-(k+0.5)*seg); float br=r*(0.16+0.22*hk)*in_;
  float bm=br>0.0001?smoothstep(1.0,0.75,length(bd)/br):0.0;
  if(bm>m){ m=bm; out_=bd/br; }
  return vec4(out_,m,0.0);
}
void main(){
  vec2 uv=gl_FragCoord.xy/uRes; float asp=uRes.x/uRes.y, t=uTime;
  vec2 p=vec2(uv.x*asp,uv.y);
  vec3 fog=texture2D(uTex0,uv+uPointer*0.006).rgb;
  float mist=0.06+0.05*fbm(p*2.5);
  vec3 col=fog*1.22+vec3(0.55,0.62,0.75)*mist*0.55;
  // rain falling outside, behind the glass: far and fine, then nearer and longer
  float glow=dot(fog,vec3(0.3,0.5,0.2));
  for(int k=0;k<2;k++){
    float f=float(k), cols=70.0-f*30.0, rows=7.0-f*2.5, spd=1.25+f*0.35;
    vec2 q=vec2((p.x+p.y*0.07)*cols, (p.y+uTime*spd)*rows);
    float c=floor(q.x), h=hash(c+f*57.0+3.0);
    q.y+=h*41.0;
    float seg=floor(q.y), y=fract(q.y), on=step(0.74,hash2(vec2(c,seg)+f*11.0));
    float x=abs(fract(q.x)-0.25-0.5*hash2(vec2(seg,c))), line=smoothstep(0.07+0.03*f,0.0,x);
    float len=smoothstep(0.30,0.45,y)*smoothstep(0.78,0.45,y);
    col+=(vec3(0.30,0.36,0.48)+fog*1.5)*line*len*on*(0.28+0.10*f);
  }
  vec3 drop=vec3(0.0); float tr=0.0;
  vec3 b;
  b=beads(p,0.022,2.0,0.80); if(b.z>drop.z) drop=b;
  b=beads(p+3.1,0.045,17.0,0.80); if(b.z>drop.z) drop=b;
  b=beads(p+7.7,0.095,31.0,0.80); if(b.z>drop.z) drop=b;
  vec4 r=runner(p,tr); if(r.z>drop.z) drop=r.xyz;
  col=mix(col,texture2D(uTex1,uv).rgb*0.98,tr*0.75);            // the trail wipes the mist
  if(drop.z>0.0){
    vec2 n=drop.xy; float l=clamp(length(n),0.0,1.0);
    vec2 ruv=uv-n*vec2(1.0/asp,1.0)*0.085*(0.4+0.6*l);          // a drop is a small lens
    vec3 c=texture2D(uTex1,clamp(ruv,0.0,1.0)).rgb*1.18;
    c*=1.0-0.55*smoothstep(0.55,1.0,l);
    c+=vec3(0.75,0.85,1.0)*smoothstep(0.40,0.0,length(n-vec2(-0.32,0.40)))*0.65;
    c+=vec3(1.0,0.85,0.65)*smoothstep(0.35,0.95,l)*smoothstep(0.2,-0.9,n.y)*0.20;
    col=mix(col,c,drop.z);
  }
  col*=1.0-0.35*dot(uv-0.5,uv-0.5);
  gl_FragColor=vec4(col,1.0);
}
