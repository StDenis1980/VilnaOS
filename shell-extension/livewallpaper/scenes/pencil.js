// SPDX-License-Identifier: GPL-3.0-or-later
// A landscape in graphite, stroke by stroke: a mountain lake with an old tree, a boat and a chapel.
PAINT.pencil=(W,H)=>{
 const R=rng(77),S=H,A=W/H,HZ=.62*S;
 const paper=(x)=>{x.fillStyle='#ece8de';x.fillRect(0,0,W,H);for(let i=0;i<W*H/55;i++){x.fillStyle=R()<.5?'rgba(255,255,255,.35)':'rgba(120,112,100,.09)';x.fillRect(R()*W,R()*H,1+R(),1+R())}};
 const ink=(x,pts,w,a)=>{x.beginPath();x.moveTo(pts[0][0],pts[0][1]);for(let i=1;i<pts.length;i++)x.lineTo(pts[i][0],pts[i][1]);x.lineWidth=w;x.lineCap='round';x.lineJoin='round';x.strokeStyle=`rgba(40,40,46,${a})`;x.stroke()};
 const line=(x,x0,y0,x1,y1,w,a,j)=>{const n=Math.max(2,Math.hypot(x1-x0,y1-y0)/(S*.012)|0),pts=[];for(let i=0;i<=n;i++){const t=i/n;pts.push([x0+(x1-x0)*t+(R()-.5)*(j||S*.0016),y0+(y1-y0)*t+(R()-.5)*(j||S*.0016)])}ink(x,pts,w,a)};
 // hatching inside a shape
 const hatch=(x,path,box,ang,gap,len,w,a)=>{x.save();x.beginPath();path(x);x.clip();const c=Math.cos(ang),s=Math.sin(ang);
   for(let v=box[1]-len;v<box[3]+len;v+=gap)for(let u=box[0]-len;u<box[2]+len;u+=len*.8){const cx=u+R()*len*.5,cy=v+(R()-.5)*gap,L=len*(.5+R()*.7);line(x,cx,cy,cx+c*L,cy+s*L,w*(.6+R()*.7),a*(.55+R()*.6))}x.restore()};
 const smudge=(x,cx,cy,rx,ry,a)=>{x.save();x.translate(cx,cy);x.scale(1,ry/rx);const g=x.createRadialGradient(0,0,0,0,0,rx);g.addColorStop(0,`rgba(58,58,66,${a})`);g.addColorStop(1,'rgba(58,58,66,0)');x.fillStyle=g;x.fillRect(-rx,-rx,rx*2,rx*2);x.restore()};
 const [bg,b]=canvas(W,H);paper(b);
 // sky: rubbed graphite, darker towards the top, clouds left as clean paper
 const sky=b.createLinearGradient(0,0,0,HZ);sky.addColorStop(0,'rgba(60,60,70,.34)');sky.addColorStop(1,'rgba(60,60,70,.03)');b.fillStyle=sky;b.fillRect(0,0,W,HZ);
 for(let i=0;i<900;i++){const x=R()*W,y=R()*R()*HZ*.7;line(b,x,y,x+S*(.03+R()*.07),y-S*(.012+R()*.02),S*.0009,.05+R()*.09)}
 for(const[cx0,cy0,r]of[[.34,.17,.10],[.62,.12,.13],[.88,.24,.09],[.12,.09,.07]])for(let i=0;i<14;i++){const x=W*cx0+(R()-.5)*S*r*2.6,y=S*cy0+(R()-.5)*S*r*.5,q=S*r*(.25+R()*.35);const g=b.createRadialGradient(x,y,0,x,y,q);g.addColorStop(0,'rgba(240,237,229,.85)');g.addColorStop(1,'rgba(240,237,229,0)');b.fillStyle=g;b.fillRect(x-q,y-q,q*2,q*2);if(i%3==0)smudge(b,x,y+q*.55,q*1.1,q*.22,.13)}
 // mountains, far to near: contour, shading on the side away from the light
 const range=(base,amp,seed,tone,step)=>{const r=rng(seed),P=[[-20,base]];let u=-20,up=true;while(u<W+20){u+=S*(step*.5+r()*step);P.push([u,base-(up?amp*(.5+r()*.5):amp*r()*.25)]);up=!up}
   const full=[];for(let i=0;i<P.length-1;i++)for(let k=0;k<8;k++){const t=k/8;full.push([P[i][0]+(P[i+1][0]-P[i][0])*t+(R()-.5)*S*.008,P[i][1]+(P[i+1][1]-P[i][1])*t+(R()-.5)*S*.008])}
   const path=c=>{c.moveTo(-20,HZ);full.forEach(p=>c.lineTo(p[0],p[1]));c.lineTo(W+20,HZ);c.closePath()};
   b.beginPath();path(b);b.fillStyle='rgba(232,228,219,.97)';b.fill();const g=b.createLinearGradient(0,base-amp,0,HZ);g.addColorStop(0,`rgba(62,62,72,${tone*.75})`);g.addColorStop(1,'rgba(62,62,72,0)');b.fillStyle=g;b.fill();hatch(b,path,[0,base-amp,W,HZ],1.22,S*.009,S*.035,S*.0009,tone*.45);
   for(let i=1;i<P.length-1;i++){const[a,m,d]=[P[i-1],P[i],P[i+1]];if(m[1]<a[1]&&m[1]<d[1]){const sh=c=>{c.moveTo(m[0],m[1]);c.lineTo(d[0],d[1]);c.lineTo((m[0]+d[0])/2,HZ);c.lineTo(m[0]+S*.02,base-amp*.1);c.closePath()};b.save();b.beginPath();sh(b);b.clip();const gs=b.createLinearGradient(0,m[1],0,HZ);gs.addColorStop(0,`rgba(48,48,58,${tone*1.25})`);gs.addColorStop(1,'rgba(48,48,58,0)');b.fillStyle=gs;b.fillRect(0,0,W,HZ);b.restore();hatch(b,sh,[m[0]-S*.05,m[1],d[0]+S*.05,HZ],2.05,S*.0045,S*.03,S*.0011,tone*1.15);
       let px=m[0],py=m[1];for(let k=0;k<6;k++){const nx=px+(R()-.35)*S*.03,ny=py+S*.018+R()*S*.012;line(b,px,py,nx,ny,S*.0013,tone);px=nx;py=ny}}}
   ink(b,full,S*.0017,tone+.18)};
 range(HZ-S*.06,S*.27,4,.26,.17);range(HZ-S*.015,S*.17,9,.40,.12);
 const hz=b.createLinearGradient(0,HZ-S*.09,0,HZ);hz.addColorStop(0,'rgba(236,233,224,0)');hz.addColorStop(1,'rgba(236,233,224,.8)');b.fillStyle=hz;b.fillRect(0,HZ-S*.09,W,S*.09);
 // forest line on the far shore
 for(let i=0;i<90;i++)smudge(b,R()*W,HZ-S*.008,S*(.02+R()*.05),S*.016,.28);
 const fir=(x,cx,base,h,a)=>{line(x,cx,base,cx,base-h,S*.0011,a);for(let k=0;k<h/(S*.0045);k++){const t=k*S*.0045/h,y=base-h+t*h*.95,w=h*.26*t+S*.001;for(const q of[-1,1])line(x,cx,y-h*.03,cx+q*w*(.7+R()*.5),y+h*.06*R(),S*(.0008+R()*.0009),a*(.6+R()*.5))}};
 for(let i=0;i<420*A;i++){const u=R()*W,h=S*(.016+R()*R()*.050)*(0.5+0.5*Math.abs(Math.sin(u/S*3)));fir(b,u,HZ+S*.004+R()*S*.006,h,.55)}
 line(b,0,HZ+S*.006,W,HZ+S*.006,S*.0018,.6);
 const wg=b.createLinearGradient(0,HZ,0,H);wg.addColorStop(0,'rgba(60,60,72,.30)');wg.addColorStop(.25,'rgba(60,60,72,.08)');wg.addColorStop(1,'rgba(60,60,72,.30)');b.fillStyle=wg;b.fillRect(0,HZ+S*.006,W,H-HZ);
 // water: horizontal strokes, darker under the shore and under the mountains
 for(let i=0;i<2600;i++){const v=R(),y=HZ+S*.012+v*v*(H-HZ),x0=R()*W,L=S*(.012+v*.07);line(b,x0,y,x0+L,y+(R()-.5)*S*.002,S*(.0006+v*.0012),.10+(1-v)*.22*R(),S*.001)}
 b.save();b.globalAlpha=.42;b.translate(0,HZ*2+S*.012);b.scale(1,-1);b.drawImage(bg,0,HZ*.55,W,HZ*.45,0,HZ*.55,W,HZ*.45);b.restore();
 // the near bank, the old tree and reeds
 const [fg,f]=canvas(W,H);
 const bank=c=>{c.moveTo(0,S*.80);c.bezierCurveTo(W*.10,S*.80,W*.17,S*.90,W*.30,S*.93);c.bezierCurveTo(W*.36,S*.95,W*.40,S,W*.44,S*1.02);c.lineTo(0,S*1.02);c.closePath()};
 f.beginPath();bank(f);f.fillStyle='#e6e2d8';f.fill();const bg2=f.createLinearGradient(0,S*.8,0,S);bg2.addColorStop(0,'rgba(55,55,64,.12)');bg2.addColorStop(1,'rgba(55,55,64,.55)');f.fillStyle=bg2;f.fill();hatch(f,bank,[0,S*.78,W*.45,S],-.35,S*.010,S*.03,S*.0012,.5);hatch(f,bank,[0,S*.88,W*.4,S],.6,S*.008,S*.025,S*.0012,.4);
 for(let i=0;i<700;i++){const px=R()*W*.40,base=S*(.81+.18*(px/(W*.40)))+R()*S*.05;line(f,px,base,px+(R()-.5)*S*.018,base-S*(.008+R()*.03),S*.0011,.65)}
 const branch=(px,py,a,len,w,d)=>{const bend=(R()-.5)*len*.34,nx=Math.cos(a),ny=Math.sin(a),ex=px+Math.sin(a)*len,ey=py-Math.cos(a)*len,mx=(px+ex)/2+nx*bend,my=(py+ey)/2+ny*bend,w1=w*(d?.62:.15);
   const at=(t,o)=>{const ww=(w+(w1-w)*t)*o,u=1-t;return[u*u*px+2*u*t*mx+t*t*ex+nx*ww,u*u*py+2*u*t*my+t*t*ey+ny*ww]};
   const side=o=>{const P=[];for(let i=0;i<=10;i++){const q=at(i/10,o);P.push([q[0]+(R()-.5)*w*.07,q[1]+(R()-.5)*w*.07])}return P};
   const l=side(-.5),r=side(.5);f.beginPath();l.forEach((q,i)=>i?f.lineTo(q[0],q[1]):f.moveTo(q[0],q[1]));for(let i=r.length-1;i>=0;i--)f.lineTo(r[i][0],r[i][1]);f.closePath();f.fillStyle='#cfcbc2';f.fill();
   for(let i=0;i<w/(S*.0012)+2;i++){const o=R()-.5,t0=R()*.7,t1=Math.min(1,t0+.15+R()*.4),P=[];for(let k=0;k<=5;k++){const q=at(t0+(t1-t0)*k/5,o*.92);P.push([q[0]+(R()-.5)*S*.002,q[1]+(R()-.5)*S*.002])}ink(f,P,S*(.0008+R()*.001),.2+(o+.5)*.65)}
   ink(f,l,S*.0015,.6);ink(f,r,S*.0022,.85);
   if(d>0){const n=d>2?2:3;for(let i=0;i<n;i++){const q=at(i==n-1&&d<4?.68:.96,0);branch(q[0],q[1],a+(i-(n-1)/2)*(.62+R()*.3)+(R()-.5)*.35,len*(.66+R()*.18),w1*(n==2?1:.86),d-1)}}};
 branch(W*.085,S*.875,.05,S*.23,S*.060,5);
 const [crown,k]=canvas(W,H);
 const leaf=(px,py,r,a)=>{smudge(k,px,py+r*.15,r*1.05,r*.78,a*.34);smudge(k,px+r*.25,py+r*.35,r*.7,r*.45,a*.28);for(let i=0;i<r/(S*.00042);i++){const q=R()*6.28,d=Math.sqrt(R())*r,lx=px+Math.cos(q)*d,ly=py+Math.sin(q)*d*.8,L=S*(.006+R()*.007),t=R()*6.28;
     k.beginPath();k.moveTo(lx,ly);k.quadraticCurveTo(lx+Math.cos(t-.8)*L*.7,ly+Math.sin(t-.8)*L*.7,lx+Math.cos(t)*L,ly+Math.sin(t)*L);k.quadraticCurveTo(lx+Math.cos(t+.8)*L*.7,ly+Math.sin(t+.8)*L*.7,lx,ly);k.lineWidth=S*.001;k.strokeStyle=`rgba(40,40,46,${a*(.5+R()*.6)})`;k.stroke()}};
 const tx=W*.09,ty=S*.44;for(const[dx,dy,r,a]of[[-.13,.04,.085,.75],[-.05,-.07,.10,.55],[.07,-.06,.095,.5],[.15,.02,.08,.45],[0,.02,.09,.65],[-.09,-.02,.08,.6],[.09,.05,.07,.6],[.02,-.12,.065,.45]])leaf(tx+dx*S*1.15,ty+dy*S*1.15,r*S,a);
 // reeds: their own sheet, they sway
 const [reeds,d]=canvas(W,H);
 const reed=(px,base,h)=>{const l=(R()-.5)*h*.35;d.beginPath();d.moveTo(px,base);d.quadraticCurveTo(px+l*.2,base-h*.6,px+l,base-h);d.lineWidth=S*.0018;d.strokeStyle='rgba(40,40,46,.75)';d.stroke();
   if(R()<.35){d.save();d.translate(px+l*.86,base-h*.9);d.rotate(Math.atan2(l,h));for(let i=0;i<14;i++){const u=(R()-.5)*S*.008;line(d,u,-S*.018+R()*S*.004,u*.9,S*.016,S*.0011,.3+(u/(S*.008)+.5)*.5)}d.restore()}
   else for(const q of[-1,1])if(R()<.6){d.beginPath();d.moveTo(px+l*.2,base-h*.4);d.quadraticCurveTo(px+q*h*.22,base-h*.7,px+q*h*.34,base-h*.55);d.lineWidth=S*.0012;d.stroke()}};
 for(const[c0,n,hh]of[[.235,34,.13],[.33,26,.10],[.395,14,.07],[.93,22,.08]])for(let i=0;i<n;i++)reed(W*c0+(R()-.5)*S*.11,S*(c0>.9?.99:.915+c0*.17)+R()*S*.02,S*(hh*.5+R()*hh));
 // boat
 const [boat,o]=canvas(512,512);const L=(a0,b0,a1,b1,w,a)=>line(o,a0,b0,a1,b1,w,a,2);
 const hull=c=>{c.moveTo(96,330);c.quadraticCurveTo(250,392,420,326);c.quadraticCurveTo(260,348,96,330)};o.beginPath();hull(o);o.fillStyle='#dedad0';o.fill();hatch(o,hull,[96,320,420,390],.25,7,30,2,.75);L(96,330,250,340,3,.85);L(250,340,420,326,3,.85);L(96,330,170,366,3,.8);L(170,366,300,374,3,.8);L(300,374,420,326,3,.8);
 const sail=c=>{c.moveTo(262,92);c.quadraticCurveTo(356,200,392,306);c.lineTo(262,312);c.closePath()};o.beginPath();sail(o);o.fillStyle='#eeebe2';o.fill();hatch(o,sail,[262,90,395,315],1.15,11,34,1.6,.35);
 L(258,60,258,338,4,.9);L(262,92,330,180,2.4,.8);L(330,180,392,306,2.4,.8);L(262,312,392,306,2.4,.8);const jib=c=>{c.moveTo(250,110);c.quadraticCurveTo(190,220,132,308);c.lineTo(250,310);c.closePath()};o.beginPath();jib(o);o.fillStyle='#eeebe2';o.fill();hatch(o,jib,[130,110,252,312],2.0,13,30,1.4,.3);L(250,110,132,308,2.4,.8);L(132,308,250,310,2.4,.8);L(258,60,300,70,2,.8);L(300,70,258,80,2,.8);
 return {tex:[bg,fg,crown,reeds,boat]};
};
