// SPDX-License-Identifier: GPL-3.0-or-later
precision highp float;
uniform vec2 uRes;
uniform float uTime;
uniform vec2 uPointer;
float hash(float n){ return fract(sin(n*91.345)*47453.21); }
float hash2(vec2 p){ p=fract(p*vec2(233.34,851.73)); p+=dot(p,p+23.45); return fract(p.x*p.y); }
float noise(vec2 p){ vec2 i=floor(p), f=fract(p); f=f*f*f*(f*(f*6.0-15.0)+10.0);
  return mix(mix(hash2(i),hash2(i+vec2(1,0)),f.x), mix(hash2(i+vec2(0,1)),hash2(i+vec2(1,1)),f.x), f.y); }
float fbm(vec2 p){ float v=0.0,a=0.5; for(int i=0;i<4;i++){ v+=a*noise(p); p=p*2.03+vec2(17.1,9.2); a*=0.5; } return v; }
mat2 rot(float a){ float c=cos(a),s=sin(a); return mat2(c,-s,s,c); }
vec3 over(vec3 col, vec4 t){ return col*(1.0-t.a)+t.rgb; }   // premultiplied layer
