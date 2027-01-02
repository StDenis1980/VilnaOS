// SPDX-License-Identifier: GPL-3.0-or-later
uniform sampler2D uTex0;
float wind(float t){ return 0.030*t+0.060*sin(t*0.21)+0.025*sin(t*0.53+1.7); }   // drift with gusts
float flakes(vec2 p, float cell, float speed, float rad, float soft, float seed){
  vec2 q=p;
  q.x-=wind(uTime+q.y*3.0)*(0.5+speed*6.0);
  q.y+=uTime*speed;
  q+=(vec2(noise(p*3.0+vec2(seed,uTime*0.15)),noise(p*3.0+vec2(uTime*0.12,seed)))-0.5)*0.07;   // eddies
  vec2 id=floor(q/cell), f=q/cell-id; float v=0.0;
  float h=hash2(id+seed);
  if(h>(cell<0.03?0.62:0.45)){
    float ph=h*40.0, w=0.8+1.6*hash2(id+seed+2.0);
    vec2 o=0.5+(vec2(hash2(id+1.0),hash2(id+5.0))-0.5)*0.4+vec2(sin(uTime*w+ph),cos(uTime*w*0.73+ph))*0.17;
    float r=rad*(0.55+0.9*hash2(id+3.0)), d=length((f-o)*cell);
    v=smoothstep(r*(1.0+soft),r*(1.0-min(soft,0.9)),d)*(0.55+0.45*hash2(id+7.0));
  }
  return v;
}
void main(){
  vec2 uv=gl_FragCoord.xy/uRes; float asp=uRes.x/uRes.y, t=uTime, px=1.0/uRes.y;
  vec2 p=vec2(uv.x*asp,uv.y);
  vec3 col=texture2D(uTex0,uv).rgb;
  float sky=smoothstep(0.50,0.62,uv.y);
  vec2 sg=p*55.0; vec2 sid=floor(sg); float sr=hash2(sid);
  if(sr>0.975) col+=smoothstep(0.14,0.0,length(fract(sg)-0.5))*(0.5+0.5*sin(t*1.2+sr*200.0))*sky*0.8;
  float ux=uRes.x/uRes.y;
  vec2 h=vec2(0.215,0.045);
  vec2 L[3]; L[0]=vec2(0.095,0.155); L[1]=vec2(0.0,0.345); L[2]=vec2(-0.173,0.158);
  for(int i=0;i<3;i++){ float fi=float(i), fl=0.90+0.10*noise(vec2(t*1.7,fi*9.0)); vec2 d=p-h-L[i];
    col+=vec3(1.0,0.56,0.18)*fl*0.14*exp(-length(d)*(i==0?15.0:28.0)); }
  for(int i=0;i<7;i++){                                   // round paper smoke puffs
    float f=float(i), a=fract(t*0.045+f/7.0);
    vec2 c=h+vec2(-0.080,0.635)+vec2(a*a*0.14+0.012*sin(a*9.0+f),a*0.30);
    float r=0.012+0.030*a, fade=smoothstep(0.0,0.08,a)*(1.0-a);
    col*=1.0-0.25*fade*smoothstep(r*1.25,r*0.8,length(p-c-vec2(-0.005,-0.008)));
    col=mix(col,vec3(0.80,0.85,0.96),smoothstep(r+px,r-px,length(p-c))*fade*0.85);
  }
  vec3 snow=vec3(0.91,0.94,1.0);
  col=mix(col,snow,flakes(p,0.016,0.018,0.0011,0.5,3.0)*0.50);
  col=mix(col,snow,flakes(p+7.0,0.024,0.028,0.0015,0.4,11.0)*0.62);
  col=mix(col,snow,flakes(p+13.0,0.040,0.043,0.0022,0.4,23.0)*0.80);
  col=mix(col,snow,flakes(p+19.0,0.075,0.062,0.0031,0.5,37.0)*0.88);
  col=mix(col,snow,flakes(p+29.0,0.210,0.095,0.0070,0.9,53.0)*0.40);
  gl_FragColor=vec4(col,1.0);
}
