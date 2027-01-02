// SPDX-License-Identifier: GPL-3.0-or-later
PAINT.winter=(W,H)=>{
 const R=rng(44),S=H,A=W/H;
 const [c,x]=canvas(W,H);x.fillStyle='#0b1740';x.fillRect(0,0,W,H);
 const mx=W*.57,my=S*.21;
 ['#0f1f4d','#142a5c','#1b376c','#24477d','#2f588d'].forEach((col,i)=>sheet(x,S,col,pCircle(mx,my,S*(1.05-i*.2)),2.2));
 ['#5f86b4','#a9c3dc'].forEach((col,i)=>sheet(x,S,col,pCircle(mx,my,S*(.115-i*.032)),1.4));sheet(x,S,'#fdf6dc',pCircle(mx,my,S*.058),1.4);
 for(const[u,v,r]of[[.34,.20,.010],[.315,.232,.006],[.30,.19,.007]])sheet(x,S,'#ecdfba',pCircle(W*mx/W+S*(u-.32),S*v,S*r),.3);
 for(let i=0;i<16*A;i++){const u=R()*W,v=R()*S*.40,r=S*(.002+R()*.004);sheet(x,S,'#e8f0ff',pPoly([[u-r,v],[u,v-r*1.7],[u+r,v],[u,v+r*1.7]]),.2)}
 const peaks=(base,amp,col,cap,seed,step)=>{const r=rng(seed);let pts=[[-50,base*S]],u=-50,up=true;while(u<W+50){u+=S*(step*.6+r()*step*.7);pts.push([u,(base-(up?amp*(.55+r()*.45):amp*r()*.2))*S]);up=!up}
   sheet(x,S,col,pPoly([...pts,[W+60,H],[-60,H]]),2);for(let i=1;i<pts.length-1;i++){const[a,b,d]=[pts[i-1],pts[i],pts[i+1]];if(b[1]<a[1]&&b[1]<d[1]){const L=(q,k)=>[b[0]+(q[0]-b[0])*k,b[1]+(q[1]-b[1])*k];sheet(x,S,cap,pPoly([b,L(d,.42),L(d,.30),[b[0]+S*.018,b[1]+amp*S*.22],[b[0],b[1]+amp*S*.17],[b[0]-S*.017,b[1]+amp*S*.25],L(a,.30),L(a,.42)]),.5)}}};
 peaks(.64,.27,'#3a5a92','#c9d8f0',3,.16);peaks(.69,.18,'#2c467c','#a8bee4',8,.12);
 const fir=(cx,b,h,col,snow,lift)=>{const N=h>S*.2?6:h>S*.09?4:3;sheet(x,S,'#241a22',pPoly([[cx-h*.03,b],[cx-h*.03,b-h*.14],[cx+h*.03,b-h*.14],[cx+h*.03,b]]),lift);
   for(let i=0;i<N;i++){const k=i/N,y=b-h*(.09+.72*k),w=h*.30*(1-k*.72),th=h*.34*(1-k*.35);
     const pts=[[cx,y-th]];pts.push([cx+w,y]);for(let j=3;j>=-3;j--)pts.push([cx+w*j/3.6,y+(j%2?h*.005:h*.032*(1-k*.5))]);pts.push([cx-w,y]);
     sheet(x,S,col,pPoly(pts),lift);
     if(snow)sheet(x,S,snow,pPoly([[cx,y-th],[cx+w*.46,y-th*.52],[cx+w*.24,y-th*.56],[cx+w*.10,y-th*.40],[cx-w*.08,y-th*.57],[cx-w*.24,y-th*.44],[cx-w*.46,y-th*.52]]),lift*.4)}};
 const band=(base,amp,freq,ph,ground,count,hmin,hvar,col,snow,lift)=>{const y=u=>(base+amp*Math.sin(u/S*freq+ph)+amp*.45*Math.sin(u/S*freq*2.2+ph*1.7))*S;
   for(let i=0;i<count;i++){const u=(i+R())/count*W;fir(u,y(u)+S*(.008+R()*.018),S*(hmin+R()*hvar),col,snow,lift)}waveSheet(x,W,H,S,ground,base,amp,freq,ph,2)};
 band(.715,.016,3.0,1,'#4a69a6',Math.round(90*A),.045,.055,'#27406f',null,.5);
 band(.755,.022,3.6,3,'#6d8cc4',Math.round(52*A),.075,.085,'#1c3560','#8ea8d6',.8);
 band(.805,.024,2.8,5,'#93aeda',Math.round(22*A),.11,.12,'#15405a','#d3e0f6',1);
 band(.885,.020,3.2,2,'#bacdee',0,0,0,'#000',null,1);
 // big firs, left side
 for(const[u,b,h]of[[.015,1.00,.74],[.135,.955,.50],[.085,.93,.34],[.215,.915,.30],[.265,.885,.18],[.60,.885,.22],[.645,.868,.15]])fir(u*W,b*S,h*S,'#0f3148','#e6eefc',1.8);
 // a thicker sheet than the landscape uses: long shadow, bright cut edge
 const deep=(col,path,l)=>{const k=l===undefined?1:l;x.save();if(k>0){x.shadowColor='rgba(4,6,28,.62)';x.shadowBlur=S*.010*(.6+k);x.shadowOffsetX=S*.0075*(.4+k);x.shadowOffsetY=S*.0095*(.4+k)}
  x.beginPath();path(x);x.fillStyle=col;x.fill();x.restore();if(k>0){x.save();x.beginPath();path(x);x.clip();x.beginPath();path(x);x.translate(S*.0016,S*.0018);x.lineWidth=S*.0022;x.strokeStyle='rgba(255,236,214,.38)';x.stroke();x.restore()}};
 // the house, cut off by the right edge
 const U=S*.001,hx=W-215*U,hy=S*.955;const X=v=>hx+v*U,Y=v=>hy-v*U;
 const q=(pts,col,l)=>deep(col,pPoly(pts.map(p=>[X(p[0]),Y(p[1])])),l===undefined?1:l);
 fir(X(-250),Y(-10),S*.52,'#123a4f','#dbe6fa',1.6);
 q([[40,430],[40,610],[120,610],[120,390]],'#8a4a46',1.4);for(let r=0;r<8;r++)for(let k=0;k<3;k++)q([[44+k*25+(r%2)*8,440+r*20],[44+k*25+(r%2)*8,456+r*20],[64+k*25+(r%2)*8,456+r*20],[64+k*25+(r%2)*8,440+r*20]],['#a85a4e','#7a3f3e','#96504a'][(r+k)%3],.2);
 q([[28,606],[28,630],[132,630],[132,606]],'#eef3ff');
 q([[-210,0],[-210,300],[0,470],[260,300],[260,0]],'#7c4630',2);
 q([[-222,-4],[-222,306],[272,306],[272,-4]],'#4a261c',1.6);for(let v=8;v<300;v+=34){q([[-212,v],[-212,v+27],[262,v+27],[262,v]],(v/34|0)%2?'#a8633f':'#8f5236',1);q([[-204,v+19],[-204,v+23],[254,v+23],[254,v+19]],'rgba(255,214,170,.22)',0)}
 for(let v=8;v<300;v+=34)for(const e of[-214]){deep('#c98f5e',pCircle(X(e),Y(v+13),16*U),.5);deep('#8a5636',pCircle(X(e),Y(v+13),9*U),.1);deep('#c98f5e',pCircle(X(e),Y(v+13),4*U),.1)}
 q([[-150,300],[0,425],[150,300]],'#6a3a2c');for(let a=-120;a<130;a+=24)q([[a,300],[a,300+Math.max(6,108-Math.abs(a)*.78)],[a+9,300+Math.max(6,104-Math.abs(a)*.78)],[a+9,300]],'#57301f',.3);
 // round attic window
 deep('#3a2018',pCircle(X(0),Y(345),46*U),1);deep('#ffc45a',pCircle(X(0),Y(345),36*U),.4);q([[-3,309],[-3,381],[3,381],[3,309]],'#3a2018',.2);q([[-36,342],[-36,348],[36,348],[36,342]],'#3a2018',.2);
 // big window with frame, curtains, sill
 q([[-170,70],[-170,240],[-20,240],[-20,70]],'#3a2018',1.4);q([[-158,82],[-158,228],[-32,228],[-32,82]],'#ffd27a',.3);q([[-158,82],[-158,150],[-32,150],[-32,82]],'#ffb64a',0);
 q([[-158,228],[-110,228],[-132,170],[-146,130],[-158,120]],'#c0453a',.5);q([[-32,228],[-80,228],[-58,170],[-44,130],[-32,120]],'#c0453a',.5);
 q([[-128,82],[-124,112],[-102,112],[-98,82]],'#8a3a2a',.4);for(const[a,b]of[[-120,126],[-108,134],[-112,120]])deep('#4d7a3a',pCircle(X(a),Y(b),11*U),.3);
 q([[-98,82],[-98,228],[-92,228],[-92,82]],'#4a2a1c',.2);q([[-158,156],[-158,162],[-32,162],[-32,156]],'#4a2a1c',.2);
 q([[-182,52],[-182,70],[-8,70],[-8,52]],'#a8663f');deep('#eef3ff',p=>{p.moveTo(X(-186),Y(68));p.quadraticCurveTo(X(-140),Y(98),X(-100),Y(76));p.quadraticCurveTo(X(-50),Y(100),X(-4),Y(68));p.closePath()},.6);
 // door with wreath and lantern
 q([[30,0],[30,196],[136,196],[136,0]],'#3a2018',1.2);q([[42,0],[42,184],[124,184],[124,0]],'#2f6b58',.4);for(const a of[62,83,104])q([[a,0],[a,184],[a+3,184],[a+3,0]],'#245445',0);
 for(let i=0;i<22;i++){const a=i/22*6.283;deep(i%5?'#3f8a4a':'#d8412f',pLeaf(X(83+Math.cos(a)*24),Y(130+Math.sin(a)*24),18*U,6*U,a*-1+1.4),.3)}
 deep('#f4c95a',pCircle(X(108),Y(82),7*U),.4);q([[160,140],[160,176],[186,176],[186,140]],'#ffd070',.8);q([[155,176],[173,192],[191,176]],'#2a1a16');
 // roof with thick snow and icicles
 q([[-285,262],[0,505],[300,275],[290,248],[0,470],[-270,240]],'#3d221c',1.4);
 // snow as two stacked strips along the slopes, so the gable and its window stay visible
 const snowCap=(col,off,thick,l)=>deep(col,p=>{p.moveTo(X(-306),Y(262+off));p.bezierCurveTo(X(-200),Y(350+off),X(-90),Y(455+off),X(0),Y(532+off));p.bezierCurveTo(X(95),Y(462+off),X(215),Y(362+off),X(322),Y(282+off));
   p.quadraticCurveTo(X(312),Y(252+off),X(286),Y(262+off));
   const edge=(x0,y0,x1,y1,n)=>{for(let k=1;k<=n;k++){const u=k/n,m=(k-.5)/n;p.quadraticCurveTo(X(x0+(x1-x0)*m),Y(y0+(y1-y0)*m-(k%2?24:10)+off+thick),X(x0+(x1-x0)*u),Y(y0+(y1-y0)*u+off+thick))}};
   edge(286,262,0,478,7);edge(0,478,-268,252,7);p.quadraticCurveTo(X(-296),Y(240+off),X(-306),Y(262+off));p.closePath()},l);
 snowCap('#9fb4e0',-14,-8,1.5);snowCap('#f4f8ff',6,0,1.2);
 for(let i=0;i<7;i++){const a=-268+i*15+R()*4,v=247+(a+270)*.84,L=14+R()*26;q([[a-6,v],[a,v-L],[a+6,v+3]],'#cfe4ff',.4)}
 // woodpile and sled
 for(let r=0;r<3;r++)for(let k=0;k<4-r;k++){const a=-330+k*38+r*19,b=24+r*32;deep('#c08a58',pCircle(X(a),Y(b),19*U),.6);deep('#99663c',pCircle(X(a),Y(b),11*U),.1)}
 waveSheet(x,W,H,S,'#dbe6fb',.955,.012,3.0,.4,2);
 // footprints from the door
 for(let i=0;i<16;i++){const k=i/15,u=X(60)-k*W*.20-Math.sin(k*3)*W*.02,v=S*(.965+.025*k)+(i%2?S*.007:-S*.004);sheet(x,S,'#aabce4',p=>p.ellipse(u,v,S*.008,S*.0036,.2,0,7),.1)}
 waveSheet(x,W,H,S,'#eef4ff',.992,.008,4.0,2,2);grain(x,W,H,18);
  const [out,o]=canvas(W,H);o.translate(W,0);o.scale(-1,1);o.drawImage(c,0,0);
 return {tex:[out]};
};
