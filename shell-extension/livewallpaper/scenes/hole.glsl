// SPDX-License-Identifier: GPL-3.0-or-later
uniform sampler2D uBake0, uBake1;
float noise3(vec3 p){ vec3 i=floor(p), f=fract(p); f=f*f*(3.0-2.0*f);
  vec2 o=vec2(37.0,17.0)*i.z;
  return mix(mix(mix(hash2(i.xy+o),hash2(i.xy+o+vec2(1,0)),f.x),mix(hash2(i.xy+o+vec2(0,1)),hash2(i.xy+o+vec2(1,1)),f.x),f.y),
             mix(mix(hash2(i.xy+o+vec2(37,17)),hash2(i.xy+o+vec2(38,17)),f.x),mix(hash2(i.xy+o+vec2(37,18)),hash2(i.xy+o+vec2(38,18)),f.x),f.y),f.z); }
float streaks(float r,float a){ vec3 p=vec3(cos(a)*2.2,sin(a)*2.2,r*2.6);
  return 0.55*noise3(p)+0.30*noise3(p*vec3(2.0,2.0,2.7)+7.0)+0.15*noise3(p*vec3(5.0,5.0,6.0)+3.0); }
// smooth, nearly opaque disk; fine filaments only modulate it
float envelope(float r){ return smoothstep(2.25,3.0,r)*(1.0-smoothstep(6.0,12.8,r)); }
vec3 heat(float r){ vec3 c=mix(vec3(1.0,0.97,0.90),vec3(1.0,0.78,0.46),smoothstep(2.8,4.6,r));
  c=mix(c,vec3(1.0,0.50,0.17),smoothstep(4.6,7.5,r)); return mix(c,vec3(0.62,0.22,0.07),smoothstep(7.5,12.0,r)); }
float power_(float r,float phi){ return 3.6*pow(3.0/max(r,3.0),1.25)*(1.0+0.22*cos(phi)); }
vec4 disk(vec2 h){
  float r=h.x; if(r<2.2) return vec4(0.0);
  float w=2.4/pow(r,1.5), T=20.0, a=fract(uTime/T), b=fract(uTime/T+0.5);
  float n=mix(streaks(r,h.y+w*(a-0.5)*T), streaks(r+11.0,h.y+w*(b-0.5)*T), abs(a*2.0-1.0));
  float env=envelope(r);
  float flow=0.72+0.56*smoothstep(0.25,0.75,n);
  return vec4(heat(r)*power_(r,h.y)*flow, clamp(env*(1.15+0.5*n),0.0,1.0));
}
// light spilling around the disk: the same shape, sampled around the pixel
vec3 glowAt(vec2 uv){ vec2 h=texture2D(uBake0,uv).rg; if(h.x<2.2) return vec3(0.0);
  return heat(h.x)*power_(h.x,h.y)*envelope(h.x); }
