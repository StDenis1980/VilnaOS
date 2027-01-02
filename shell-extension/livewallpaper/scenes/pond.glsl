// SPDX-License-Identifier: GPL-3.0-or-later
uniform sampler2D uTex0, uTex1, uTex2, uTex3, uTex4;
float caust(vec2 p){ vec2 i=floor(p), f=fract(p); float a=8.0,b=8.0;
  for(int y=-1;y<=1;y++) for(int x=-1;x<=1;x++){ vec2 g=vec2(float(x),float(y)), id=i+g;
    vec2 o=0.5+0.42*sin(uTime*0.7+6.283*vec2(hash2(id),hash2(id+4.0))); float d=length(g+o-f);
    if(d<a){b=a;a=d;} else if(d<b) b=d; }
  return pow(1.0-clamp(b-a,0.0,1.0),6.0); }
// the one koi: a slow loop, body curved into the turn, fins that paddle
const float LEN=0.94;
vec2 koiPos(out vec2 v){
  float a=uTime*0.050+2.35, asp=uRes.x/uRes.y; vec2 R=vec2(0.17*asp,0.13);
  v=normalize(vec2(-sin(a),cos(a))*R);
  return vec2(cos(a),sin(a))*R-vec2(0.07*asp,0.0);
}
vec4 fish(vec2 d){
  vec2 v, pos=koiPos(v);
  vec2 q=d-pos; q=vec2(dot(q,v),dot(q,vec2(-v.y,v.x)))/LEN;
  float s=clamp(0.5-q.x,0.0,1.0);
  q.y+=0.052*s*s*sin(uTime*1.8-s*4.2)-0.16*q.x*q.x+0.012;      // tail beat and turn
  vec4 c=vec4(0.0);
  for(int k=0;k<2;k++){                                          // paddling pectoral fins
    float side=k==0?1.0:-1.0;
    vec2 root=vec2(0.235,side*0.066), r=vec2(q.x,q.y*side)-vec2(root.x,abs(root.y));
    float ang=0.20*sin(uTime*1.35+(k==0?0.0:1.9))+0.05;
    r=rot(ang)*r;
    vec2 fuv=vec2(r.x/0.235+0.918, 0.824-r.y/0.235);
    if(fuv.x>0.0&&fuv.x<1.0&&fuv.y>0.0&&fuv.y<1.0) c+=texture2D(uTex4,fuv)*(1.0-c.a);
  }
  if(abs(q.x)<0.5&&abs(q.y)<0.1709){
    vec4 b=texture2D(uTex1,vec2(q.x+0.5,q.y/0.3418+0.5)); c=b+c*(1.0-b.a);
  }
  return c;
}
void main(){
  vec2 uv=gl_FragCoord.xy/uRes; float asp=uRes.x/uRes.y, t=uTime;
  vec2 p=(gl_FragCoord.xy-0.5*uRes)/uRes.y;
  vec2 grad=vec2(noise(p*5.0+vec2(t*0.35,0.0))-0.5, noise(p*5.0+vec2(7.0,-t*0.30))-0.5)*0.35;
  float ring=0.0;
  for(int i=0;i<2;i++){
    float f=float(i), per=17.0+6.0*f, n=floor((t+f*8.0)/per), age=clamp(fract((t+f*8.0)/per)*per/6.0,0.0,1.0);
    vec2 o=vec2((hash(n*3.7+f)-0.5)*1.5,(hash(n*5.9+f)-0.5)*0.85), dv=p-o; float l=length(dv), x=(l-age*0.30)*60.0;
    float w=sin(x*1.6)*exp(-x*x*0.08)*(1.0-age)*(1.0-age);
    grad+=dv/max(l,0.001)*w*0.9; ring+=w;
  }
  vec2 off=grad*0.016;
  vec3 col=texture2D(uTex0,uv+off*vec2(1.0/asp,1.0)).rgb*1.12;
  vec2 cp=(p+off*2.0)*8.0+vec2(noise(p*4.0+t*0.1),noise(p*4.0-t*0.1))*1.2;
  col+=vec3(0.55,0.75,0.55)*caust(cp)*0.24*(0.35+col);
  vec2 d=p+off*0.7;
  { vec4 sh=fish(d-vec2(0.060,-0.100)); col*=1.0-0.46*sh.a; }
  { vec4 k=fish(d); if(k.a>0.0){
      vec3 kc=k.rgb+k.a*vec3(0.5,0.65,0.45)*caust(cp*1.3)*0.20; kc=mix(kc,vec3(0.03,0.20,0.23)*k.a,0.09);
      col=col*(1.0-k.a)+kc; } }
  { vec2 v, pos=koiPos(v); vec2 mouth=pos+v*LEN*0.5;           // bubbles now and then
    float age=mod(t,11.0);
    for(int i=0;i<5;i++){ float f=float(i), a=age-f*0.28;
      if(a>0.0&&a<3.0){ vec2 c=mouth+v*0.012*f+vec2(0.012*sin(a*3.0+f),a*0.035); float r=0.004+0.002*hash(f)+a*0.001, l=length(p-c), fade=1.0-a/3.0;
        col+=vec3(0.75,0.9,0.95)*fade*(smoothstep(0.0016,0.0,abs(l-r))*0.65+smoothstep(0.0025,0.0,length(p-c-vec2(-r,r)*0.4))*0.8); } } }
  float sky=smoothstep(0.45,0.85,fbm((p+grad*0.12)*vec2(1.6,2.6)+vec2(t*0.012,0.0)));
  col=mix(col,vec3(0.48,0.66,0.76),sky*0.16);
  col+=vec3(0.65,0.85,0.90)*max(ring,0.0)*0.16+vec3(0.9,0.97,1.0)*pow(max(dot(grad,vec2(-0.6,0.8)),0.0)*1.7,4.0)*0.35;
  vec2 bob=0.0022*vec2(sin(t*0.45+p.y*5.0),cos(t*0.38+p.x*4.0));
  col=over(col,texture2D(uTex2,uv+bob));
  // dragonfly: darts from spot to spot and hovers
  float seg=floor(t/4.0), m=smoothstep(0.0,0.35,fract(t/4.0));
  vec2 a=vec2((hash(seg)-0.5)*1.4,(hash(seg+5.0)-0.5)*0.7), b=vec2((hash(seg+1.0)-0.5)*1.4,(hash(seg+6.0)-0.5)*0.7);
  vec2 pos=mix(a,b,m)+0.004*vec2(sin(t*9.0),cos(t*11.0)), h=normalize(b-a+1e-4);
  for(int k=0;k<2;k++){ vec2 q=p-pos-(k==0?vec2(0.05,-0.08):vec2(0.0)); q=vec2(dot(q,h),dot(q,vec2(-h.y,h.x)))/0.12;
    q.y*=1.0+ (abs(q.x)<0.2?0.0:0.06*sin(t*60.0));
    if(abs(q.x)<0.5&&abs(q.y)<0.5){ vec4 df=texture2D(uTex3,q+0.5); if(k==0) col*=1.0-0.3*df.a; else col=over(col,df); } }
  gl_FragColor=vec4(col,1.0);
}
