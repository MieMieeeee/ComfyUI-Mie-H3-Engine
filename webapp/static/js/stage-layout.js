/* Placeholders only illustrate blocking. Export pixels on explicit request
   when every actor has a loaded picture. */
function stageLayout() {
  const images = new Map();
  const swatch = (stage,id) => ["#516877","#a56344","#4f8074","#7d617e"][stage.ids.indexOf(id)%4];
  let drag, serial = 0;
  const clamp = (v, min, max) => Math.min(max, Math.max(min,v));

  function rect(p,w,h) {
    const image = p.photo && images.get(p.id);
    const ratio = image ? image.naturalWidth/image.naturalHeight : .43;
    const height = Math.min(h*p.h, w/ratio);
    const width = height*ratio;
    p.h = Math.max(.1, height/h);
    p.x = clamp(p.x, width/2/w, 1-width/2/w);
    p.y = clamp(p.y, p.h, 1);
    return {x:p.x*w-width/2,y:p.y*h-height,width,height};
  }
  function paint(canvas,stage,selection) {
    const w=canvas.width, h=canvas.height, ctx=canvas.getContext("2d");
    ctx.fillStyle="#d8dddf";
    ctx.fillRect(0,0,w,h);
    const bg = stage.background && images.get("background");
    if(bg) {
      const scale=Math.min(w/bg.naturalWidth,h/bg.naturalHeight);
      const a=bg.naturalWidth*scale,b=bg.naturalHeight*scale;
      ctx.drawImage(bg,(w-a)/2,(h-b)/2,a,b);
    }
    for (const p of stage.layers) {
      const {x,y,width,height}=rect(p,w,h);
      ctx.save();
      const flip = !p.photo && ["left","right"].includes(p.facing) ? p.facing==="left" : p.flip;
      ctx.translate(x+(flip?width:0),y);
      if(flip) ctx.scale(-1,1);
      if(p.photo && images.has(p.id)) ctx.drawImage(images.get(p.id),0,0,width,height);
      else {
        ctx.scale(width/100,height/235);
        ctx.fillStyle=swatch(stage,p.id);
        const profile = !["camera","back","counter"].includes(p.facing);
        const head = profile ? "M54 0 Q83 0 81 29 L88 40 L81 42 Q81 57 66 60" : "M50 0 C88 0 88 48 66 60";
        ctx.fill(new Path2D(head+" L66 68 Q96 71 94 94 L100 155 L87 155 L76 101 L80 225 L93 235 L57 235 L50 157 L43 235 L11 235 L21 225 L24 101 L13 155 L0 155 L6 94 Q7 71 36 68 L36 58 Q18 50 20 26 Q21 0 50 0 Z"));
        if(!profile) {
          ctx.fillStyle="rgba(0,0,0,.38)";
          if(p.facing==="camera") {
            ctx.beginPath();
            for(const cx of [39,61]) { ctx.moveTo(cx+3,32);ctx.arc(cx,32,3,0,2*Math.PI); }
            ctx.fill();
          } else {
            ctx.fill(new Path2D("M50 0 C87 0 84 40 66 55 Q50 51 34 55 C15 40 13 0 50 0 Z"));
          }
        }
      }
      ctx.restore();
    }
    if(selection) {
      const {x,y,width,height}=rect(selection,w,h);
      ctx.strokeStyle="#17382c";ctx.lineWidth=5;ctx.strokeRect(x,y,width,height);
      ctx.strokeStyle="#aaf086";ctx.lineWidth=2;ctx.strokeRect(x,y,width,height);
    }
  }
  return {
    stage:null, selectedLayer:null, stageError:"", stageSaving:false,
    async openStage(row, reset=false) {
      const batch=++serial;
      const ids=Object.keys(row.opening);
      const saved=!reset && row.choice.stage && JSON.parse(row.choice.stage);
      const sources = [["background",this.slotRow(row.depends_on[0])],
        ...ids.map(id=>[id,this.rowForPortrait(id)])];
      images.clear();
      drag=null;
      this.stageError="";
      this.stage=null;
      if(!this.$refs.stageDialog.open) this.$refs.stageDialog.showModal();
      const missing=[];
      await Promise.all(sources.map(async ([key,item])=>{
        if(item?.choice?.name) await this.loadSample(item,item.choice.name);
        const url=item && this.preview(item);
        if(!url) return;
        const image = new Image();
        image.src=url;
        try {
          await image.decode();
          if(batch===serial) images.set(key,image);
        } catch { missing.push(key==="background"?"环境底图":this.roleName(key)); }
      }));
      if(batch!==serial) return;
      if(missing.length) this.stageError=missing.join("、")+"加载失败，已用占位图代替。";
      const layers=saved ? saved.layers : ids.map((id,i)=>({
        id, x:(i+1)/(ids.length+1), y:.9, h:.66, flip:false, photo:false
      }));
      for(const p of layers) {
        if(!images.has(p.id)) p.photo=false;
        p.facing ||= "script";
      }
      this.stage={key:row.slot_id,ids,layers,background:images.has("background") && (!saved || saved.background)};
      this.selectedLayer=layers[0];
      const [w,h]=this.videoSize.split("x").map(Number);
      const canvas=this.$refs.stageCanvas;
      canvas.width=w; canvas.height=h;
      this.drawStage();
    },
    hasStageImage(key){return images.has(key)},
    stageColor(id){return swatch(this.stage,id)},
    drawStage(){ paint(this.$refs.stageCanvas,this.stage,this.selectedLayer); },
    chooseLayer(p){ this.selectedLayer=p; this.drawStage(); },
    stageOrder(front){
      const layers=this.stage.layers, p=this.selectedLayer;
      layers.splice(layers.findIndex(q=>q.id===p.id),1);
      if(front) layers.push(p); else layers.unshift(p);
      this.drawStage();
    },
    moveLayer(e) {
      if(this.stageSaving || !this.stage)return;
      const c=this.$refs.stageCanvas, box=c.getBoundingClientRect();
      const x=(e.clientX-box.left)/box.width,y=(e.clientY-box.top)/box.height;
      if(e.type==="pointerdown"){
        const hit=[...this.stage.layers].reverse().find(p=>{
          const r=rect(p,c.width,c.height);
          return x*c.width>=r.x && x*c.width<=r.x+r.width && y*c.height>=r.y && y*c.height<=r.y+r.height;
        });
        if(!hit)return;
        c.setPointerCapture(e.pointerId);
        drag={x:x-hit.x,y:y-hit.y};
        this.chooseLayer(hit);
      } else if(drag && c.hasPointerCapture(e.pointerId)) {
        Object.assign(this.selectedLayer,{x:x-drag.x,y:y-drag.y});
        this.drawStage();
      }
    },
    stagePosition(choice,id){
      if(!choice?.stage)return "";
      const p=JSON.parse(choice.stage).layers.find(layer=>layer.id===id);
      if(!p)return "";
      const face={left:"朝左",right:"朝右",camera:"面向镜头",back:"背向镜头",counter:"面向柜台"};
      return [p.x<.38?"左侧":p.x>.62?"右侧":"中间",face[p.facing]||"沿用朝向",
              "画面高度约 "+Math.round(p.h*100)+"%"].join(" · ");
    },
    actPosition(act,id){
      const local=this.slotRow("layout:"+act.shot_ids[0]);
      const row=local && local.choice.mode!=="inherit" ? local : this.layoutFor(act);
      return this.stagePosition(row?.choice,id)||act.blocking[id]||"画外";
    },
    canExportStage(){
      return !!this.stage?.layers.length && this.stage.layers.every(p=>p.photo && images.has(p.id));
    },
    async saveStage(withImage=false){
      if(this.stageSaving || !this.stage)return;
      const {key,layers,background}=this.stage;
      const stage=JSON.stringify({layers,background});
      if(!withImage){
        this.edit(this.slotRow(key),{mode:"stage",stage});
        this.$refs.stageDialog.close();
        return;
      }
      if(!this.canExportStage())return;
      this.stageSaving=true;
      try {
        const c=document.createElement("canvas");
        c.width=this.$refs.stageCanvas.width; c.height=this.$refs.stageCanvas.height;
        paint(c,this.stage,null);
        const body=new FormData();
        body.append("image",await new Promise(resolve=>c.toBlob(resolve,"image/png")),"layout.png");
        const res=await fetch("/api/shot-visuals/images",{method:"POST",body});
        const data=await res.json();
        if(!res.ok || !data.ref) throw new Error(data.error || "构图未保存，请重试。");
        this.edit(this.slotRow(key),{mode:"existing",ref:data.ref,stage});
        this.$refs.stageDialog.close();
      } catch(e){this.stageError=e.message}
      finally{this.stageSaving=false}
    }
  };
}
