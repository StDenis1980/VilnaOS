// SPDX-License-Identifier: GPL-3.0-or-later
uniform sampler2D uTex0, uTex1, uTex2, uTex3, uTex4, uTex5, uTex6, uTex7;
// wind: slow gusts travelling from left to right
float gust(float x){ return 0.65+0.35*sin(uTime*0.55-x*2.1)+0.25*sin(uTime*0.23-x*0.9+1.7); }
// one plant sheet: it bends more the higher above the ground, neighbours a little out of step
vec4 plants(sampler2D tex,vec2 uv,float asp,float height,float amp,float speed,float wave){
  float x=uv.x*asp, h=clamp(uv.y/height,0.0,1.0);
  float s=(sin(uTime*speed-x*wave)+0.35*sin(uTime*speed*2.3-x*wave*1.7+2.0)+0.45)*gust(x);
  return texture2D(tex,vec2(uv.x-s*amp*h*h/asp,uv.y));
}
void main(){
  vec2 uv=gl_FragCoord.xy/uRes; float asp=uRes.x/uRes.y, t=uTime, aa=1.5/uRes.y;
  vec2 p=vec2(uv.x*asp,uv.y);
  vec3 col=texture2D(uTex0,uv).rgb;
  col=over(col,texture2D(uTex1,vec2(fract(uv.x-t*0.0022),uv.y)));
  for(int i=0;i<7;i++){                                   // folded paper birds
    float f=float(i), s=0.015+0.004*hash(f+2.0);
    vec2 c=vec2(mod(0.25+t*0.016+0.06*f,asp+0.3)-0.15, 0.775+0.030*abs(f-3.0)*-1.0+0.012*hash(f)+0.004*sin(t*0.7+f));
    for(int k=1;k>=0;k--){
      vec2 q=(p-c-(k==1?vec2(-0.004,-0.007):vec2(0.0)))/s; float ax=abs(q.x);
      if(ax<1.4){ float y=sin(t*3.2+f*1.7)*0.35*ax+0.12*ax;
        float m=smoothstep(aa,-aa,(abs(q.y-y)-0.30*(1.0-ax/1.4))*s)*step(ax,1.4);
        col= k==1 ? col*(1.0-0.22*m) : mix(col, q.x>0.0?vec3(0.98,0.96,0.90):vec3(0.86,0.88,0.92), m); }
    }
  }
  col=over(col,texture2D(uTex2,uv));
  vec2 hub=vec2(asp*0.57,1.0-0.672+0.092);                 // windmill sails
  vec2 q=rot(t*0.35)*(p-hub)/0.13;
  if(abs(q.x)<0.5&&abs(q.y)<0.5) col=over(col,texture2D(uTex7,q+0.5));
  // trees: the crown leans with the wind and the leaves rustle
  float th=clamp((uv.y-0.24)/0.28,0.0,1.0), crown=smoothstep(0.30,0.38,uv.y);
  float lean=(sin(t*1.15-p.x*2.6)+0.4*sin(t*2.1-p.x*6.0)+0.3)*gust(p.x)*0.0058*th*th;
  vec2 leaf=vec2(noise(p*38.0+vec2(t*1.6,0.0))-0.5, noise(p*38.0+vec2(7.0,t*1.4))-0.5)*0.0042*crown*gust(p.x);
  col=over(col,texture2D(uTex3,uv+vec2((leaf.x-lean)/asp,leaf.y)));
  col=over(col,plants(uTex4,uv,asp,0.24,0.0100,1.55,7.0));   // wheat
  col=over(col,plants(uTex5,uv,asp,0.24,0.0078,1.30,9.0));   // cornflowers
  col=over(col,plants(uTex6,uv,asp,0.14,0.0068,1.90,16.0));  // grass and daisies
  gl_FragColor=vec4(col,1.0);
}
