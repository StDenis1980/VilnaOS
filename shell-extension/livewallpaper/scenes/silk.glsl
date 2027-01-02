// SPDX-License-Identifier: GPL-3.0-or-later
uniform vec3 uTint, uTint2;
float flow(float t){ return t*0.20+0.11*sin(t*0.61)+0.06*sin(t*1.37+1.3); }   // wind that surges and dies down
// one sheet of silk filling the screen: held at the upper left, the wind runs through it
float height(vec2 p){
  float t=uTime, F=flow(t);
  vec2 a=p-vec2(-1.25,0.75);
  float reach=smoothstep(0.15,2.0,length(a));                       // calm where it is held, free further out
  float gust=0.65+0.55*smoothstep(0.35,0.80,noise(vec2(p.x*0.8-t*0.55,t*0.10)));
  vec2 q=rot(0.38)*p;                                               // q.x runs downwind
  q.y+=0.22*(fbm(q*1.1-vec2(F*1.3,0.0))-0.5);
  float h = 0.150*sin(q.x*3.0-F*9.0+1.6*sin(q.y*2.2+F*1.1));        // the big billow
  h+=0.062*sin(q.x*5.2+q.y*4.3-F*13.0+2.0*noise(q*1.4-F));
  h*=(0.35+0.85*reach)*gust;
  float fan=atan(a.y,a.x);
  h+=0.045*sin(fan*17.0+2.5*noise(vec2(fan*3.0,F))+length(a)*1.5-F*4.0)*(1.0-0.65*reach);   // folds gathered at the hold
  float c1=sin(q.y*7.5+2.6*sin(q.x*1.7-F*4.0)+2.0*noise(q*1.2-vec2(F,0.0)));
  h+=0.085*(1.0-sqrt(c1*c1+0.03))*(0.4+0.6*reach)*(0.6+0.4*gust);          // long deep folds running downwind
  float c2=sin(q.x*8.5+q.y*5.0-F*16.0+3.0*noise(q*1.8));
  h+=0.030*(1.0-sqrt(c2*c2+0.05))*reach*gust;                               // creases chasing across them
  h+=0.017*(gust-0.65)*sin(q.x*19.0-t*6.0+q.y*6.0)*reach;           // flutter in a gust
  return h;
}
void main(){
  vec2 p=(gl_FragCoord.xy-0.5*uRes)/uRes.y; p+=uPointer*0.012;
  float e=0.004, h=height(p), hx=height(p+vec2(e,0.0)), hy=height(p+vec2(0.0,e));
  vec3 n=normalize(vec3(-(hx-h)/e*1.15,-(hy-h)/e*1.15,1.0));
  float mixc=smoothstep(-0.75,0.75,p.x*0.70-p.y*0.65+h*0.9);
  vec3 base=mix(uTint,uTint2,mixc);
  vec3 L1=normalize(vec3(-0.55,0.62,0.55)), L2=normalize(vec3(0.80,0.10,0.45)), V=vec3(0.0,0.0,1.0);
  float d1=clamp(dot(n,L1)*0.65+0.35,0.0,1.0), d2=clamp(dot(n,L2)*0.65+0.35,0.0,1.0);
  float n1=max(dot(n,normalize(L1+V)),0.0), n2=max(dot(n,normalize(L2+V)),0.0);
  vec3 col=base*(0.10+1.22*d1*d1*d1+0.30*d2*d2);
  col*=0.82+0.36*smoothstep(-0.16,0.22,h);                                   // shade in the troughs
  col+=mix(base*2.4,vec3(1.0,0.93,0.82),0.45)*(0.42*pow(n1,14.0)+0.16*pow(n1,60.0));   // satin sheen
  col+=vec3(0.35,0.55,1.0)*0.26*pow(n2,18.0)+vec3(1.0,0.38,0.66)*0.16*pow(1.0-n.z,1.5)*step(n.y,0.0);
  col*=1.0+0.035*(noise(rot(0.38)*gl_FragCoord.xy*vec2(0.10,0.85))-0.5);
  col=col/(1.0+max(col-0.70,0.0)*0.9);
  col*=1.0-0.20*dot(p*0.7,p*0.7);
  gl_FragColor=vec4(col+(hash2(gl_FragCoord.xy)-0.5)/160.0,1.0);
}
