.pragma library

// Local coordinates of the 207 x 27 ribbon. The same clipped path bounds
// the two streams, the travelling crest and the highlight at the playhead.
const clamp=(v,lo,hi)=>Math.max(lo,Math.min(v,hi));
const lerp=(a,b,t)=>a+(b-a)*t;
const easeOut=u=>1-(1-u)**3;
const easeBoth=u=>u*u*(3-2*u);
const ribbon={width:207,height:27,left:2,right:205};

function tint(ink,white,alpha) {
  const scale=1-Math.abs(white), add=Math.max(0,white);
  return Qt.rgba(ink.r*scale+add,ink.g*scale+add,ink.b*scale+add,alpha);
}
function wavePoint(x,phase,energy,flare){
  const u=clamp((x-ribbon.left)/(ribbon.right-ribbon.left),0,1);
  const organic=Math.sin(Math.PI*u)**.52;
  const large=.5+.5*Math.sin(20.3*u-1.10*phase+.3);
  const small=.5+.5*Math.cos(36.4*u+.69*phase-.6);
  const crest=(.77*large+.23*small)**1.55;
  const plume=flare?energy*flare.strength*flare.body*Math.exp(-(((x-flare.x)/flare.spread)**2)):0;
  const center=13.7+organic*(.9*Math.sin(10.2*u+.4)+energy*(3.28*Math.sin(19.2*u-phase)+1.2*Math.cos(30.9*u+.58*phase))-.85*plume);
  const width=organic*(2.36+1.32*Math.sin(13*u+.8)**2+energy*(2.2+5.25*crest)+1.6*plume);
  const top=center-width*(1.03+.12*large);
  const bottom=center+width*(.72+.12*small);
  return {x,center,top,bottom};
}
function samples(end,phase,energy,flare,played){
  const left=ribbon.left;
  const count=Math.max(2,Math.ceil((end-left)/2.8));
  const points=[];
  for(let i=0;i<=count;i++){
    const x=lerp(left,end,i/count);
    const v=wavePoint(x,phase,energy,flare);
    points.push(v);
    if(!played)continue;
    const lip=easeOut(clamp((end-x)/8.5,0,1));
    v.top=lerp(v.center,v.top,lip);v.bottom=lerp(v.center,v.bottom,lip);
  }
  return points;
}
function trace(ctx,points,get,move=true){
  if(move)ctx.moveTo(points[0].x,get(points[0]));
  else ctx.lineTo(points[0].x,get(points[0]));
  for(let i=1;i<points.length-1;i++){
    const a=points[i],b=points[i+1];
    ctx.quadraticCurveTo(a.x,get(a),(a.x+b.x)/2,(get(a)+get(b))/2);
  }
  const last=points[points.length-1];
  ctx.lineTo(last.x,get(last));
}
function body(ctx,points){
  ctx.beginPath();
  trace(ctx,points,p=>p.top);
  points.reverse();
  trace(ctx,points,p=>p.bottom,false);
  points.reverse();
  ctx.closePath();
}
function gradient(ctx,ink,colors){
  const linear=ctx.createLinearGradient(0,2,0,25.5);
  for(const stop of colors)linear.addColorStop(stop[0],tint(ink,stop[1],stop[2]));
  return linear;
}
function drawMeter(ctx,f,phase,energy,ink,flare,sx,inset,sy,amplitude,glow){
  ctx.reset();
  const height=ribbon.height, left=ribbon.left, right=ribbon.right;

  if(f<0)return;
  ctx.translate(inset-left*sx,sy*13.5*(1-amplitude));
  ctx.scale(sx,sy*amplitude);
  const head=lerp(left,right,f);
  const full=samples(right,phase,energy*.64,flare,false);
  body(ctx,full);
  ctx.fillStyle=gradient(ctx,ink,[[0,.03,.16],[.35,-.34,.40],[.57,-.46,.34],[.83,-.67,.24],[1,-.74,.06]]);
  ctx.fill();
  ctx.beginPath();trace(ctx,full,p=>p.top+.3);
  ctx.strokeStyle=tint(ink,.02,.22);ctx.lineWidth=.75;ctx.stroke();
  if(head-left<.02)return;

  const points=samples(head,phase,energy,flare,true);
  const crest=points[points.length-1];
  ctx.save();
  ctx.beginPath();ctx.rect(0,0,head,height);ctx.clip();
  if(flare && energy*flare.accent*flare.strength>.015){
    const glowX=clamp(flare.x,left,head);
    const center=wavePoint(glowX,phase,energy,flare).center;
    const spread=Math.min(25,flare.spread*1.27);
    const softness=ctx.createRadialGradient(glowX,center,0,glowX,center,spread);
    const brightness=energy*flare.accent*flare.strength*glow;
    softness.addColorStop(0,tint(ink,.38,.43*brightness));
    softness.addColorStop(.42,tint(ink,.16,.22*brightness));
    softness.addColorStop(1,tint(ink,.10,0));
    ctx.fillStyle=softness;
    ctx.fillRect(Math.max(0,glowX-spread),0,spread*2,height);
  }
  body(ctx,points);
  if(energy>.015){
    // Two faint strokes keep the halo local without a per-frame blur.
    ctx.strokeStyle=tint(ink,.15,.032*energy*glow);
    ctx.lineWidth=7;ctx.stroke();
    ctx.strokeStyle=tint(ink,.15,.055*energy*glow);
    ctx.lineWidth=3.5;ctx.stroke();
    ctx.fillStyle=tint(ink,-.22,.33*energy);
    ctx.fill();
  }

  ctx.fillStyle=gradient(ctx,ink,[
    [0,.49,.79],[.23,.29,.88],[.46,-.19,.96],[.58,-.06,.88],[.77,-.48,.76],[1,-.72,.44]
  ]);
  ctx.fill();
  ctx.save();
  ctx.clip();

  const stream=ctx.createLinearGradient(left,0,head,0);
  stream.addColorStop(0,tint(ink,.46,.13));
  stream.addColorStop(.24,tint(ink,.47,.69));
  stream.addColorStop(.58,tint(ink,.40,.37));
  stream.addColorStop(1,tint(ink,.65,.73));
  ctx.beginPath();
  trace(ctx,points,p=>lerp(p.top,p.bottom,.29)+Math.sin(p.x*.101-phase)*energy*.85);
  ctx.strokeStyle=stream;ctx.lineWidth=1.45;ctx.lineCap="round";ctx.lineJoin="round";ctx.stroke();

  ctx.beginPath();
  trace(ctx,points,p=>lerp(p.top,p.bottom,.71)+Math.sin(p.x*.081+phase)*energy*.43);
  ctx.strokeStyle=tint(ink,.38,.28);ctx.lineWidth=.79;ctx.stroke();

  const spread=9+2.3*energy;
  const x=Math.max(left,head-3.9);
  const spark=ctx.createRadialGradient(x,crest.center,0,x,crest.center,spread);
  spark.addColorStop(0,tint(ink,.86,.71+.15*energy));
  spark.addColorStop(.36,tint(ink,.52,.46));
  spark.addColorStop(1,tint(ink,.10,0));
  ctx.fillStyle=spark;ctx.fillRect(x-spread,0,spread*2,height);

  const edgeStart=Math.max(left,head-4.1);
  const edgeLight=ctx.createLinearGradient(edgeStart,0,head,0);
  edgeLight.addColorStop(0,tint(ink,.52,0));
  edgeLight.addColorStop(.63,tint(ink,.66,.36));
  edgeLight.addColorStop(1,tint(ink,.78,.70));
  ctx.fillStyle=edgeLight;ctx.fillRect(edgeStart,0,head-edgeStart,height);

  if(flare && energy*flare.strength>.025){
    const glowX=clamp(flare.x,left,head);
    const lit=wavePoint(glowX,phase,energy,flare);
    const bloom=ctx.createRadialGradient(glowX,lit.center,0,glowX,lit.center,flare.spread);
    bloom.addColorStop(0,tint(ink,lerp(.53,.72,flare.accent),flare.light*energy*flare.strength));
    if(flare.accent>0)bloom.addColorStop(.48,tint(ink,.48,.26*flare.accent*energy*flare.strength));
    bloom.addColorStop(1,tint(ink,.11,0));
    ctx.fillStyle=bloom;ctx.fillRect(left,0,head-left,height);

    if(flare.accent>0){
      const bandLeft=Math.max(left,glowX-flare.spread);
      const bandRight=Math.min(head,glowX+flare.spread);
      if(bandRight>bandLeft){
        const band=ctx.createLinearGradient(bandLeft,0,bandRight,0);
        const center=clamp((glowX-bandLeft)/(bandRight-bandLeft),.04,.96);
        band.addColorStop(0,tint(ink,.64,0));
        band.addColorStop(center,tint(ink,.81,.65*flare.accent*energy*flare.strength));
        band.addColorStop(1,tint(ink,.64,0));
        ctx.beginPath();
        trace(ctx,points,p=>lerp(p.top,p.bottom,.24)+.40*Math.sin(p.x*.095-phase));
        ctx.strokeStyle=band;ctx.lineWidth=1.6;ctx.stroke();
      }
    }
  }
  ctx.restore();

  ctx.beginPath();
  trace(ctx,points,p=>p.top+.26);
  ctx.strokeStyle=tint(ink,.62,.44+energy*.14);
  ctx.lineWidth=.75;
  ctx.stroke();
  ctx.restore();
}

