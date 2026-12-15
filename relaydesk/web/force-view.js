// Bounded Canvas simulation. Positions are in world coordinates, labels in screen pixels.
export function forceView(graph, nodes, viewport, onNode, onEdge) {
  const canvas = document.createElement("canvas");
  canvas.className = "kg-force";
  canvas.setAttribute("aria-label", "全局图谱，可拖动节点、平移和滚轮缩放");
  viewport.append(canvas);
  const ctx = canvas.getContext("2d");
  const items = [...nodes.values()];
  const lines = graph.edges.map(edge => {
    const a = nodes.get(edge.from), b = nodes.get(edge.to);
    for (const n of [a,b]) n.degree = (n.degree || 0) + 1;
    return {a,b,edge};
  });
  items.sort((a,b) => b.degree - a.degree);
  items.forEach((n,i) => {
    const r = Math.sqrt(i) * 54, angle = i * 2.4;
    Object.assign(n, { x:r*Math.cos(angle), y:r*Math.sin(angle), vx:0, vy:0,
      radius: 6 + Math.min(17, Math.sqrt(n.degree)*4),
      color:n.kind === "document" ? "#0e9c82" : n.wiki ? "#8253cb" :
        n.kind === "entity" ? "#e76448" : /^[A-Z]+-\d+/.test(n.title) ? "#e39a21" : "#356cdc" });
  });
  let w,h,z=1,ox=0,oy=0,selected,edge,hover,drag,frame,steps=0,auto=true;
  function simulate() {
    const alpha = 1 - steps / 170;
    for (let i=0;i<items.length;i++) {
      const a = items[i];
      a.vx -= a.x * .009; a.vy -= a.y * .012;
      for (let j=i+1;j<items.length;j++) {
        const b=items[j], dx=b.x-a.x || .01, dy=b.y-a.y;
        const d2=dx*dx+dy*dy, d=Math.sqrt(d2);
        const f=Math.min(25, 3900/d2 + Math.max(0, a.radius+b.radius+40-d)*.26)/d;
        a.vx-=dx*f; a.vy-=dy*f; b.vx+=dx*f; b.vy+=dy*f;
      }
    }
    for (const {a,b} of lines) {
      const dx=b.x-a.x, dy=b.y-a.y;
      const f=(1-118/Math.max(1,Math.hypot(dx,dy)))*.05;
      a.vx+=dx*f; a.vy+=dy*f; b.vx-=dx*f; b.vy-=dy*f;
    }
    for (const n of items) {
      n.vx*=.64; n.vy*=.64;
      if (n===drag?.node) continue;
      n.x+=Math.max(-12,Math.min(12,n.vx))*alpha;
      n.y+=Math.max(-12,Math.min(12,n.vy))*alpha;
    }
  }
  function fit() {
    auto=true;
    const xs=items.map(n=>n.x), ys=items.map(n=>n.y);
    const l=Math.min(...xs), t=Math.min(...ys), r=Math.max(...xs), b=Math.max(...ys);
    z=Math.min(1.4, w/(r-l+155), h/(b-t+130));
    ox=(w-(l+r)*z)/2; oy=(h-(t+b)*z)/2;
    draw();
  }
  function draw() {
    ctx.clearRect(0,0,w,h);
    const focus=hover || selected, linked=new Set();
    for (const n of items) {
      n.sx=n.x*z+ox; n.sy=n.y*z+oy; n.r=Math.min(29,Math.max(4,n.radius*Math.sqrt(z)));
    }
    for (const line of lines) {
      const {a,b}=line;
      const hot=focus ? a===focus || b===focus : edge===line.edge;
      if (hot) { linked.add(a); linked.add(b); }
      ctx.globalAlpha=hot ? 1 : focus || edge ? .15 : .65;
      ctx.strokeStyle=hot ? "#2454c8" : line.edge.kind==="wiki" ? "#59a89f" : "#94aaca";
      ctx.lineWidth=hot ? 2.3 : 1.15;
      ctx.setLineDash(line.edge.kind==="wiki" ? [4,4] : []);
      ctx.beginPath(); ctx.moveTo(a.sx,a.sy); ctx.lineTo(b.sx,b.sy); ctx.stroke();
    }
    ctx.setLineDash([]);
    const boxes=[];
    for (const n of items) {
      const {sx:x,sy:y,r}=n;
      ctx.globalAlpha=(focus || edge) && !linked.has(n) && n!==focus ? .3 : 1;
      ctx.fillStyle=n.color;
      ctx.beginPath(); ctx.arc(x,y,r,0,Math.PI*2); ctx.fill();
      ctx.lineWidth=2; ctx.strokeStyle="white"; ctx.stroke();
      if (n===focus || n===selected) {
        ctx.beginPath(); ctx.arc(x,y,r+4,0,Math.PI*2); ctx.strokeStyle=n.color; ctx.stroke();
      }
      boxes.push([x-r-2,y-r-2,x+r+2,y+r+2]);
    }
    ctx.globalAlpha=1; ctx.textAlign="center"; ctx.font="600 12px system-ui";
    const order=[...new Set([focus,...linked,...items])].filter(Boolean);
    for (const n of order) {
      if (n!==focus && !linked.has(n) && (focus || edge || (z<.55 && n.degree<3))) continue;
      const title=n.title.length>17 ? n.title.slice(0,16)+"…" : n.title;
      const half=ctx.measureText(title).width/2+4;
      const x=Math.max(half,Math.min(w-half,n.sx)), y=n.sy+n.r+17;
      if (Math.abs(x-n.sx)>half || y<0 || y>h) continue;
      if (n!==focus && boxes.some(([l,t,r,b])=>x+half>l && x-half<r && y+5>t && y-13<b)) continue;
      boxes.push([x-half,y-13,x+half,y+5]);
      ctx.lineWidth=4; ctx.strokeStyle="#f7faff"; ctx.strokeText(title,x,y);
      ctx.fillStyle="#213759"; ctx.fillText(title,x,y);
    }
  }
  function scale(factor,x=w/2,y=h/2) {
    auto=false;
    const next=Math.max(.08,Math.min(5,z*factor));
    ox=x-(x-ox)*next/z; oy=y-(y-oy)*next/z; z=next; draw();
  }
  function hit(x,y) { return items.find(n=>Math.hypot(n.sx-x,n.sy-y)<n.r+5); }
  canvas.onwheel=e=>{ e.preventDefault(); scale(e.deltaY<0?1.15:1/1.15,e.offsetX,e.offsetY); };
  canvas.onpointerdown=e=>{
    if (e.button!==0) return;
    canvas.setPointerCapture(e.pointerId);
    drag={node:hit(e.offsetX,e.offsetY),x:e.offsetX,y:e.offsetY,ox,oy};
  };
  canvas.onpointermove=e=>{
    const x=e.offsetX,y=e.offsetY;
    if (drag) {
      auto=false;
      if (drag.node) Object.assign(drag.node,{x:(x-ox)/z,y:(y-oy)/z});
      else { ox=drag.ox+x-drag.x; oy=drag.oy+y-drag.y; }
    } else {
      hover=hit(x,y); canvas.title=hover?.title || "";
      canvas.style.cursor=hover?"pointer":"grab";
    }
    draw();
  };
  canvas.onpointerleave=()=>{hover=null;draw();};
  canvas.onpointercancel=()=>{drag=null;};
  canvas.onpointerup=e=>{
    const start=drag,x=e.offsetX,y=e.offsetY;
    drag=null; hover=null;
    if (!start || Math.hypot(x-start.x,y-start.y)>5) return;
    if (start.node) return onNode(start.node);
    let best=8, found;
    for (const {a,b,edge} of lines) {
      const dx=b.sx-a.sx,dy=b.sy-a.sy;
      const t=((x-a.sx)*dx+(y-a.sy)*dy)/(dx*dx+dy*dy);
      const d=Math.hypot(x-a.sx-t*dx,y-a.sy-t*dy);
      if (t>=0 && t<=1 && d<best) { best=d; found=edge; }
    }
    if (found) onEdge(found);
  };
  function resize() {
    w=viewport.clientWidth; h=viewport.clientHeight;
    const ratio=Math.min(2,devicePixelRatio||1);
    canvas.width=w*ratio; canvas.height=h*ratio;
    ctx.setTransform(ratio,0,0,ratio,0,0); fit();
  }
  const observer=new ResizeObserver(resize);
  observer.observe(viewport); resize();
  function tick() {
    for (let i=0;i<3 && steps<170;i++,steps++) simulate();
    if (auto) fit(); else draw();
    if (steps<170) frame=requestAnimationFrame(tick);
  }
  tick();
  return {fit,scale,highlight(n,e){selected=n;edge=e;hover=null;draw();},
    close(){cancelAnimationFrame(frame);observer.disconnect();}};
}
