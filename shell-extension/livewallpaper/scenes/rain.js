// SPDX-License-Identifier: GPL-3.0-or-later
PAINT.rain=(W,H)=>{
 const R=rng(57),S=H,A=W/H;
 const [c,x]=canvas(W,H);
 x.fillStyle=lin(x,0,0,0,H,[[0,'#0d1830'],[.45,'#2b3a5e'],[.68,'#52405c'],[.72,'#1b1a2a'],[1,'#0b0d16']]);x.fillRect(0,0,W,H);
 let u=0;while(u<W){const w=S*(.05+R()*.12),h=S*(.12+R()*.36),y=S*.72-h;x.fillStyle=['#141b30','#1a2238','#10162a'][Math.floor(R()*3)];x.fillRect(u,y,w,h);
  for(let a=u+S*.01;a<u+w-S*.012;a+=S*.018)for(let b=y+S*.015;b<S*.70;b+=S*.026)if(R()<.28){x.fillStyle=['#ffd27a','#ffe9b8','#9fd0ff','#ff9d5c'][Math.floor(R()*4)];x.fillRect(a,b,S*.009,S*.013)}u+=w+S*.008}
 const light=(cx,cy,r,col)=>{x.fillStyle=rad(x,cx,cy,0,r*3,[[0,col],[1,'rgba(0,0,0,0)']]);x.globalAlpha=.45;x.beginPath();x.arc(cx,cy,r*3,0,7);x.fill();x.globalAlpha=1;ell(x,cx,cy,r,r,0,col)};
 for(let i=0;i<70*A;i++){const y=S*(.62+R()*.16);light(R()*W,y,S*(.004+R()*.011),['#ffc561','#ff7a4d','#ffe6b0','#6fd3ff','#ff4d6a','#8dffb0'][Math.floor(R()*6)])}
 for(const a of[.13,.36,.66,.88]){x.fillStyle='#05070c';x.fillRect(a*W,S*.40,S*.007,S*.36);light(a*W+S*.003,S*.40,S*.020,'#ffdc95')}
 for(let i=0;i<240*A;i++){const px=R()*W,y=S*(.74+R()*.25);x.globalAlpha=.10+R()*.22;x.fillStyle=['#ffc561','#ff7a4d','#6fd3ff','#ffe6b0','#ff4d6a'][Math.floor(R()*5)];x.fillRect(px,y,S*.004,S*(.015+R()*.07));x.globalAlpha=1}
 const blur=r=>{const[b,y]=canvas(W,H);y.filter=`blur(${r}px)`;y.drawImage(c,-r*2,-r*2,W+r*4,H+r*4);return b};
 const far=blur(Math.max(2,S*.018)),near=blur(Math.max(1,S*.0035));
 const b=far.getContext('2d');b.globalCompositeOperation='screen';const R2=rng(8);
 for(let i=0;i<120*A;i++){const u=R2()*W,v=S*(.56+R2()*R2()*.34),r=S*(.008+R2()*R2()*.034),col=['255,190,90','255,120,80','255,228,170','90,200,255','255,80,120','130,255,180'][Math.floor(R2()*6)],al=.10+R2()*.30;
  b.filter=`blur(${Math.max(1,S*.0018)}px)`;ell(b,u,v,r,r,0,`rgba(${col},${al})`);b.beginPath();b.arc(u,v,r*.92,0,7);b.lineWidth=r*.12;b.strokeStyle=`rgba(${col},${al*.7})`;b.stroke()}
 return {tex:[far,near]};
};