vec3 bloom(vec2 uv,vec2 px){
  vec3 s=vec3(0.0);
  for(int k=0;k<3;k++){ float r=(k==0?0.008:(k==1?0.022:0.052)), w=(k==0?0.45:(k==1?0.32:0.23));
    vec3 q=vec3(0.0); float off=hash2(gl_FragCoord.xy+float(k))*0.785;
    for(int i=0;i<8;i++){ float a=float(i)*0.785+off; q+=glowAt(uv+vec2(cos(a),sin(a))*r*px); }
    s+=q*w/8.0; }
  return s;
}
// far objects only
// the few bright ones: a core, a halo, and thin rays on the brightest
vec3 bright(vec2 s,float sc,float th,float seed){
  vec2 g=s*sc, id=floor(g);
  float r=hash2(id+seed); if(r<th) return vec3(0.0);
  vec2 d=(fract(g)-0.5-(vec2(hash2(id+seed+3.1),hash2(id+seed+7.7))-0.5)*0.5)/sc;
  float m=0.25+0.95*pow(hash2(id+seed+5.0),2.0), l=length(d);
  float tw=0.85+0.15*sin(uTime*(0.4+1.6*hash2(id+seed+1.3))+r*40.0);
  float v=smoothstep(0.0030*m+0.0008,0.0,l)*1.4+exp(-l*230.0)*0.55;
  if(m>0.85) v+=(exp(-abs(d.y)*1100.0)*exp(-abs(d.x)*95.0)+exp(-abs(d.x)*1100.0)*exp(-abs(d.y)*95.0))*0.5;
  float fade=smoothstep(0.5/sc,0.2/sc,max(abs(d.x),abs(d.y)));
  return mix(vec3(0.68,0.80,1.0),vec3(1.0,0.83,0.62),hash2(id+seed+9.0))*v*m*tw*fade;
}
vec3 nebula(vec2 p,vec2 c,vec2 sz,vec3 a,vec3 b,float seed){
  vec2 d=(p-c)/sz; float f=fbm(p*5.0+seed+1.6*vec2(fbm(p*3.0+seed),fbm(p*3.0-seed)));
  float m=exp(-dot(d,d))*smoothstep(0.30,0.85,f);
  return mix(a,b,fbm(p*9.0+seed*2.0))*m*(0.5+1.2*smoothstep(0.55,0.8,fbm(p*14.0+seed)))*0.55;
}
vec3 galaxy(vec2 p,vec2 c,float size,float ang,float flat_,vec3 tone,float arms){
  vec2 q=rot(ang)*(p-c)/size; q.y/=flat_; float r=length(q), a=atan(q.y,q.x);
  if(r>2.5) return vec3(0.0);
  float s=0.5+0.5*cos(arms*(a+2.6*log(r+0.05))-uTime*0.02);
  return tone*exp(-r*3.2)*(0.25+0.9*s*s)*0.9+vec3(1.0,0.9,0.72)*exp(-r*r*40.0)*0.85;
}
vec3 stars(vec3 d,float sc,float th){
  vec2 g=vec2(atan(d.x,d.z),asin(clamp(d.y,-1.0,1.0)))*sc, id=floor(g), f=fract(g)-0.5;
  float r=hash2(id); if(r<th) return vec3(0.0);
  vec2 o=vec2(hash2(id+3.1),hash2(id+7.7))-0.5;
  float m=smoothstep(0.11,0.0,length(f-o*0.7))*(0.75+0.25*sin(uTime*(0.5+2.0*hash2(id+1.3))+r*40.0));
  return mix(vec3(0.70,0.80,1.0),vec3(1.0,0.86,0.66),hash2(id+9.0))*m*(0.18+2.1*pow(hash2(id+5.0),3.0));
}
void main(){
  vec2 uv=gl_FragCoord.xy/uRes; float asp=uRes.x/uRes.y, t=uTime;
  vec2 p=(gl_FragCoord.xy-0.5*uRes)/uRes.y;
  vec4 hit=texture2D(uBake0,uv), esc=texture2D(uBake1,uv);
  vec3 col=vec3(0.0);
  if(esc.a<0.5){
    vec3 d=normalize(esc.xyz);
    float band=exp(-pow(dot(d,normalize(vec3(0.35,1.0,-0.15)))*3.2,2.0));
    float neb=fbm(vec2(atan(d.x,d.z),d.y)*3.0+4.0);
    col=vec3(0.005,0.007,0.016)+vec3(0.09,0.06,0.13)*band*neb*neb*1.6;
    col+=stars(d,55.0,0.88)*0.8+stars(d,130.0,0.84)*(0.35+0.8*band)+stars(d,22.0,0.95);
    vec2 s=p+uPointer*0.008;
    col+=bright(s,7.0,0.72,11.0)+bright(s+0.37,15.0,0.88,29.0)*0.7;
    col+=nebula(s,vec2(-0.40*asp,0.30),vec2(0.34,0.17),vec3(0.75,0.20,0.40),vec3(0.20,0.35,0.85),3.0);
    col+=nebula(s,vec2(0.38*asp,-0.32),vec2(0.38,0.16),vec3(0.12,0.55,0.62),vec3(0.35,0.18,0.70),19.0);
    col+=galaxy(s,vec2(0.37*asp,0.31),0.055,0.5,0.45,vec3(0.55,0.68,1.0),2.0);
    col+=galaxy(s,vec2(-0.36*asp,-0.34),0.038,-0.7,0.75,vec3(1.0,0.72,0.55),3.0);
    col+=galaxy(s,vec2(0.40*asp,-0.14),0.030,-0.25,0.14,vec3(0.85,0.80,1.0),1.0);
    vec2 qs=rot(0.95)*(s-vec2(-0.20*asp,0.37));                     // quasar with jets
    float pulse=0.85+0.15*sin(t*0.7);
    col+=vec3(0.75,0.85,1.0)*pulse*(exp(-length(qs)*260.0)*1.6+exp(-abs(qs.y)*900.0)*exp(-abs(qs.x)*22.0)*0.55+exp(-abs(qs.x)*900.0)*exp(-abs(qs.y)*70.0)*0.4);
  }
  vec4 d1=disk(hit.rg), d2=disk(hit.ba);
  col=mix(col,d2.rgb,d2.a); col=mix(col,d1.rgb,d1.a);
  vec2 px=vec2(1.0/asp,1.0)/1.7;
  col+=bloom(uv,px)*0.42;
  vec2 q=rot(0.0873)*p*1.7;
  col+=vec3(1.0,0.62,0.30)*0.10*exp(-abs(q.y)*18.0)*exp(-abs(q.x)*2.2)*(esc.a>0.5?0.15:1.0);
  col=1.0-exp(-col*1.15);
  gl_FragColor=vec4(col+(hash2(gl_FragCoord.xy)-0.5)/200.0,1.0);
}
