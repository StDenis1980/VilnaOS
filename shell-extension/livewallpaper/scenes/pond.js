// SPDX-License-Identifier: GPL-3.0-or-later
function pad(x,R,cx,cy,r,rotA){
 x.save();x.translate(cx,cy);x.rotate(rotA);
 const shape=k=>{x.beginPath();x.moveTo(0,0);for(let i=0;i<=72;i++){const a=.17+i/72*(6.283-.34),q=r*k*(1+.018*Math.sin(a*13)+.012*Math.sin(a*29));x.lineTo(Math.cos(a)*q,Math.sin(a)*q)}x.closePath()};
 shape(1);x.fillStyle=rad(x,-r*.25,-r*.3,r*.1,r*1.35,[[0,'#6aa23e'],[.55,'#3c7a2c'],[1,'#1d4a20']]);x.fill();
 x.lineWidth=r*.025;x.strokeStyle='#8fb452';x.stroke();x.save();shape(1);x.clip();
 for(let i=0;i<70;i++){const a=R()*6.28,d=Math.sqrt(R())*r;ell(x,Math.cos(a)*d,Math.sin(a)*d,r*(.02+R()*.07),r*(.02+R()*.05),R()*3,['rgba(150,120,30,.22)','rgba(20,60,20,.22)','rgba(170,200,90,.16)'][i%3])}
 for(let i=0;i<19;i++){const a=.35+i/19*5.6;curve(x,0,0,Math.cos(a+.12)*r*.5,Math.sin(a+.12)*r*.5,Math.cos(a)*r*.93,Math.sin(a)*r*.93,r*.018,'rgba(190,215,120,.55)');
  for(const s of[-1,1])curve(x,Math.cos(a)*r*.55,Math.sin(a)*r*.55,Math.cos(a+s*.06)*r*.7,Math.sin(a+s*.06)*r*.7,Math.cos(a+s*.14)*r*.85,Math.sin(a+s*.14)*r*.85,r*.007,'rgba(190,215,120,.4)')}
 x.restore();
 for(let i=0;i<7;i++){const a=R()*6.28,d=R()*r*.75,s=r*(.012+R()*.026),px=Math.cos(a)*d,py=Math.sin(a)*d;ell(x,px+s*.5,py+s*.6,s,s,0,'rgba(0,20,0,.35)');ell(x,px,py,s,s,0,'rgba(190,230,210,.65)');ell(x,px-s*.35,py-s*.35,s*.28,s*.28,0,'#fff')}
 x.restore();
}
function lotus(x,cx,cy,r){
 ell(x,cx+r*.16,cy+r*.2,r*.9,r*.8,0,'rgba(0,20,10,.35)');
 const rings=[[12,1,'#d9588a','#ffd3e0'],[10,.76,'#e4709c','#ffe2ea'],[8,.53,'#ee8cb0','#fff0f4'],[6,.33,'#f7b7cc','#fffafa']];
 rings.forEach(([n,k,a0,a1],j)=>{for(let i=0;i<n;i++){x.save();x.translate(cx,cy);x.rotate(i/n*6.283+j*.35);const L=r*k,w=L*.24;
  x.beginPath();x.moveTo(0,0);x.bezierCurveTo(L*.35,-w*1.5,L*.75,-w,L,0);x.bezierCurveTo(L*.75,w,L*.35,w*1.5,0,0);x.fillStyle=lin(x,0,0,L,0,[[0,a1],[.55,a1],[1,a0]]);x.fill();x.lineWidth=r*.008;x.strokeStyle='rgba(150,40,90,.35)';x.stroke();
  curve(x,L*.1,0,L*.5,0,L*.85,0,r*.006,'rgba(190,70,120,.35)');x.restore()}});
 ell(x,cx,cy,r*.14,r*.14,0,'#e9b21a');for(let i=0;i<34;i++){const a=i*2.4,d=r*(.09+.1*(i%5)/5);curve(x,cx,cy,cx+Math.cos(a)*d*.6,cy+Math.sin(a)*d*.6,cx+Math.cos(a)*d,cy+Math.sin(a)*d,r*.012,'#f6c935');ell(x,cx+Math.cos(a)*d,cy+Math.sin(a)*d,r*.016,r*.016,0,'#ffe680')}
}
PAINT.pond=(W,H)=>{
 const R=rng(23),S=H,A=W/H;
 const [bed,x]=canvas(W,H);x.fillStyle='#2c3a30';x.fillRect(0,0,W,H);
 const stone=(cx,cy,rx,ry,a,hue)=>{ell(x,cx+rx*.22,cy+ry*.3,rx*1.02,ry*1.02,a,'rgba(0,0,0,.38)');x.save();x.translate(cx,cy);x.rotate(a);
  ell(x,0,0,rx,ry,0,rad(x,-rx*.35,-ry*.4,rx*.05,rx*1.25,[[0,`hsl(${hue},18%,62%)`],[.6,`hsl(${hue},16%,40%)`],[1,`hsl(${hue},20%,20%)`]]));
  for(let i=0;i<rx*.35;i++){const u=R()*6.28,d=Math.sqrt(R())*.85;ell(x,Math.cos(u)*d*rx,Math.sin(u)*d*ry,1+R()*rx*.04,1+R()*ry*.04,0,R()<.5?'rgba(0,0,0,.2)':'rgba(255,255,240,.18)')}x.restore()};
 x.fillStyle=lin(x,0,0,W,H,[[0,'#a89a6c'],[.5,'#8d835c'],[1,'#5f6248']]);x.fillRect(0,0,W,H);
 for(let i=0;i<22000;i++){ell(x,R()*W,R()*H,.6+R()*1.8,.6+R()*1.4,R()*3,['rgba(60,48,26,.35)','rgba(225,210,160,.35)','rgba(110,90,55,.3)'][i%3])}
 for(let j=0;j<46;j++){const y0=j/44*H+R()*S*.012;for(let k=0;k<7;k++){const u=R()*W,L=S*(.08+R()*.22),d=(R()-.5)*S*.04;curve(x,u,y0+5,u+L/2,y0+d+5,u+L,y0+5,S*.007,'rgba(55,44,22,.20)');curve(x,u,y0,u+L/2,y0+d,u+L,y0,S*.005,'rgba(235,220,170,.20)')}}
 const moss=(cx,cy,rx,ry)=>{for(let i=0;i<rx*2.2;i++){const u=R()*6.28,d=Math.sqrt(R());ell(x,cx+Math.cos(u)*d*rx*.75-rx*.1,cy+Math.sin(u)*d*ry*.6-ry*.25,1+R()*3,1+R()*2,R()*3,['rgba(70,120,40,.55)','rgba(120,160,55,.5)','rgba(40,85,35,.55)'][i%3])}};
 for(const[gx,gy,n,big]of[[.06,.74,16,.085],[.24,.90,11,.060],[.15,.30,8,.050],[.47,.10,9,.048],[.78,.22,14,.078],[.93,.60,12,.080],[.66,.88,12,.062],[.40,.66,5,.030],[.60,.42,4,.026]]){
   const L=[];for(let i=0;i<n;i++){const s=S*big*(i<3?.7+R()*.35:.16+R()*.35);L.push([gx*W+(R()-.5)*S*big*5,gy*H+(R()-.5)*S*big*2.8,s])}
   L.sort((a,b)=>a[1]-b[1]);for(const[u,v,s]of L){ell(x,u+s*.3,v+s*.42,s*1.08,s*.72,0,'rgba(20,18,8,.42)');const ry=s*(.62+R()*.18),a=(R()-.5)*.7;stone(u,v,s,ry,a,[30,38,48,75,200,18][Math.floor(R()*6)]);if(R()<.55)moss(u,v,s,ry)}}
 for(let i=0;i<260;i++){const s=S*(.003+R()*.008);stone(R()*W,R()*H,s,s*.7,R()*3,[35,42,30,200][i%4])}
 for(const[gx,gy,n]of[[.03,.93,34],[.13,.82,20],[.30,.97,26],[.72,.98,30],[.98,.80,34],[.86,.36,22],[.52,.04,18],[.20,.20,16]])for(let i=0;i<n;i++){const u=gx*W+(R()-.5)*S*.09,v=gy*H+(R()-.5)*S*.04,L=S*(.07+R()*.15),l=(R()-.5)*L*.9;
   curve(x,u+6,v+8,u+l*.1+6,v-L*.5+8,u+l+6,v-L*.8+8,S*.005,'rgba(0,15,5,.25)');curve(x,u,v,u+l*.1,v-L*.6,u+l,v-L*.85,S*(.0025+R()*.0035),['#2f6b34','#4f8a38','#1f5236','#6d9a3a','#88a848'][i%5])}
 // sunken branch
 let px=W*.30,py=H*1.02,a=-1.1;for(let i=0;i<14;i++){const nx=px+Math.cos(a)*S*.035,ny=py+Math.sin(a)*S*.035,w=S*.020*(1-i/17);curve(x,px+6,py+10,(px+nx)/2+6,(py+ny)/2+10,nx+6,ny+10,w,'rgba(0,0,0,.35)');curve(x,px,py,(px+nx)/2+4,(py+ny)/2,nx,ny,w,'#4a3520');curve(x,px,py-w*.25,(px+nx)/2+4,(py+ny)/2-w*.25,nx,ny-w*.25,w*.2,'#7d6038');if(i==5||i==9)curve(x,nx,ny,nx+S*.05,ny-S*.01,nx+S*.09,ny-S*.06,w*.5,'#46321e');px=nx;py=ny;a+=(R()-.4)*.35}
 for(let c=0;c<0;c++){const cx=(c%2?R()*.2:1-R()*.2)*W,cy=R()*H;for(let i=0;i<60;i++){const u=R()*6.28,L=S*(.03+R()*.09),col=['#2f6b34','#4f8a38','#1f5236','#6d9a3a'][i%4];curve(x,cx,cy,cx+Math.cos(u)*L*.5+(R()-.5)*L*.5,cy+Math.sin(u)*L*.5+(R()-.5)*L*.5,cx+Math.cos(u)*L,cy+Math.sin(u)*L,S*.003,col)}}
 x.fillStyle=rad(x,W*.5,H*.5,S*.1,W*.65,[[0,'rgba(8,60,66,.14)'],[1,'rgba(2,26,38,.56)']]);x.fillRect(0,0,W,H);
 const [atlas,f]=canvas(2048,700);paintKoi(f,R);
 const [pec,pf]=canvas(512,512);paintPectoral(pf,R);
 // small things on the bottom: snail shells, sunken leaves, fine weed
 for(let i=0;i<9;i++){const u=R()*W,v=R()*H,r=S*(.008+R()*.010);ell(x,u+r*.3,v+r*.4,r,r*.8,0,'rgba(0,0,0,.35)');for(let k=0;k<14;k++){const a=k*.62,d=r*(1-k/15);ell(x,u+Math.cos(a)*r*.22*(1-k/14),v+Math.sin(a)*r*.22*(1-k/14),d,d*.82,a,k%2?'#8d7350':'#b29a72')}}
 for(let i=0;i<26;i++){const u=R()*W,v=R()*H,L=S*(.018+R()*.028),a=R()*6.28,col=['#7a6a2a','#8a4f24','#5d6a2c','#96702c'][i%4];x.save();x.translate(u,v);x.rotate(a);ell(x,L*.15,L*.22,L,L*.42,0,'rgba(0,0,0,.3)');x.beginPath();x.moveTo(-L,0);x.quadraticCurveTo(0,-L*.62,L,0);x.quadraticCurveTo(0,L*.62,-L,0);x.fillStyle=col;x.fill();curve(x,-L,0,0,0,L,0,S*.0012,'rgba(230,210,150,.45)');for(let k=-3;k<=3;k++)for(const q of[-1,1])curve(x,k*L*.22,0,k*L*.22+L*.1,q*L*.14,k*L*.22+L*.2,q*L*.28*(1-Math.abs(k)/5),S*.0007,'rgba(230,210,150,.35)');x.restore()}
 for(let c=0;c<40;c++){const cx=R()*W,cy=R()*H;for(let i=0;i<24;i++){const u=R()*6.28,L=S*(.010+R()*.028);curve(x,cx,cy,cx+Math.cos(u)*L*.6,cy+Math.sin(u)*L*.2,cx+Math.cos(u)*L,cy+Math.sin(u)*L,S*.0014,['#3f7a3a','#2c5c36','#6a8c3c'][i%3])}}
 // leaves, flowers, reeds
 const [top,t]=canvas(W,H);
 const P=[[.085,.22,.13],[.19,.10,.085],[.045,.44,.07],[.16,.33,.055],[.90,.76,.14],[.79,.90,.095],[.955,.55,.075],[.83,.68,.05],[.90,.10,.085],[.97,.22,.055],[.07,.90,.09]];
 for(const p of P){ell(t,p[0]*W+S*.018,p[1]*H+S*.026,p[2]*S,p[2]*S,0,'rgba(0,15,15,.42)')}
 for(const p of P)pad(t,R,p[0]*W,p[1]*H,p[2]*S,R()*6.28);
 lotus(t,W*.095,H*.20,S*.075);lotus(t,W*.885,H*.745,S*.082);lotus(t,W*.895,H*.09,S*.045);
 for(const[cx,cy,dir]of[[0,H,1],[W,0,-1]])for(let i=0;i<46;i++){const L=S*(.1+R()*.26),u=(R()*1.35-.15),ex=cx+dir*Math.cos(u)*L,ey=cy-dir*Math.sin(u)*L,mx=cx+dir*Math.cos(u+.35)*L*.55,my=cy-dir*Math.sin(u+.35)*L*.55;
  t.beginPath();t.moveTo(cx+dir*R()*S*.05,cy);t.quadraticCurveTo(mx,my,ex,ey);t.quadraticCurveTo(mx+S*.014,my+S*.010,cx+dir*(R()*S*.05+S*.018),cy);t.fillStyle=['#2d5f28','#4d842f','#7a9c38','#1f4a24'][i%4];t.fill()}
 // dragonfly
 const [dfc,d]=canvas(256,256);d.translate(128,128);
 for(const[ax,ay,rx]of[[10,-52,54],[10,52,54],[-22,-46,46],[-22,46,46]]){ell(d,ax,ay,13,rx,ax>0?(ay<0?.25:-.25):(ay<0?-.2:.2),'rgba(200,235,255,.40)');curve(d,ax*.2,0,ax,ay*.5,ax+(ax>0?8:-8),ay*1.8,1.5,'rgba(255,255,255,.7)')}
 for(let i=0;i<10;i++)ell(d,-8-i*10,0,7,6-i*.35,0,i%2?'#1c6f9e':'#2bb3c9');ell(d,8,0,18,11,0,'#1d5d74');ell(d,30,-7,8,8,0,'#0e2a3a');ell(d,30,7,8,8,0,'#0e2a3a');
 const [soft,sx]=canvas(W,H);sx.filter=`blur(${Math.max(1,S*.0009)}px)`;sx.drawImage(bed,-4,-4,W+8,H+8);
 return {tex:[soft,atlas,top,dfc,pec]};
};
