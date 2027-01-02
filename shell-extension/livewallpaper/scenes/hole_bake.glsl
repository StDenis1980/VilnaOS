// SPDX-License-Identifier: GPL-3.0-or-later
// Run once: trace light past a non-rotating black hole (radius 1), disk in y=0.
uniform float uPass;
void main(){
  vec2 s=(gl_FragCoord.xy-0.5*uRes)/uRes.y; s=rot(0.0873)*s*1.7;
  float el=0.085, D=20.0;
  vec3 ro=D*vec3(0.0,sin(el),-cos(el)), fw=-normalize(ro), rt=normalize(cross(vec3(0,1,0),fw)), up=cross(fw,rt);
  vec3 pos=ro, vel=normalize(fw*1.45+rt*s.x+up*s.y);
  vec3 hv=cross(pos,vel); float h2=dot(hv,hv);
  vec2 h1=vec2(0.0), hb=vec2(0.0); float cap=0.0, n=0.0;
  for(int i=0;i<320;i++){
    float r=length(pos);
    if(r<1.02){ cap=1.0; break; }
    if(r>26.0 && dot(pos,vel)>0.0) break;
    float dt=clamp(0.06*r*r/(r+3.0),0.025,0.9);
    vec3 prev=pos;
    vel+=-1.5*h2*pos/pow(r,5.0)*dt;
    pos+=vel*dt;
    if(prev.y*pos.y<0.0){
      vec3 hp=mix(prev,pos,prev.y/(prev.y-pos.y)); float hr=length(hp.xz);
      if(hr>2.2 && hr<13.0){
        vec2 hit=vec2(hr,atan(hp.z,hp.x));
        if(n<0.5){ h1=hit; n=1.0; } else { hb=hit; break; }
      }
    }
  }
  gl_FragColor = uPass<0.5 ? vec4(h1,hb) : vec4(normalize(vel),cap);
}
