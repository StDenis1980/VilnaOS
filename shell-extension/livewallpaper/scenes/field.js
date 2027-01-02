// SPDX-License-Identifier: GPL-3.0-or-later
PAINT.field=(W,H)=>{
 const R=rng(12),S=H,A=W/H;
 const [sky,s]=canvas(W,H);s.fillStyle='#2f6fb0';s.fillRect(0,0,W,H);
 const sx=W*.68,sy=S*.40;
 ['#3d82bd','#5a9cc9','#7db7d2','#a8d0d6','#d3e3cf','#f3e7bd','#fbd995'].forEach((c,i)=>sheet(s,S,c,pCircle(sx,sy,S*(1.12-i*.15)),2.2));
 ['#f9c66a','#f6a94e','#fbe6a0'].forEach((c,i)=>sheet(s,S,c,pCircle(sx,sy,S*(.135-i*.035)),1.4));grain(s,W,H,16);
 // clouds: their own sheet, wraps around
 const [cl,c]=canvas(W,H);
 const cloud=(cx,cy,k)=>{for(const off of[-W,0,W]){const parts=[[-1.5,.25,.55],[-.8,-.15,.85],[0,-.45,1.1],[.85,-.1,.8],[1.5,.25,.5]];
   for(const[layer,col]of[[1,'#cfe0ee'],[0,'#fffaf0']])sheet(c,S,col,p=>{for(const[dx,dy,r]of parts){p.moveTo(cx+off+dx*k+r*k,cy+dy*k-layer*k*.22);p.arc(cx+off+dx*k,cy+dy*k-layer*k*.22,r*k*(layer?.9:1),0,7)}p.rect(cx+off-1.5*k,cy+.1*k-layer*k*.22,3*k,.7*k)},1.2)}};
 cloud(W*.12,S*.17,S*.055);cloud(W*.43,S*.10,S*.032);cloud(W*.83,S*.20,S*.044);cloud(W*.61,S*.07,S*.022);
 // land
 const [land,x]=canvas(W,H);
 waveSheet(x,W,H,S,'#8fa9c9',.585,.030,3.1,1.0,1.6);
 waveSheet(x,W,H,S,'#6f93ad',.615,.028,4.0,2.6,1.6);
 const fir=(cx,b,h,col,dark)=>{for(let i=0;i<3;i++){const y=b-h*(.12+i*.26),w=h*(.30-i*.065);sheet(x,S,i%2?col:dark,pPoly([[cx-w,y],[cx,y-h*.44],[cx+w,y]]),.5)}};
 const y3=u=>(.655+.022*Math.sin(u/S*3.4+4)+.01*Math.sin(u/S*7.5+1))*S;
 for(let i=0;i<70*A;i++){const u=R()*W;fir(u,y3(u)+S*.012,S*(.035+R()*.045),'#3f7468','#315f58')}
 waveSheet(x,W,H,S,'#7fa86a',.665,.022,3.4,4,1.8);
 // the windmill
 const mx=W*.57,mb=S*.672;sheet(x,S,'#f3e3c0',pPoly([[mx-S*.022,mb],[mx-S*.012,mb-S*.085],[mx+S*.012,mb-S*.085],[mx+S*.022,mb]]),.8);sheet(x,S,'#a8452f',pPoly([[mx-S*.018,mb-S*.083],[mx,mb-S*.108],[mx+S*.018,mb-S*.083]]),.8);
 // patchwork fields
 waveSheet(x,W,H,S,'#e5bd55',.715,.020,2.7,.6,2);
 waveSheet(x,W,H,S,'#c8cc62',.745,.024,3.3,2.9,2);
 const path=[[W*.53,S*.752],[W*.56,S*.79],[W*.50,S*.84],[W*.53,S*.90],[W*.46,S*1.02],[W*.59,S*1.02],[W*.60,S*.90],[W*.545,S*.84],[W*.585,S*.79],[W*.545,S*.752]];
 sheet(x,S,'#f1dcae',c=>{c.moveTo(W*.535,S*.752);c.bezierCurveTo(W*.62,S*.80,W*.44,S*.86,W*.46,S*1.02);c.lineTo(W*.60,S*1.02);c.bezierCurveTo(W*.55,S*.86,W*.66,S*.80,W*.55,S*.752);c.closePath()},1);
 // paper trees
 const [tc,tx2]=canvas(W,H);
 const round=(cx,b,h,cols)=>{sheet(tx2,S,'rgba(40,60,20,.25)',p=>p.ellipse(cx,b,h*.34,h*.05,0,0,7),.1);sheet(tx2,S,'#6b4630',pPoly([[cx-h*.040,b],[cx-h*.022,b-h*.5],[cx+h*.022,b-h*.5],[cx+h*.040,b]]),.6);
   for(const s2 of[-1,1])sheet(tx2,S,'#6b4630',pPoly([[cx,b-h*.30],[cx+s2*h*.15,b-h*.52],[cx+s2*h*.135,b-h*.545],[cx,b-h*.37]]),.4);
   const cy=b-h*.66;[[0,0,.34],[-.2,.08,.22],[.21,.06,.23],[-.09,-.15,.22],[.13,-.13,.19]].forEach((q,i)=>sheet(tx2,S,cols[i%cols.length],pCircle(cx+q[0]*h,cy+q[1]*h,q[2]*h),1.2));
   for(let i=0;i<26;i++){const a=R()*6.28,d=Math.sqrt(R())*h*.31;sheet(tx2,S,cols[(i+1)%cols.length],pLeaf(cx+Math.cos(a)*d,cy+Math.sin(a)*d*.85,h*.075,h*.024,-1.2+R()*.9),.35)}};
 const poplar=(cx,b,h)=>{sheet(tx2,S,'#6b4630',pPoly([[cx-h*.02,b],[cx-h*.012,b-h*.3],[cx+h*.012,b-h*.3],[cx+h*.02,b]]),.5);sheet(tx2,S,'#2f6b55',pLeaf(cx,b-h*.16,h*.86,h*.17,-1.5708),1.2);sheet(tx2,S,'#47895f',pLeaf(cx,b-h*.22,h*.66,h*.10,-1.5708),.8)};
 poplar(W*.285,S*.745,S*.17);poplar(W*.305,S*.752,S*.13);poplar(W*.80,S*.74,S*.15);poplar(W*.825,S*.75,S*.19);
 round(W*.075,S*.80,S*.37,['#3f8a4b','#5aa24f','#79b652','#2f7347','#9cc65a']);round(W*.19,S*.765,S*.23,['#e0a53a','#eebb46','#f4cf5e','#c9832f','#f7dc7c']);
 round(W*.925,S*.815,S*.40,['#2f7a55','#43905a','#66a85c','#25654b','#8cbd62']);round(W*.715,S*.755,S*.14,['#d9643f','#e98550','#f2a566','#b94b33','#f6bd7e']);
 const G=['#3f8a4b','#5aa24f','#79b652','#2f7347','#9cc65a'],Y=['#e0a53a','#eebb46','#f4cf5e','#c9832f','#f7dc7c'],O=['#d9643f','#e98550','#f2a566','#b94b33','#f6bd7e'];
 for(const[u,b,h,c]of[[.135,.742,.12,G],[.165,.748,.09,O],[.245,.80,.20,G],[.355,.738,.085,G],[.385,.742,.11,Y],[.425,.735,.065,G],[.655,.742,.09,G],[.685,.75,.12,Y],[.765,.79,.19,G],[.865,.75,.13,O],[.985,.77,.22,Y]])round(W*u,S*b,S*h,c);
 for(const[u,b,h]of[[.115,.755,.16],[.33,.742,.10],[.635,.738,.085],[.745,.745,.12]])poplar(W*u,S*b,S*h);
 waveSheet(x,W,H,S,'#86ac45',.845,.016,3.8,5.2,2.4);grain(x,W,H,18);
 // foreground: sways as one calm sheet
 const [wc,wx]=canvas(W,H),[cc,ccx]=canvas(W,H),[fg,low]=canvas(W,H);let f=low;
 const tuft=(cx,b,h,col)=>{for(let i=-3;i<=3;i++)sheet(f,S,col,pLeaf(cx+i*h*.06,b,h*(1-Math.abs(i)*.13),h*.075,-1.5708+i*.22+(R()-.5)*.15),.5)};
 const wheat=(cx,b,h,lean)=>{const tx=cx+lean*h,ty=b-h;sheet(f,S,'#b8862f',pPoly([[cx-S*.002,b],[tx-S*.0015,ty],[tx+S*.0015,ty],[cx+S*.002,b]]),.4);for(let k=0;k<6;k++)for(const q of[-1,1])sheet(f,S,k%2?'#f2c65a':'#e4ad40',pLeaf(tx-lean*k*S*.004,ty+k*S*.012,S*.026,S*.0065,-1.5708+q*.55+lean),.4);sheet(f,S,'#f7d577',pLeaf(tx,ty+S*.004,S*.028,S*.006,-1.5708+lean),.4)};
 const corn=(cx,cy,r)=>{[['#2d3f9e',1,11,0],['#4467cf',.76,9,.3],['#7d9bea',.48,7,.1]].forEach(([col,k,n,ph])=>sheet(f,S,col,p=>{for(let i=0;i<n;i++){const a=i/n*6.283+ph,L=r*k,da=3.14159/n*.92,P=(an,d)=>[cx+Math.cos(an)*d,cy+Math.sin(an)*d*.82];p.moveTo(cx,cy);p.lineTo(...P(a-da,L*.98));p.lineTo(...P(a-da*.45,L*.76));p.lineTo(...P(a,L*1.08));p.lineTo(...P(a+da*.45,L*.76));p.lineTo(...P(a+da,L*.98));p.closePath()}},.7));
   sheet(f,S,'#5b2a7e',pCircle(cx,cy,r*.2),.6);for(let i=0;i<7;i++){const a=i/7*6.283;sheet(f,S,'#c9a0e4',pCircle(cx+Math.cos(a)*r*.12,cy+Math.sin(a)*r*.1,r*.04),.2)}};
 const daisyP=(cx,cy,r)=>{for(let i=0;i<10;i++)sheet(f,S,'#fffaf0',pLeaf(cx,cy,r,r*.24,i/10*6.283),.35);sheet(f,S,'#f2ac27',pCircle(cx,cy,r*.3),.4)};
 f=wx;for(let i=0;i<14*A;i++)wheat((i+R())/(14*A)*W,S*1.03,S*(.13+R()*.10),(R()-.5)*.22);
 f=ccx;for(let i=0;i<11*A;i++){const u=(i+R()*.8)/(11*A)*W,h=S*(.09+R()*.15),l=(R()-.5)*S*.04,r=S*(.019+R()*.015);sheet(f,S,'#3f7a3c',pPoly([[u-S*.003,S*1.02],[u+l-S*.002,S-h],[u+l+S*.002,S-h],[u+S*.003,S*1.02]]),.4);
   for(const q of[-1,1])sheet(f,S,'#57944a',pLeaf(u+l*.5,S-h*(q<0?.35:.55),S*.05,S*.008,-1.5708+q*.75),.4);corn(u+l,S-h,r)}
 f=low;for(let i=0;i<18*A;i++)tuft((i+R())/(18*A)*W,S*1.03,S*(.06+R()*.07),['#2f6a38','#4a8a3c','#6aa344','#245a34'][i%4]);
 for(let i=0;i<9*A;i++)daisyP(R()*W,S*(.93+R()*.055),S*(.011+R()*.008));for(const g of[wx,ccx,low,tx2])grain(g,W,H,18);
 // windmill sails
 const [mill,m]=canvas(256,256);m.translate(128,128);for(let i=0;i<4;i++){m.rotate(1.5708);sheet(m,600,'#fff4dc',pPoly([[10,-6],[122,-38],[122,-6]]),1);sheet(m,600,'#7a5234',pPoly([[0,-4],[120,-6],[120,-1],[0,3]]),.6)}sheet(m,600,'#a8452f',pCircle(0,0,10),1);
 return {tex:[sky,cl,land,tc,wc,cc,fg,mill]};
};
