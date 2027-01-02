// SPDX-License-Identifier: GPL-3.0-or-later
// One koi seen from above, head to the right, 2048 x 700. Everything is drawn scale by scale.
const KOI_W=[[440,34],[560,46],[720,80],[900,126],[1100,166],[1300,184],[1480,176],[1640,154],[1780,124],[1880,92],[1950,58],[1985,22]];
function koiHalf(x){if(x<=KOI_W[0][0])return KOI_W[0][1];for(let i=1;i<KOI_W.length;i++){if(x<=KOI_W[i][0]){const[a,p]=KOI_W[i-1],[b,q]=KOI_W[i],t=(x-a)/(b-a);return p+(q-p)*t}}return 10}
function koiBody(x){x.beginPath();x.moveTo(440,350-koiHalf(440));for(let u=450;u<=1985;u+=10)x.lineTo(u,350-koiHalf(u));x.quadraticCurveTo(2016,350,1985,372);for(let u=1985;u>=440;u-=10)x.lineTo(u,350+koiHalf(u));x.closePath()}
function finFan(x,R,ox,oy,a0,a1,len,n,tip){   // membrane, branching rays, ragged clear edge
 const P=(a,d)=>[ox+Math.cos(a)*d,oy+Math.sin(a)*d],L=a=>len(( a-a0)/(a1-a0));
 x.beginPath();x.moveTo(ox,oy);for(let i=0;i<=80;i++){const a=a0+(a1-a0)*i/80;x.lineTo(...P(a,L(a)*(1+.022*Math.sin(i*2.3)+.012*Math.sin(i*5.1))))}x.closePath();
 x.fillStyle=rad(x,ox,oy,10,len(.5)*1.05,[[0,'rgba(255,214,170,.88)'],[.45,'rgba(255,240,225,.55)'],[1,tip]]);x.globalAlpha=.82;x.fill();x.globalAlpha=1;
 for(let i=0;i<=n;i++){const a=a0+(a1-a0)*(i+.15)/(n+.3),l=L(a),bend=(i/n-.5)*.10,m=P(a+bend,l*.5);
  curve(x,ox,oy,m[0],m[1],...P(a,l*.72),3,'rgba(255,250,240,.46)');
  for(const s of[-1,1]){curve(x,...P(a,l*.70),...P(a+s*.010,l*.84),...P(a+s*.026,l*.985),1.6,'rgba(255,250,240,.55)')}
  curve(x,ox,oy,m[0]+3,m[1]+4,...P(a+.012,l*.9),1.2,'rgba(150,80,50,.22)')}
}
function paintKoi(x,R){
 // tail
 finFan(x,R,500,350,2.38,3.90,k=>430+90*Math.pow(Math.abs(k-.5)*2,1.4),34,'rgba(225,240,245,.20)');
 for(const s of[-1,1])finFan(x,R,880,350+s*110,s>0?1.75:-2.85,s>0?2.85:-1.75,k=>180-60*Math.abs(k-.4),11,'rgba(225,240,245,.18)');
 koiBody(x);x.fillStyle='#f4efe3';x.fill();x.save();koiBody(x);x.clip();
 // colour plates with broken, scale-like borders
 const plate=(cx,cy,rx,ry,col,edge)=>{const n=26,pts=[];for(let i=0;i<n;i++){const a=i/n*6.283,q=.72+R()*.5;pts.push([cx+Math.cos(a)*rx*q,cy+Math.sin(a)*ry*q])}
   x.beginPath();x.moveTo(...pts[0]);for(let i=1;i<=n;i++){const p=pts[i%n],o=pts[i-1];x.quadraticCurveTo((p[0]+o[0])/2+(R()-.5)*34,(p[1]+o[1])/2+(R()-.5)*34,p[0],p[1])}x.fillStyle=col;x.fill();
   for(let i=0;i<n*5;i++){const p=pts[i%n],o=pts[(i+1)%n],k=R();ell(x,p[0]+(o[0]-p[0])*k+(R()-.5)*22,p[1]+(o[1]-p[1])*k+(R()-.5)*22,4+R()*11,3+R()*9,R(),edge)}};
 plate(1815,335,135,118,'#d53a17','rgba(213,58,23,.75)');plate(1390,290,190,150,'#da3f18','rgba(218,63,24,.7)');plate(1270,400,110,80,'#c92f12','rgba(201,47,18,.7)');
 plate(950,380,150,120,'#d9481c','rgba(217,72,28,.7)');plate(610,330,90,70,'#d53a17','rgba(213,58,23,.6)');
 for(const[cx,cy,rx,ry]of[[1150,270,52,40],[1085,300,30,24],[1530,450,42,28],[760,300,40,32],[1205,235,18,14]])plate(cx,cy,rx,ry,'#17151a','rgba(20,18,24,.65)');
 // orange glow inside the red
 x.globalCompositeOperation='source-atop';for(let i=0;i<60;i++){const u=600+R()*1300,v=200+R()*300;x.fillStyle=rad(x,u,v,0,30+R()*60,[[0,'rgba(255,150,40,.20)'],[1,'rgba(255,150,40,0)']]);x.fillRect(u-100,v-100,200,200)}x.globalCompositeOperation='source-over';
 // scales, in rows that follow the shape of the body
 for(let u=1625;u>470;){const w=koiHalf(u),r=Math.max(9,Math.min(30,w*.165)),rows=Math.ceil(w*1.5/r);const odd=Math.round(u/7)%2;
  for(let k=-rows;k<=rows;k++){const v=(k+(odd?.5:0))/rows;if(Math.abs(v)>.99)continue;const y=350+Math.sin(v*1.5708)*w,sq=Math.max(.28,Math.cos(v*1.5708)),ry=r*sq*1.12;
   x.save();x.translate(u,y);x.beginPath();x.ellipse(0,0,r,ry,0,1.45,4.83);x.closePath();
   x.fillStyle=lin(x,-r,0,r*.2,0,[[0,'rgba(90,40,20,.20)'],[.5,'rgba(255,255,255,.02)'],[1,'rgba(255,255,255,'+(.10+R()*.22)+')']]);x.fill();
   x.beginPath();x.ellipse(0,0,r,ry,0,1.55,4.73);x.lineWidth=2;x.strokeStyle='rgba(70,32,14,.40)';x.stroke();
   x.beginPath();x.ellipse(3,0,r*.86,ry*.86,0,1.8,4.5);x.lineWidth=1.4;x.strokeStyle='rgba(255,255,255,'+(.22+R()*.35)+')';x.stroke();
   for(let n=-1;n<=1;n++)curve(x,-r*.75,n*ry*.35,-r*.5,n*ry*.4,-r*.2,n*ry*.3,.8,'rgba(255,255,255,.25)');x.restore()}
  u-=r*.92}
 // roundness: dark flanks, lit back
 for(let u=430;u<2020;u+=4){const w=koiHalf(Math.min(u,1985))+2;x.fillStyle=lin(x,0,350-w,0,350+w,[[0,'rgba(0,14,22,.72)'],[.18,'rgba(0,10,16,.22)'],[.40,'rgba(255,250,235,.22)'],[.50,'rgba(255,255,255,.07)'],[.72,'rgba(0,0,0,.08)'],[1,'rgba(0,14,22,.72)']]);x.fillRect(u,350-w,4,w*2)}
 // head: smooth skin, gill covers
 x.fillStyle=rad(x,1800,320,10,190,[[0,'rgba(255,250,240,.22)'],[1,'rgba(255,250,240,0)']]);x.fillRect(1610,170,400,360);
 for(const s of[-1,1]){const Y=v=>350+s*v;curve(x,1660,Y(150),1555,Y(96),1628,Y(20),5,'rgba(60,20,8,.45)');curve(x,1668,Y(148),1566,Y(94),1638,Y(20),2.5,'rgba(255,240,220,.6)');curve(x,1712,Y(128),1640,Y(80),1678,Y(30),2,'rgba(60,20,8,.25)');
  for(let i=0;i<9;i++)curve(x,1622+i*3,Y(40+i*11),1650+i*3,Y(46+i*11),1672+i*4,Y(48+i*12),1.3,'rgba(255,235,210,.28)')}
 for(let i=0;i<900;i++){const u=1640+R()*345,v=350+(R()-.5)*2*koiHalf(u);ell(x,u,v,1+R()*1.8,1+R()*1.5,0,R()<.6?'rgba(110,50,20,.22)':'rgba(255,250,240,.35)')}
 curve(x,1660,350,1800,346,1935,350,3,'rgba(255,245,230,.30)');
 x.restore();
 // dorsal fin along the back
 x.beginPath();x.moveTo(1420,346);x.bezierCurveTo(1270,300,1050,316,800,352);x.bezierCurveTo(1060,370,1280,368,1420,354);x.fillStyle='rgba(255,226,200,.50)';x.fill();
 for(let i=0;i<30;i++){const u=1410-i*19;curve(x,u,350,u-34,340-14*Math.sin(i/29*3),u-78,342-18*Math.sin(i/29*3)+(R()-.5)*6,2,'rgba(255,248,236,.70)')}
 curve(x,1420,350,1100,346,640,352,5,'rgba(110,40,20,.35)');curve(x,1420,345,1100,341,640,347,2,'rgba(255,255,255,.45)');
 // wet gloss
 x.save();koiBody(x);x.clip();x.filter='blur(9px)';ell(x,1500,282,190,17,.03,'rgba(255,255,255,.34)');ell(x,1050,292,200,12,-.08,'rgba(255,255,255,.26)');ell(x,1815,300,70,16,.18,'rgba(255,255,255,.42)');x.filter='none';x.restore();
 // eyes, nostrils, mouth, barbels
 for(const s of[-1,1]){const ey=350+s*92;ell(x,1862,ey,36,31,0,'rgba(50,20,10,.45)');ell(x,1864,ey+s*3,29,26,0,rad(x,1858,ey-6,3,30,[[0,'#fff3c4'],[.55,'#d9a93c'],[1,'#7a4a14']]));ell(x,1869,ey+s*4,17,16,0,'#07060a');ell(x,1876,ey+s*4-7,5.5,4.5,0,'#fff');ell(x,1864,ey+s*4+6,2.6,2.2,0,'rgba(255,255,255,.7)');
  ell(x,1948,350+s*30,8,6,s*.5,'rgba(45,18,8,.75)');curve(x,1940,350+s*30,1948,350+s*22,1958,350+s*28,2,'rgba(255,240,220,.7)');
  curve(x,1972,350+s*46,2030,350+s*70,2012,350+s*132,6,'#e7b98c');curve(x,2012,350+s*132,2006,350+s*158,1990,350+s*170,3,'#e7b98c');
  curve(x,1946,350+s*64,1985,350+s*90,1962,350+s*122,3.4,'#dcae84')}
 curve(x,1978,322,2006,350,1978,378,5,'rgba(110,40,20,.55)');curve(x,1970,326,1995,350,1970,374,2,'rgba(255,230,210,.6)');
}
function paintPectoral(x,R){finFan(x,R,470,90,1.62,3.02,k=>400-110*Math.pow(Math.abs(k-.62)*1.7,2),19,'rgba(228,242,248,.16)');
 curve(x,470,90,300,96,86,140,9,'rgba(255,236,214,.8)')}