function wakeAt(wake,now){
  if(!wake)return null;
  const t=clamp((now-wake.start)/wake.duration,0,1);
  if(t===1)return null;
  if(wake.kind==="release"){
    return Object.assign({},wake.from,{strength:wake.from.strength*(1-easeBoth(t))});
  }
  const ramp=easeBoth(clamp(t/wake.peak,0,1));
  const tail=1-easeBoth(clamp((t-wake.peak)/(1-wake.peak),0,1));
  const distance=wake.reach*(.32*t+.68*easeBoth(t));
  const wantedX=wake.x-distance;
  const wantedSpread=lerp(wake.startWidth,wake.endWidth,t);
  const from=wake.from;
  return {
    x:from?lerp(from.x,wantedX,ramp):wantedX,
    spread:from?lerp(from.spread,wantedSpread,ramp):wantedSpread,
    strength:lerp(from?.strength??0,1,ramp)*tail,
    body:lerp(from?.body??wake.body,wake.body,ramp),
    light:lerp(from?.light??wake.light,wake.light,ramp),
    accent:lerp(from?.accent??wake.accent,wake.accent,ramp)
  };
}
function pulse(kind,now,x,from) {
  const profile=kind==="resume"
    ? {duration:680,peak:.22,reach:43,startWidth:8,endWidth:31,body:1.75,light:.83,accent:1}
    : {duration:550,peak:.21,reach:23,startWidth:11,endWidth:30,body:1,light:.42,accent:0};
  return Object.assign(profile,{kind,start:now,from,x});
}
