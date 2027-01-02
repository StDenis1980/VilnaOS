// SPDX-License-Identifier: GPL-3.0-or-later
// Drawing helpers. Everything here is drawn by code; no bitmaps are imported.
function rng(seed){let s=seed>>>0||1;return()=>{s^=s<<13;s>>>=0;s^=s>>>17;s^=s<<5;s>>>=0;return s/4294967296}}
function canvas(w,h){const c=document.createElement('canvas');c.width=w;c.height=h;return[c,c.getContext('2d')]}
function ell(x,cx,cy,rx,ry,a,fill){x.beginPath();x.ellipse(cx,cy,Math.max(rx,.1),Math.max(ry,.1),a||0,0,7);x.fillStyle=fill;x.fill()}
function poly(x,pts,fill){x.beginPath();x.moveTo(pts[0][0],pts[0][1]);for(let i=1;i<pts.length;i++)x.lineTo(pts[i][0],pts[i][1]);x.closePath();x.fillStyle=fill;x.fill()}
function lin(x,x0,y0,x1,y1,stops){const g=x.createLinearGradient(x0,y0,x1,y1);stops.forEach((c,i)=>g.addColorStop(c[0],c[1]));return g}
function rad(x,cx,cy,r0,r1,stops){const g=x.createRadialGradient(cx,cy,r0,cx,cy,r1);stops.forEach(c=>g.addColorStop(c[0],c[1]));return g}
function curve(x,x0,y0,cx,cy,x1,y1,w,col){x.beginPath();x.moveTo(x0,y0);x.quadraticCurveTo(cx,cy,x1,y1);x.lineWidth=w;x.strokeStyle=col;x.lineCap='round';x.stroke()}
function ridge(x,W,H,base,amp,freq,seed,fill){const R=rng(seed),p=[R()*7,R()*7,R()*7];x.beginPath();x.moveTo(0,H);
 const yAt=u=>base-amp*(Math.sin(u*freq+p[0])*.55+Math.sin(u*freq*2.3+p[1])*.3+Math.sin(u*freq*5.7+p[2])*.15);
 for(let i=0;i<=200;i++){const u=i/200*W/H;x.lineTo(u*H,yAt(u)*H)}x.lineTo(W,H);x.closePath();x.fillStyle=fill;x.fill();return u=>yAt(u)*H}

// ---- cut paper: every shape is a sheet that drops a soft shadow on the one below ----
function sheet(x,S,fill,path,lift){x.save();x.shadowColor='rgba(12,14,40,.34)';x.shadowBlur=S*.016*(lift||1);x.shadowOffsetY=S*.006*(lift||1);x.shadowOffsetX=-S*.003*(lift||1);x.beginPath();path(x);x.fillStyle=fill;x.fill();x.restore()}
const pCircle=(cx,cy,r)=>x=>{x.arc(cx,cy,r,0,7)};
const pPoly=pts=>x=>{x.moveTo(pts[0][0],pts[0][1]);for(let i=1;i<pts.length;i++)x.lineTo(pts[i][0],pts[i][1]);x.closePath()};
const pLeaf=(cx,cy,L,w,a)=>x=>{const c=Math.cos(a),s=Math.sin(a),P=(u,v)=>[cx+u*c-v*s,cy+u*s+v*c];const[a0,a1,a2,b1,b2]=[P(L,0),P(L*.3,-w),P(L*.75,-w*.8),P(L*.75,w*.8),P(L*.3,w)];x.moveTo(cx,cy);x.bezierCurveTo(...a1,...a2,...a0);x.bezierCurveTo(...b1,...b2,cx,cy)};
function grain(x,W,H,k){const R=rng(5);const[g,y]=canvas(256,256);const d=y.createImageData(256,256);for(let i=0;i<d.data.length;i+=4){const v=R()<.5?0:255;d.data[i]=d.data[i+1]=d.data[i+2]=v;d.data[i+3]=R()*k}y.putImageData(d,0,0);
 x.save();x.globalCompositeOperation='source-atop';x.fillStyle=x.createPattern(g,'repeat');x.fillRect(0,0,W,H);x.restore()}
function waveSheet(x,W,H,S,fill,base,amp,freq,ph,lift){const y=u=>(base+amp*Math.sin(u/S*freq+ph)+amp*.45*Math.sin(u/S*freq*2.2+ph*1.7))*S;
 sheet(x,S,fill,c=>{c.moveTo(-40,H+60);for(let u=-40;u<=W+40;u+=S*.01)c.lineTo(u,y(u));c.lineTo(W+40,H+60);c.closePath()},lift);return y}
