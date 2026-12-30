/* Author-facing selections only. Production consumes the confirmed document. */
function scriptApplication() {
  // Only resume navigation within this tab. Never carry over form edits or submit a job.
  const lastPage = "h3:production-page:v1";
  function rememberPage(query) {
    try {
      if (query) sessionStorage.setItem(lastPage, query.toString());
      else sessionStorage.removeItem(lastPage);
    } catch { /* The result URL still works without storage. */ }
  }
  return {
    ...stageLayout(),
    names: [], name: "", title: "方案 1", data: null, changes: {}, times: {}, samples: {},
    busy: false, notice: "", error: "", timer: null, polling: null, batch: false, audit: [], auditBindings: [],
    identityPreview:null, identityTimer:null, identityError:"",
    checkedPlan:null, checkTimer:null, imageReviews:{}, reviewingImage:"",
    visualSource(task){
      const b=this.auditBindings.find(b=>b.kind===task.kind && b.asset_id===task.asset_id);
      if(!b?.source)return "";
      return this.preview({kind:task.kind,choice:b.source});
    },
    async checkImage(task){
      if(this.reviewingImage)return;
      const key=this.planKey;
      this.error="";
      this.reviewingImage=task.key;
      try {
        const row=await api.post(this.endpoint,{...this.body("check_image"),image_key:task.key});
        if(key===this.planKey)this.imageReviews[task.key]=row;
      } catch(e){if(key===this.planKey)this.error=e.message}
      finally {this.reviewingImage=""}
    },
    get planKey(){return JSON.stringify([this.identityKey,this.times,this.seeds,this.cuts,this.visualStyle,this.videoSize])},
    get preflight(){return this.checkedPlan?.key===this.planKey ? this.checkedPlan.report : null},
    get shortVisits(){
      const report = this.preflight;
      return (report?.checks || []).filter(r=>r.code==="frame_range" && report.short_visits?.includes(r.act));
    },
    get productionRisks(){
      const short = this.shortVisits;
      return (this.preflight?.checks || []).filter(r=>r.code!=="entry" && !short.includes(r));
    },
    scheduleCheck(key){
      clearTimeout(this.checkTimer);
      // Only ready/skipped slots can be compiled. Polling or approval will
      // update the bindings and trigger this effect again.
      if(!this.data||this.preflight||this.blockers.length)return;
      this.checkTimer=setTimeout(async()=>{
        if(this.planKey!==key || this.busy)return;
        try {
          const r=await api.post(this.endpoint,this.body("inspect"));
          if(this.planKey===key){
            this.auditBindings=r.bindings;
            this.checkedPlan={key,report:r.preflight};
          }
        } catch { /* The explicit inspection reports incomplete selections. */ }
      },450);
    },
    identitySources:{manual:"本方案填写",vision:"识图",translation:"翻译",library:"角色库 · 从原描述提取",identity:"角色库 · 英文短描述",
      script:"剧本默认",figure:"构图定位",media:"仅用图片",image:"肖像未附文字",
      unverified:"描述待核对",free:"H3 自由生成",pending:"素材待准备"},
    sceneOpen:false, timelineOpen:false, actIndex:0, sceneIndex:0,
    presets:[], capabilities:null, checkId:0, picker:null, search:"", separate:{}, large:"",
    playback:null, playing:false, job:null, jobTimer:null, checking:false, watchId:0,
    videoTimer:null, videoAttempt:0, videoState:"", videoVersion:0,
    cuts:{}, seeds:{}, quality:"preview", visualStyle:"", videoSize:"960x544",
    get outputMemory(){
      const report=this.preflight;
      if(!report?.decode) return "";
      const [w,h]=this.videoSize.split("x").map(Number);
      const bytes=w*h*3*4*(this.quality==="standard"?4:1);
      const gib=frames=>(frames*bytes/2**30).toFixed(1);
      const peak=report.decode.largest_run_frames;
      return "整片 RGB 约 "+gib(report.delivered_frames)+" GiB，最长连续解码 "+peak+" 帧（约 "+gib(peak)+" GiB）。按 float32 估算，两者可能共用内存，未计模型和编码开销。";
    },
    get previewSize(){return this.videoSize.replace("x"," × ")},
    get finalSize(){return this.videoSize.split("x").map(n=>2*Number(n)).join(" × ")},
    transitions:{hard_cut:"硬切",video_only:"画面续接",audio_only:"声音续接",audio_video:"音画续接"},
    labels: {skipped:"已交给 H3", pending:"待准备", generating:"生成中", review:"待确认",
             ready:"已就绪", stale:"需重新确认", failed:"失败"},
    get endpoint() {
      return "/api/script-applications/" + encodeURIComponent(this.name) + "?title=" + encodeURIComponent(this.title);
    },
    get edited() {
      return this.visualStyle!==(this.data?.visual_style||"") || this.videoSize!==(this.data?.video_size||"960x544") ||
        JSON.stringify(this.imageReviews)!==JSON.stringify(this.data?.image_reviews || {}) ||
        !!Object.keys(this.changes).length || ["times","cuts","seeds"].some(k =>
        JSON.stringify(this[k]) !== JSON.stringify(this.data?.[k] || {}));
    },
    get cut() { return this.cuts[this.act?.id] || {transition:"hard_cut"}; },
    get usesVideo() { return ["video_only","audio_video"].includes(this.cut.transition); },
    get recommendation() { return this.data?.recommendations?.[this.act?.id]; },
    actNumber(id){return this.data.acts.findIndex(a=>a.id===id)+1},
    sourceNote(cut){
      return cut?.continue_from?" · 接第 "+this.actNumber(cut.continue_from)+" 幕":"";
    },
    get returns(){
      // Only suggest a return across a subjective insert. A repeated location
      // alone might be a different day or a deliberate change of camera.
      const options=[];
      let last=-1;
      for(const [i,a] of this.data.acts.entries()){
        if(this.actScene(a)?.kind==="fantasy")continue;
        const before=this.data.acts[last], cut=this.cuts[a.id];
        if(before && last<i-1 && before.scene_id===a.scene_id && (!cut || cut.continue_from===before.id)
           && a.present.length && a.present.length===before.present.length && a.present.every(id=>before.present.includes(id))
           && this.netFrames(before)>=5){
          options.push({index:i,source:before.id,active:!!cut,name:this.actScene(a).name});
        }
        last=i;
      }
      return options;
    },
    setCut(mode,index=this.actIndex,source=undefined){
      if(!index)return;
      const key=this.data.acts[index].id;
      if(mode==="hard_cut") delete this.cuts[key];
      else {
        const from=mode==="audio_only"?null:(source??this.cuts[key]?.continue_from);
        this.cuts[key]={transition:mode,context_length:mode==="video_only"?22:39};
        this.setSource(index,from);
      }
      this.audit=[];
    },
    setSource(index,id){
      const cut=this.cuts[this.data.acts[index].id], prior=this.data.acts[index-1];
      if(id && id!==prior.id)cut.continue_from=id;
      else delete cut.continue_from;
      const available=this.netFrames(this.data.acts.find(a=>a.id===id)||prior);
      while(cut.context_length>5 && cut.context_length>available)cut.context_length-=17;
      this.audit=[];
    },
    setDrift(mode) {
      const cut=this.cuts[this.act.id];
      cut.drift_control=mode;
      if(mode.includes("anchor"))cut.anchor_strength=0.25;
      else delete cut.anchor_strength;
      this.audit=[];
    },
    get rerunRange(){
      if(!this.act)return "";
      const acts=this.data.acts, changed=new Set([this.act.id]), numbers=[this.actIndex+1];
      for(let i=this.actIndex+1;i<acts.length;i++){
        const cut=this.cuts[acts[i].id];
        if(cut && changed.has(cut.continue_from||acts[i-1].id)){
          changed.add(acts[i].id);
          numbers.push(i+1);
        }
      }
      if(numbers.length===1)return "仅第 "+numbers[0]+" 幕";
      const end=numbers.at(-1);
      return "第 "+(end-numbers[0]+1===numbers.length?numbers[0]+" 至 "+end:numbers.join("、"))+" 幕";
    },
    reroll(){
      const key=this.act.id;
      if(this.seeds[key]!==this.data.seeds?.[key]){
        if(this.data.seeds?.[key]===undefined)delete this.seeds[key];
        else this.seeds[key]=this.data.seeds[key];
      }else{
        this.seeds[key]=crypto.getRandomValues(new Uint32Array(1))[0];
      }
      this.audit=[];
    },
    pictureWarning(choice) {
      const basis=choice.picture_basis;
      if(!basis || !choice.ref && !choice.name)return "";
      const changes=[];
      const look=this.visualStyle || this.data.original_look || "";
      if(basis.look!==look)changes.push("画风 "+(basis.look||"随剧本")+" → "+(look||"随剧本"));
      if(basis.size && basis.size!==this.videoSize)changes.push("尺寸 "+basis.size+" → "+this.videoSize);
      return changes.join("，");
    },
    get pictureNotices(){
      return this.rows.filter(r=>r.pictureWarning);
    },
    get rows() {
      if (!this.data) return [];
      const slots = this.data.slots.concat((this.data.overrides||[]).filter(o=>!this.data.slots.some(s=>s.slot_id===o.slot_id)));
      return slots.map((s,i) => {
        const key = s.slot_id;
        const local = !!s.shot_id && ["voice","composition"].includes(s.kind);
        const choice = this.changes[key] || this.data.choices[key] || {mode:local?"inherit":"h3"};
        const binding = this.data.bindings.find(b=>b.slot_id===key);
        const previous=this.data.choices[key];
        const same=previous && choice.mode===previous.mode && choice.ref===previous.ref && choice.name===previous.name;
        const pictureWarning=same ? this.pictureWarning(previous) : "";
        let status = this.changes[key] ? (["inherit","h3","stage"].includes(choice.mode) ? "skipped" : choice.mode==="text" ?
          (choice.description_en?.trim() || /^[A-Za-z]/.test(choice.description||"") ? "ready":"pending") : choice.name||choice.ref?"ready":"pending") : binding?.status || "skipped";
        if(pictureWarning && s.kind!=="portrait" && (choice.stage || ["auto","interactive"].includes(choice.mode)) &&
           ["ready","review"].includes(status)) status="stale";
        const asset=this.samples[(s.role_id?"character/":"scene/")+choice.name];
        const pending = choice.name && choice.media_only!=="yes" && !choice.description && !choice.description_en &&
          (s.kind==="voice" ? asset?.voicePending : asset?.imagePending);
        return {...s, choice, status, local, pictureWarning, unverified:this.changes[key] ? !!pending : binding?.unverified,
          detail:this.changes[key] ? (pending?(s.kind==="voice"?"音色描述待核对，本次仅用声样。":"图片描述待核对，本次仅用图片。"):"") : binding?.error||binding?.profile_note,
          options:s.role_id ? this.data.characters : this.data.environments,
          canGenerate:this.data.presets.includes(s.kind) || this.presets.includes(s.kind),
          highlight:s.strong || !["skipped","ready"].includes(status) || !!this.changes[key]};
      });
    },
    cardsFor(rows, combined=false) {
      const groups = new Map();
      for (const row of rows) {
        const key = combined ? "role:" + row.role_id : row.slot_id;
        if (!groups.has(key)) groups.set(key, []);
        groups.get(key).push(row);
      }
      return [...groups].map(([slot_id, parts]) => {
        const first = parts[0];
        const role = combined && first.role_id;
        const choice = first.choice;
        const mixed = parts.some(p => p.choice.mode !== choice.mode ||
          (choice.mode === "existing" && (p.choice.name || "") !== (choice.name || "")));
        const attempts = parts.map(p => p.status);
        const status = ["generating","failed","pending","stale","review","ready","skipped"]
          .find(s => attempts.includes(s));
        const needed = parts.map(p => this.partName(p)).join("和");
        const unavailable = parts.map(p=>this.workflowIssue(p)).filter(Boolean);
        return {
          ...first, slot_id, parts, status,
          label: role ? this.roleName(role) : first.label,
          choice: mixed ? {mode:"legacy"} : choice, role,
          strong: parts.some(p => p.strong),
          highlight: !!role || parts.some(p => p.highlight || p.choice.mode !== "h3"),
          acts: [...new Set(parts.flatMap(p => p.acts))].sort((a,b) => a-b),
          reason: role ? (parts.length === 2 ? "形象与音色" :
            first.kind === "voice" ? "仅画外发声" : "仅形象") : first.reason,
          missing: unavailable.map(v=>v.issue).join("。"), workflow:unavailable.find(v=>v.flow)?.flow, needed,
          canApprove: parts.some(p => ["review","stale"].includes(p.status)) &&
            parts.every(p => p.choice.ref && ["review","stale","ready"].includes(p.status)),
        };
      });
    },
    get actors() {return this.cardsFor(this.rows.filter(s=>s.role_id && !s.shot_id),true)},
    get portraitSuggestions() {
      // A voice may span more acts than the actor appears in. Pick only the portrait.
      return this.cardsFor(this.rows.filter(row => row.kind==="portrait" && !row.shot_id &&
        row.acts.length>1 && ["h3","text"].includes(row.choice.mode)));
    },
    get scene() {return this.data?.scenes[this.sceneIndex]},
    get act() {return this.data?.acts[this.actIndex]},
    get sceneCards() {return this.cardsFor(this.rows.filter(s=>s.scene_id===this.scene?.id && !s.shot_id))},
    get actCards() {
      const shots=this.act.shot_ids;
      return this.cardsFor(this.rows.filter(s=>s.shot_id && s.acts.includes(this.actIndex+1) &&
        (s.local || (s.kind==="first_frame" ? s.shot_id===shots[0] : s.shot_id===shots.at(-1)))));
    },
    slotRow(id) {return this.rows.find(s=>s.slot_id===id)},
    get events() {
      const byId = new Map(this.data.script.shots.flatMap(s=>s.events).map(e=>[e.id,e]));
      return this.act.event_ids.map(k=>byId.get(k));
    },
    beatLabel(ev) {
      const {event_beats:map={}, sustained_actions:spans={}, beat_pauses:pauses={}, thought_staging:stages={}} = this.data.script;
      const id=map[ev.id];
      if (!id) return "";
      const keys=this.events.map(e=>map[e.id]||e.id);
      const numbers=[...new Set(keys)];
      const end=map[spans[ev.id]];
      let label="第 "+(numbers.indexOf(id)+1)+" 拍";
      if (keys.indexOf(id)!==keys.lastIndexOf(id)||stages[ev.id]?.performance) label+=" · 同时";
      if (end) label+=numbers.includes(end) ? " · 持续至第 "+(numbers.indexOf(end)+1)+" 拍结束" : " · 跨镜持续";
      return label;
    },
    pauseAfter(ev,i) {
      const {event_beats:map={}, beat_pauses:pauses={}}=this.data.script;
      const key=map[ev.id];
      return key && map[this.events[i+1]?.id]!==key && pauses[key] ? "拍后停顿 "+pauses[key]+" 秒" : "";
    },
    get recommendations() {
      return [...this.actors,...this.cardsFor(this.rows.filter(s=>s.kind==="composition" && !s.shot_id))]
        .filter(c=>c.strong && c.parts.some(p=>p.choice.mode==="h3"));
    },
    get duration() {return this.data.acts.reduce((sum,a)=>sum+this.netFrames(a)/24,0)},
    netFrames(a) {
      const context=Number(this.cuts[a.id]?.context_length || 0);
      const net=Math.ceil(this.seconds(a)*24-1e-9);
      return net ? 5+17*Math.ceil((net+context-5)/17)-context : 0;
    },
    seconds(a) {return Number(a.needs_duration ? this.times[a.id] : a.duration_seconds)||0},
    actScene(a) {return this.data.scenes.find(s=>s.id===a.scene_id)},
    art(a) {
      const id=a.shot_ids[0], local=this.slotRow("layout:"+id);
      const layout=local?.choice.mode==="inherit"?this.layoutFor(a):local;
      for(const item of [this.slotRow("first_frame:"+id),layout,this.slotRow("scene:"+a.scene_id)]){
        if(item && this.preview(item)) return this.preview(item);
      }
      return "";
    },
    layoutFor(act) {
      const i=this.data.acts.findIndex(a=>a.id===act.id)+1;
      return this.rows.find(s=>s.kind==="composition" && s.scene_id && s.acts.includes(i));
    },
    actorVoice(id) {
      const local=this.slotRow("voice:"+id+":"+this.act.shot_ids[0]);
      return local && local.choice.mode!=="inherit" ? local : this.slotRow("voice:"+id);
    },
    get profileGaps() {
      return (this.data?.profile_gaps||[]).filter(g=>{
        const r=this.slotRow(g.slot_id);
        if(!r)return false;
        if(g.figure)return r.choice["figure_"+g.role_id] && !r.choice["appearance_"+g.role_id] &&
          this.slotRow("portrait:"+g.role_id)?.choice.mode==="h3";
        return r.choice.mode==="h3";
      });
    },
    fillProfile(gap) {
      const row=this.slotRow(gap.slot_id);
      if(!row)return;
      const root=this.$root;
      this.reveal(row);this.expanded=true;
      if(row.local)this.actIndex=gap.acts[0]-1;
      else if(gap.figure)this.sceneIndex=this.data.scenes.findIndex(s=>s.id===row.scene_id);
      else this.separate[gap.role_id]=true;
      if(!gap.figure)this.edit(row,{mode:"text"});
      this.$nextTick(()=>{
        const fields=[...root.querySelectorAll("[data-profile]")];
        const target=fields.find(el=>el.dataset.profile===gap.slot_id+(gap.figure?":"+gap.role_id:""));
        if(target){target.closest("details").open=true;target.scrollIntoView({block:"center"});target.focus()}
      });
    },

    recommend() {
      let count=0;
      for(const c of this.recommendations) for(const p of c.parts) {
        if(p.canGenerate && p.choice.mode==="h3" && !this.changes[p.slot_id] && !this.data.choices[p.slot_id] && !this.workflowIssue(p)) {
          this.edit(p,{mode:"auto"}); count++;
        }
      }
      this.sceneOpen=true;
      this.notice=count ? "已选 "+count+" 项，点击「准备素材」后才会生成。" : "没有可自动准备的未选项，可从素材库挑选或上传。";
    },
    get unfinished() {
      return this.rows.filter(r=>["pending","failed"].includes(r.status));
    },
    skipUnfinished() {
      for(const row of this.unfinished) this.edit(row,{mode:row.local?"inherit":"h3"});
      this.notice="已跳过未完成项，保留已准备的素材。";
    },
    chooseAct(i) {this.stopPlayback();this.actIndex=i;this.timelineOpen=true},
    locateAct(i, eventId="") {
      if(!this.data?.acts[i])return;
      if(this.view==="result"){
        this.quality=this.job?.params?.quality||this.quality;
        this.settings();
      }
      this.chooseAct(i);
      this.$nextTick(()=>{
        const event=eventId && Array.from(this.$root.querySelectorAll(".ap-events li")).find(li=>li.dataset.event===eventId);
        if(event){
          event.scrollIntoView({block:"center"});
          event.animate([{backgroundColor:"var(--accent, #69b950)"},{backgroundColor:"transparent"}],1500);
        } else this.$refs.timeline?.scrollIntoView({block:"start"});
      });
    },
    shotAct(shot) {
      const id=this.data.script.shots[shot-1]?.id;
      return this.data.acts.findIndex(a=>a.shot_ids.includes(id));
    },
    marks:[], marking:null, markError:"",
    get matchesJob(){return this.job?.status==="success" && this.matchesVersion(this.job.params)},
    matchesVersion(p){
      return !!p?.plan_sha256 && !!this.data?.preflight && !this.edited &&
        (!p.board_hash||p.board_hash===this.data.board_hash) && p.plan_sha256===this.data.preflight.plan_sha256 &&
        p.application_revision===this.data.revision && p.input_hash===this.data.input_hash;
    },
    get markKey(){return "mie-h3:marks:"+this.job?.job_id},
    actAtTime(time,frames){
      let end=0;
      const index=frames.findIndex(a=>Math.floor(time*24)<(end+=a.frames));
      return index<0 ? frames.length-1 : index;
    },
    markFrame() {
      const video=this.$refs.resultVideo;
      if(!video || !this.matchesJob)return;
      video.pause();
      const frames=this.job.params.preflight?.acts || this.data.preflight.acts;
      const time=video.currentTime;
      const act=this.actAtTime(time,frames);
      if(!this.data.acts[act])return;
      this.marking={time,act,kind:"动作与节奏",event:"",note:""};
    },
    get markEvents(){
      const ids=this.data?.acts[this.marking?.act]?.event_ids || [];
      return this.data.script.shots.flatMap(s=>s.events).filter(e=>ids.includes(e.id));
    },
    storeMarks(next){
      try {
        localStorage.setItem(this.markKey,JSON.stringify(next));
        this.marks=next;this.marking=null;this.markError="";
      } catch {this.markError="浏览器无法保存标记，请检查本机存储空间。"}
    },
    saveMark(){
      if(!this.matchesJob || !this.marking)return;
      const event=this.markEvents.find(e=>e.id===this.marking.event);
      const label=event ? (this.data.script.action_participants?.[event.id]||[event.character]).map(id=>this.roleName(id)).join("、")+" · "+event.text : "";
      this.storeMarks([...this.marks,{...this.marking,label}].sort((a,b)=>a.time-b.time));
    },
    replayMark(mark){
      const video=this.$refs.resultVideo;
      if(video){video.pause();video.currentTime=mark.time}
    },
    stopPlayback() {clearTimeout(this.playback);this.playing=false},
    play() {
      if(this.playing){this.stopPlayback();return}
      this.playing=true;this.actIndex=0;
      const next=()=>{this.playback=setTimeout(()=>{
        if(this.actIndex+1===this.data.acts.length){this.stopPlayback();return}
        this.actIndex++;next();
      },1000*this.netFrames(this.act)/24)};
      next();
    },
    openPicker(card) {
      this.picker=card;this.search="";
      for(const n of card.options) this.loadSample(card.parts[0],n);
      this.$refs.gallery.showModal();
    },
    pick(name) {
      const voice=this.voicePart(this.picker);
      const keep=this.picker.role && voice && this.picker.parts.length>1 &&
        (this.picker.choice.mode==="legacy"||this.separate[this.picker.role]) && voice.choice.mode!=="h3" &&
        confirm("已单独选择声音。确定保留原声音？取消将使用新演员的声音。");
      for(const part of this.picker.parts)if(!keep||part.slot_id!==voice.slot_id)this.edit(part,{mode:"existing",name});
      if(this.picker.role) this.separate[this.picker.role]=false;
      this.$refs.gallery.close();
    },
    partName(row) {
      return row.kind === "voice" ? "音色" : row.kind === "portrait" ? "形象" : row.label;
    },
    editCard(card, patch) {
      for (const part of card.parts) this.edit(part, patch);
    },
    profile(row,key) {
      const entry=this.samples[(row.role_id?"character/":"scene/")+row.choice.name];
      if(row.choice[key]!==undefined)return row.choice[key];
      if(key==="description")return (row.kind==="voice"?entry?.voice:entry?.description)||"";
      if(key==="ambience_en")return entry?.ambience||"";
      if(row.kind==="scene" && key==="description_en" && entry?.environment && !entry.imagePending && row.choice.description===undefined)return entry.environment;
      const b=this.data.bindings.find(b=>b.slot_id===row.slot_id);
      if(key==="description_en" && b?.source?.name && b.source.name===row.choice.name && row.choice.description===undefined)
        return b.identity_en||b.timbre_en||b.environment_en||"";
      return "";
    },
    describePart(row,patch) {
      const c=this.slotRow(row.slot_id).choice, next={};
      for(const k of Object.keys(c))if(typeof c[k]==="string" && !["error","profile_media","figure_media"].includes(k))next[k]=c[k];
      this.edit(row,{...next,...patch});
    },
    setIdea:null,
    designKey(row) {
      return JSON.stringify([this.endpoint,this.data?.board_hash,row.slot_id,this.visualStyle,
        row.choice.mode,row.choice.prompt||"",row.choice.base_ref||""]);
    },
    async suggestSet(row) {
      const key=this.designKey(row);
      this.setIdea={key,pending:true};
      const current=this.setIdea;
      try {
        const result=await api.post(this.endpoint,{action:"scene_design",slot_id:row.slot_id,
          board_hash:this.data.board_hash,prompt:row.choice.prompt||"",visual_style:this.visualStyle});
        if(current===this.setIdea)this.setIdea={key,description:result.description};
      } catch(e) {
        if(current===this.setIdea)this.setIdea={key,error:e.message};
      }
    },
    addSetIdea(row) {
      const idea=this.setIdea;
      if(!idea?.description || idea.key!==this.designKey(row))return;
      this.edit(row,{prompt:[row.choice.prompt,idea.description].filter(Boolean).join("\n")});
      this.setIdea=null;
    },
    async suggestProfile(row,vision) {
      const id=row.slot_id, tag=JSON.stringify(this.slotRow(id).choice), base=this.endpoint;
      this.busy=true;
      try {
        const payload={kind:row.kind,description:this.profile(row,"description")};
        if(vision)payload.ref=(await api.post(base,this.body("reference",id))).ref;
        const reply=await api.post("/api/application-description",payload);
        if(this.endpoint!==base || JSON.stringify(this.slotRow(id)?.choice)!==tag)return;
        this.describePart(row,{description_en:reply.description_en,desc_source:vision?"vision":"translation"});
        this.notice="已填入英文草稿，请核对后再确认方案。";
      } catch(e){this.error=e.message}
      finally{this.busy=false}
    },
    figureHint(row,id) {
      return (row.opening[id]||"").split(/\b(?:facing|looking|Character)\b/i)[0].replace(/[,.\s]+$/,"");
    },
    rowForPortrait(rid) {return this.slotRow("portrait:"+rid)},
    layoutActors(row) {
      return row.depends_on.filter(key=>key.startsWith("portrait:"))
        .map(key=>this.slotRow(key)).filter(p=>p && this.preview(p));
    },
    layoutUse(row) {
      const acts=row.kind==="composition" && !row.shot_id ? row.acts.filter(n=>{
        const key="layout:"+this.data.acts[n-1].shot_ids[0];
        const local=this.changes[key]||this.data.choices[key];
        return !local || local.mode==="inherit";
      }) : row.acts;
      return acts.length ? "第 "+acts.join("、")+" 幕" : "各幕已单独设置";
    },
    layoutReview(row) {
      if(row.choice.stage && row.status!=="stale")return "手动构图用于开场站位和相对大小，人物外观沿用选角。";
      const deps=row.choice.dependencies||{};
      if(row.status==="stale"){
        if(row.pictureWarning)return "核对构图后可保留，也可按当前设置重画。";
        const changed=this.data.dependency_changes?.[row.slot_id]||[];
        return (changed.length?changed.join("、"):"参考素材")+"已变更。核对后可确认沿用，或按当前选角重新生成。";
      }
      if(!this.changes[row.slot_id] && row.depends_on.some(k=>this.changes[k]))
        return "参考选择有改动，保存后请核对构图。";
      if(row.choice.mode==="existing" || !Object.keys(deps).length)
        return "已有构图可能来自其他选角，请逐一核对人物、衣着与站位。";
      return "请对照本次选角，核对衣着、相对大小与站位。";
    },
    layoutInput(row, patch={}) {
      const current=this.slotRow(row.slot_id).choice;
      const next={mode:"interactive",prompt:current.prompt||""};
      if(current.base_ref)next.base_ref=current.base_ref;
      for(const id of Object.keys(row.opening||{})){
        const key="placement_"+id;
        if(current[key])next[key]=current[key];
      }
      this.edit(row,{...next,...patch});
    },
    redraw(row) {
      // Use current upstream references and keep the old picture for comparison only.
      this.layoutInput(row,{base_ref:""});
      return this.send("generate",row.slot_id);
    },
    get missingVisuals() {
      if(!this.data)return [];
      const media=r=>r && !["h3","text","inherit","stage"].includes(r.choice.mode);
      return this.data.acts.flatMap((a,i)=>{
        const local=this.slotRow("layout:"+a.shot_ids[0]);
        if(media(local?.choice.mode==="inherit"?this.layoutFor(a):local) || media(this.slotRow("scene:"+a.scene_id))
           || a.present.some(id=>media(this.slotRow("portrait:"+id))))return [];
        return [...a.present,...a.offscreen_speakers].some(id=>{
          const v=this.slotRow("voice:"+id+":"+a.shot_ids[0]);
          return !a.silent.includes(id) && media(v && v.choice.mode!=="inherit"?v:this.slotRow("voice:"+id));
        })?[i+1]:[];
      });
    },
    async init() {
      this.$watch("quality",()=>{if(this.data)this.updateUrl()});
      this.$watch("error", value=>{if(value)this.$nextTick(()=>this.$refs.error?.scrollIntoView({block:"nearest"}))});
      this.refreshWorkflows();
      let qs = new URLSearchParams(location.search);
      const resume = !location.search;
      if(resume){
        try { qs = new URLSearchParams(sessionStorage.getItem(lastPage) || ""); } catch {}
      }
      try {
        this.names = (await api.get("/api/scripts")).names;
        if(resume && qs.has("script") && !this.names.includes(qs.get("script"))){
          rememberPage(null);
          this.notice="上次制作的剧本已不在库中，仍可从制作历史查看视频。";
          return;
        }
        if(qs.get("quality")==="standard")this.quality="standard";
        this.name = qs.get("script") || "";
        this.title = qs.get("title") || "方案 1";
        if (this.name) {
          await this.load(qs.get("job"), resume || qs.get("view")==="settings");
          if(this.data && ["suggest","fine"].includes(qs.get("mode"))) this.selectMode(qs.get("mode"));
        }
      } catch(e) { this.error = e.message; }
    },
    destroy() { this.loadId++;clearTimeout(this.checkTimer);this.polling=null;clearTimeout(this.identityTimer);clearTimeout(this.timer); this.resetJobWatch();this.stopPlayback(); },
    async load(fromHistory=null, keepSettings=false) {
      const load=++this.loadId;
      this.view="settings";this.receipt=null;this.activeJob="";this.submitting=false;this.actorOpen={};
      this.suggestions=false;this.expanded=false;this.checkedPlan=null;this.busy=false;
      clearTimeout(this.timer);
      this.polling=null;
      this.setIdea=null;
      this.resetJobWatch();this.job=null;this.stopPlayback();this.actIndex=0;this.sceneIndex=0;
      this.sceneOpen=this.timelineOpen=false;this.separate={};
      this.batch = false;
      this.data = null;
      this.error = this.notice = "";
      this.changes = {};
      this.times = {};
      if (!this.name) {
        rememberPage(null);
        history.replaceState(null,"","/apply");
        return;
      }
      this.busy = true;
      try {
        const fresh=await api.get(this.endpoint);
        if(load!==this.loadId)return;
        this.adopt(fresh);
        if(this.data.acts.some(a=>a.needs_duration && !this.seconds(a))) this.timelineOpen=true;
        let last;
        try{
          last=localStorage.getItem(this.endpoint)||sessionStorage.getItem(this.endpoint);
          this.receipt=JSON.parse(localStorage.getItem("h3:receipt:"+this.endpoint)||"null");
        }catch{}
        if(fresh.pending_request_id && fresh.pending_request_id!==this.receipt?.request_id)
          this.stash({request_id:fresh.pending_request_id});
        if(this.receipt && !fromHistory)await this.reconcile();
        else if(fromHistory||last){
          this.activeJob=fromHistory||last;
          if(fromHistory)this.view="result";
          this.checking=true;
          this.watch(this.activeJob,this.endpoint,false,!fromHistory,keepSettings);
        }
        this.updateUrl();
      } catch(e) { if(load===this.loadId)this.error = e.message; }
      finally { if(load===this.loadId)this.busy = false; }
    },
    adopt(data, keepEdits=false) {
      clearTimeout(this.identityTimer);
      this.identityPreview=null; this.identityError="";
      if(this.data && this.data.input_hash!==data.input_hash)this.samples={};
      this.audit = keepEdits ? [] : data.audit||[];
      this.auditBindings = data.bindings;
      this.data = data;
      clearTimeout(this.timer);
      if (data.bindings.some(b => b.status === "generating")) this.schedulePoll();
      for (const s of data.slots) {
        const choice = (keepEdits && this.changes[s.slot_id]) || data.choices[s.slot_id];
        this.loadSample(s, choice?.name);
      }
      if(keepEdits) return;
      this.visualStyle=data.visual_style||"";
      this.videoSize=data.video_size||"960x544";
      this.changes = {};
      this.times = {...data.times};
      this.cuts=JSON.parse(JSON.stringify(data.cuts||{}));
      this.seeds={...data.seeds};
      for (const act of data.acts) {
        if (act.needs_duration && act.duration_seconds != null) this.times[act.id] = act.duration_seconds;
      }
      this.checkedPlan={key:this.planKey,report:data.preflight};
      this.imageReviews={...data.image_reviews};
    },
    schedulePoll() {
      this.timer=setTimeout(async()=>{
        if(this.busy){this.schedulePoll();return}
        // Poll the saved plan only. The user can edit a different slot while we wait.
        const {board_hash,revision}=this.data;
        const pending=api.post(this.endpoint,{action:"poll",board_hash,revision});
        this.polling=pending;
        try {
          const data=await pending;
          if(this.polling!==pending)return;
          if(data.revision===revision && data.input_hash===this.data.input_hash &&
             data.bindings.some(b=>b.status==="generating")){
            this.schedulePoll();
            return;
          }
          const dirty=this.edited;
          this.adopt(data,dirty);
          if(dirty)this.batch=false;
          if(!this.busy)this.afterUpdate(data,dirty);
        } catch(e){
          if(this.polling===pending){this.error=e.message;this.batch=false}
        } finally {
          if(this.polling===pending)this.polling=null;
        }
      },2500);
    },
    switchTo(name, title) {
      if (this.edited && !confirm("还有未保存的更改，确定切换？")) return false;
      this.name = name;
      this.quality="preview";
      this.title = title;
      this.load();
      return true;
    },
    newPlan() {
      const title = prompt("新方案名称")?.trim();
      if (title && !this.data.titles.includes(title)) this.switchTo(this.name, title);
      else if (title) this.error = "方案名已存在，请直接切换。";
    },
    edit(row, patch) {
      this.audit = [];
      if (patch.name) this.loadSample(row, patch.name);
      const base = patch.mode ? {} : {mode:row.choice.mode};
      if(!patch.mode && row.choice.base_ref)base.base_ref=row.choice.base_ref;
      this.changes[row.slot_id] = {...base,...patch};
      this.identityPreview=null; this.identityError="";
      clearTimeout(this.identityTimer);
      if(this.$refs.identities?.open)this.identityTimer=setTimeout(()=>this.reviewIdentities(),250);
      this.error = this.notice = "";
      this.batch = false;
    },
    async refreshWorkflows(){
      const id=this.checkId=(this.checkId||0)+1;
      try {
        const data=await api.get("/api/application-presets");
        if(this.checkId===id){this.presets=data.presets;this.capabilities=data}
      } catch(e) {
        if(this.checkId===id)this.capabilities={issues:{image:e.message,edit:e.message}};
      }
    },
    workflowIssue(row){
      if(this.data.presets.includes(row.kind))return null;
      if(row.kind==="voice")return row.canGenerate?null:{issue:"未配置音色生成，可选择已有声样或改用文字音色"};
      const count=this.pictureSources(row).length+(row.choice.base_ref?1:0);
      const flow=count?"edit":"image";
      const c=this.capabilities;
      if(c?.issues?.[flow])return {flow,issue:c.issues[flow]};
      if(c?.issues && count>c.reference_limit)return {flow,issue:"已选 "+count+" 张图，最多支持 "+c.reference_limit+" 张。"};
      return row.canGenerate?null:{flow,issue:c?"尚未配置图像工作流":"正在检查图像工作流…"};
    },
    hasImageEditor(row) {
      return row.kind!=="voice" && !this.data.presets.includes(row.kind) && this.capabilities?.reference_limit>0;
    },
    sourceRows(row) {
      let deps=row.depends_on.map(id=>this.slotRow(id));
      if(["first_frame","last_frame"].includes(row.kind)){
        const local=this.slotRow("layout:"+this.act.shot_ids[0]);
        const layout=local && local.choice.mode!=="inherit" ? local : this.layoutFor(this.act);
        const actors=(row.frame_cast||[]).filter(id=>layout.status==="skipped" || !(id in layout.opening));
        deps=layout.status==="skipped" ? layout.depends_on.filter(id=>id.startsWith("scene:")).map(id=>this.slotRow(id)) : [layout];
        deps.push(...actors.map(id=>this.slotRow("portrait:"+id)));
      }
      return deps.filter(Boolean);
    },
    pictureSources(row) {
      return this.sourceRows(row).filter(r=>r.status==="ready" && r.choice.mode!=="text").map(r=>r.label);
    },
    sourceStatus(row){
      if(row.status==="ready")return row.choice.mode==="text"?"仅文字":"已引用";
      return row.status==="skipped"?"未选图":this.labels[row.status]||"待准备";
    },
    setReference(row,ref,prompt="") {
      if(row.role_id)this.separate[row.role_id]=true;
      if(row.kind==="composition")return this.layoutInput(row,{prompt,base_ref:ref});
      this.edit(row,{mode:"interactive",prompt,base_ref:ref});
    },
    async usePicture(row) {
      this.busy=true;
      try {
        const data=await api.post(this.endpoint,this.body("reference",row.slot_id));
        this.setReference(row,data.ref);
      } catch(e) {this.error=e.message}
      finally {this.busy=false}
    },
    async upload(row, input, asReference=false) {
      if (!input.files[0]) return;
      const audio = row.kind === "voice";
      const body = new FormData();
      body.append(audio ? "audio" : "image", input.files[0]);
      this.busy = true;
      try {
        const res = await fetch(audio ? "/api/application-audio" : "/api/shot-visuals/images", {method:"POST",body});
        const data = await res.json();
        if (!res.ok) throw new Error(data.error);
        if(asReference)this.setReference(row,data.ref,row.choice.prompt||"");
        else this.edit(row, {mode:"existing",ref:data.ref});
      } catch(e) { this.error = e.message; }
      finally { this.busy = false; input.value = ""; }
    },
    async loadSample(row, name) {
      if (!name) return;
      const kind = row.role_id ? "character" : "scene";
      const key = kind + "/" + name;
      if (this.samples[key]) return;
      this.samples[key] = {};
      try {
        const asset = await api.get("/api/assets/"+kind+"/"+encodeURIComponent(name));
        this.samples[key] = {image:asset.image, audio:asset.audios?.[0]?.url, loaded:true,
          description:asset.description_pending?"":asset.description,voice:asset.voice_description_pending?"":asset.voice,
          imagePending:asset.description_pending,environment:asset.environment_en,
          voicePending:asset.voice_description_pending,ambience:asset.ambience};
      } catch(e) { this.error = e.message; delete this.samples[key]; }
    },
    preview(row) {
      if (row.choice.name) {
        const sample = this.samples[(row.role_id?"character/":"scene/")+row.choice.name];
        return (row.kind==="voice" ? sample?.audio : sample?.image) || "";
      }
      if (!row.choice.ref) return "";
      return (row.kind === "voice" ? "/api/application-audio/" : "/api/shot-visuals/images/") +
             encodeURIComponent(row.choice.ref.split("/").pop());
    },
    roleName(id) {
      return this.data.script.roles.find(r => r.id === id)?.name || id;
    },
    mediaName(kind, id) {
      const b = this.auditBindings.find(b => b.asset_id === id && (b.kind === "voice") === (kind === "voices"));
      return b?.source?.name || this.slotRow(b?.slot_id)?.label || "本幕参考";
    },
    materialList(part,i,kind) {
      const labels=part.references[kind].map(id=>this.mediaName(kind,id));
      for (const item of this.auditBindings) {
        if(item.mode!=="text")continue;
        if(kind==="pictures" && item.kind==="scene" && item.scene_id===part.scene_id)
          labels.push("文字布景");
        if(kind==="pictures" && item.kind==="portrait" && this.data.acts[i].present.includes(item.role_id))
          labels.push(this.roleName(item.role_id)+"（文字形象）");
        if(kind==="voices" && item.kind==="voice" && part.lines.some(l=>l.role_id===item.role_id)){
          const local=this.slotRow("voice:"+item.role_id+":"+part.id);
          const target=local && local.choice.mode!=="inherit" ? local.slot_id : "voice:"+item.role_id;
          if(target===item.slot_id)labels.push(this.roleName(item.role_id)+"（文字音色）");
        }
      }
      return labels.join("、") || "自由生成";
    },
    get identityKey(){return JSON.stringify([this.endpoint,this.data?.revision,this.data?.input_hash,this.changes])},
    get identityRows(){
      if(this.identityPreview?.key===this.identityKey)return this.identityPreview.identities;
      return Object.keys(this.changes).length ? [] : this.data?.identities||[];
    },
    async reviewIdentities(){
      if(!this.data || !Object.keys(this.changes).length)return;
      const key=this.identityKey;
      try {
        const result=await api.post(this.endpoint,this.body("identities"));
        if(this.identityKey===key){this.identityPreview={...result,key};this.identityError=""}
      } catch(e){if(this.identityKey===key)this.identityError=e.message}
    },
    async inspect() {
      this.busy = true;
      this.error = "";
      this.audit = [];
      try {
        const key=this.identityKey, planKey=this.planKey;
        const result = await api.post(this.endpoint,this.body("inspect"));
        if(this.planKey!==planKey)return;
        this.checkedPlan={key:planKey,report:result.preflight};
        this.identityPreview={identities:result.identities,input_hash:result.input_hash,key};
        this.auditBindings = result.bindings;
        this.audit = result.audit;
        this.$nextTick(()=>this.$refs.audit?.scrollIntoView({block:"nearest"}));
      } catch(e) { this.error = e.message; }
      finally { this.busy = false; }
    },
    body(action,slot_id) {
      return {board_hash:this.data.board_hash, revision:this.data.revision, changes:this.changes,
        ...(["confirm","approve"].includes(action)?{expected_input_hash:this.data.input_hash,expected_slot_hashes:this.data.slot_hashes,
          reviewed_input_hash:this.identityPreview?.key===this.identityKey?this.identityPreview.input_hash:undefined}:{}),
        visual_style:this.visualStyle,video_size:this.videoSize,
        times:this.times,cuts:this.cuts,seeds:this.seeds,action,slot_id,image_reviews:this.imageReviews};
    },
    async send(action, slot_id) {
      const load=this.loadId;
      this.error = this.notice = "";
      this.busy = true;
      if (action === "generate") this.batch = !slot_id;
      try {
        // Collecting a finished image advances the saved revision.
        if(this.polling)await this.polling;
        if(load!==this.loadId)return;
        const body=this.body(action,slot_id);
        if(action==="confirm"){
          if(!this.preflight){
            const key=this.planKey;
            const result=await api.post(this.endpoint,{...body,action:"inspect"});
            if(this.planKey!==key)return;
            this.auditBindings=result.bindings;
            this.checkedPlan={key,report:result.preflight};
            const warnings=report=>(report?.checks||[]).filter(r=>r.code!=="entry");
            const latest=warnings(result.preflight);
            if(latest.length && JSON.stringify(latest)!==JSON.stringify(warnings(this.data.preflight))){
              this.notice="请核对最新的制作提醒，再确认继续。";
              this.$nextTick(()=>this.$refs.audit?.scrollIntoView({block:"nearest"}));
              return;
            }
          }
          body.reviewed_plan=this.preflight.review_id;
        }
        let data;
        try {
          data=await api.post(this.endpoint,body);
          if(!data?.bindings)throw new Error("没有收到完整的方案。");
        } catch(e) {
          if(action!=="confirm" || (e.status && e.status<500) || load!==this.loadId)throw e;
          // A lost save reply must never start a render or pick another seed.
          const saved=await api.get(this.endpoint).catch(()=>null);
          if(load!==this.loadId)return;
          if(saved?.confirmed && saved.board_hash===body.board_hash &&
             saved.revision!==body.revision && saved.preflight?.plan_sha256===this.preflight?.plan_sha256 &&
             saved.input_hash===(body.reviewed_input_hash||body.expected_input_hash)){
            this.adopt(saved);
            this.notice="已找回保存的方案，尚未提交制作任务。请核对后继续。";
            return;
          }
          throw new Error("未能确认方案是否已保存。没有提交制作任务，请刷新核对方案。");
        }
        if(load!==this.loadId)return;
        this.adopt(data);
        return await this.afterUpdate(data);
      } catch(e) { if(load===this.loadId){this.error = e.message;this.batch=false} }
      finally { if(load===this.loadId)this.busy = false; }
    },
    afterUpdate(data,dirty=false) {
      const active=data.bindings.filter(b=>b.status==="generating").length;
      this.notice = active ? "正在准备 "+active+" 项素材…" : dirty ? "素材状态已更新，当前改动尚未保存。" :
        data.confirmed ? "方案已确认" : "方案已保存";
      if (this.batch && !active) {
        const ready = new Set(data.bindings.filter(b => ["skipped","ready"].includes(b.status)).map(b => b.slot_id));
        if (this.rows.some(s => s.status === "pending" && s.choice.mode === "auto" &&
            s.depends_on.every(dep => ready.has(dep)))) return this.send("generate");
        this.batch = false;
      }
      return data;
    },
    get running() {return ["queued","running"].includes(this.job?.status)},
    cancelState:"", cancelError:"",
    get sourcePreview(){
      const p=this.job?.params;
      const id=p?.preview_job;
      return p?.quality==="standard" && typeof id==="string" && id.trim() && id!==this.job.job_id ? id : "";
    },
    get jobStatus(){
      if(!this.job)return "";
      if(this.checking)return "正在重新连接…";
      if(this.cancelState==="cancelled")return this.sourcePreview?"已取消放大":"已取消制作";
      if(this.cancelState)return "正在取消…";
      if(this.job.missing_since && this.running)return "正在核对任务结果…";
      const standard=this.job.params?.quality==="standard";
      return {
        queued:"已排队", running:this.sourcePreview?"正在放大":standard?"正在制作成片":"正在渲染一采",
        success:standard?"成片完成":"一采完成", interrupted:"已中断", error:"制作失败",
      }[this.job.status]||"";
    },
    get canCancelJob(){
      const id=this.job?.job_id;
      return this.running && typeof id==="string" && !!id.trim() && id===this.activeJob && this.belongs(this.job);
    },
    async cancelJob(){
      if(!this.canCancelJob || this.cancelState || this.busy || this.submitting)return;
      const id=this.activeJob, key=this.endpoint, load=this.loadId;
      const prompt=this.sourcePreview ? "确定取消本次放大吗？原预览视频和一采存档会保留。" : "确定取消本次制作吗？已保存的方案会保留。";
      if(!confirm(prompt))return;
      this.cancelState="sending";
      this.cancelError="";
      const current=()=>load===this.loadId && key===this.endpoint && id===this.activeJob && this.canCancelJob;
      try{
        // Always target this attempt. An omitted id would select a server-wide active job.
        const reply=await api.post("/api/render/interrupt",{job_id:id});
        if(!current())return;
        if(!reply.ok || reply.job_id!==id)throw new Error("未收到当前任务的取消回执");
        this.cancelState="waiting";
      }catch(e){
        if(!current())return;
        this.cancelState="";
        this.cancelError=e.status ? e.message : "未能确认取消结果，请检查连接后重试。";
      }
      // A running interrupt is only a request. Let the status poll settle completion races.
      this.watch(id,key);
    },
    get canRefine(){
      return this.matchesJob && this.job.params?.quality==="preview" &&
        !!(this.job.params.first_take || this.job.texts?.["53"]);
    },
    get canRerun(){
      const p=this.job?.params;
      if(this.job?.status!=="success" || !this.data?.preflight || this.edited ||
         this.capabilities?.old_segments || !["preview","standard"].includes(p?.quality))return false;
      // A library edit invalidates take reuse, but a fresh run can use the new inputs.
      return this.matchesJob || ((!p.board_hash||p.board_hash===this.data.board_hash) && !!p.input_hash && p.input_hash!==this.data.input_hash &&
        p.application_revision===this.data.revision);
    },
    view:"settings", actorOpen:{}, suggestions:false, expanded:false, loadId:0,
    submitting:false, receipt:null, updatedAt:"", activeJob:"", leaving:false,
    openAdvanced() {
      this.expanded=true;
      this.sceneOpen=this.timelineOpen=true;
      for(const actor of this.actors)this.actorOpen[actor.role]=true;
    },
    selectMode(mode) {
      if(mode==="fine")this.openAdvanced();
      this.suggestions=mode==="suggest";
    },
    updateUrl() {
      if(!this.name || !this.data)return;
      const query=new URLSearchParams({script:this.name,title:this.title,quality:this.quality});
      if(this.view==="result" && this.activeJob){
        query.set("job",this.activeJob);
        if(this.job?.params?.quality)query.set("quality",this.job.params.quality);
      }
      history.replaceState(null,"","/apply?"+query);
      if(this.view==="settings" || this.job?.job_id===this.activeJob)rememberPage(query);
    },
    settings(){
      this.$refs.resultVideo?.pause();
      this.view="settings";
      this.updateUrl();
    },
    showJob(){
      this.stopPlayback();
      this.view="result";
      this.updateUrl();
      this.$nextTick(()=>this.$refs.result?.scrollIntoView({block:"nearest"}));
    },
    jumpToFrame(){
      const video=this.$refs.resultVideo;
      if(!video || !this.matchesJob)return;
      this.locateAct(this.actAtTime(video.currentTime,this.data.preflight.acts));
    },
    source(part){
      if(!part)return "";
      if(part.choice.mode==="stage")return "文字站位";
      return part.choice.name || (part.choice.mode==="text"?"文字描述":part.choice.ref?"参考素材":
        this.labels[part.status]||"由 H3 生成");
    },
    voicePart(card){return card.parts.find(row=>row.kind==="voice")},
    localVoices(card){
      return this.rows.filter(r=>r.local && r.kind==="voice" && r.role_id===card.role && r.choice.mode!=="inherit");
    },
    sceneSummary(scene){
      return this.rows.filter(r=>!r.shot_id && r.scene_id===scene.id);
    },
    goScene(i){
      this.sceneIndex=i;
      this.sceneOpen=true;
    },
    chooseVoice(card){
      const part=this.voicePart(card);
      if(part)this.openPicker(this.cardsFor([part])[0]);
    },
    get blockers(){return this.rows.filter(r=>!["ready","skipped"].includes(r.status))},
    get prepareCount(){return this.rows.filter(r=>r.choice.mode==="auto" && r.status==="pending" && !this.workflowIssue(r)).length},
    get shortAct(){return this.data?.acts.findIndex(a=>!this.seconds(a))??-1},
    get actionTitle(){
      if(this.submitting)return "正在提交…";
      if(this.receipt)return "再次查询";
      if(this.checking||this.running)return "查看制作进度";
      if(this.shortAct>=0)return "补充时长";
      if(this.prepareCount)return "准备素材";
      if(this.blockers.length||this.missingVisuals.length)return "查看待处理项";
      return this.quality==="preview"?"生成预览视频":"生成标准成片";
    },
    reveal(row){
      if(!row)return;
      const root=this.$root;
      if(row.shot_id){this.expanded=true;this.chooseAct(row.acts[0]-1)}
      else if(row.role_id)this.actorOpen[row.role_id]=true;
      else {
        this.sceneIndex=Math.max(0,this.data.scenes.findIndex(s=>s.id===row.scene_id));
        this.sceneOpen=true;
      }
      this.$nextTick(()=>{
        const el=[...root.querySelectorAll("[data-slots]")].find(el=>el.dataset.slots.split("|").includes(row.slot_id));
        if(!el)return;
        el.closest("details")?.setAttribute("open","");
        el.scrollIntoView({block:"center"});
        el.querySelector("select:not(:disabled), button:not(:disabled)")?.focus({preventScroll:true});
      });
    },
    primaryAction(){
      if(this.receipt)return this.reconcile();
      if(this.running||this.checking)return this.showJob();
      if(this.shortAct>=0)return this.locateAct(this.shortAct);
      if(this.prepareCount)return this.send("generate");
      if(this.blockers.length)return this.reveal(this.blockers[0]);
      if(this.missingVisuals.length)return this.locateAct(this.missingVisuals[0]-1);
      return this.start();
    },
    stash(value){
      this.receipt=value;
      try {
        if(value)localStorage.setItem("h3:receipt:"+this.endpoint,JSON.stringify(value));
        else localStorage.removeItem("h3:receipt:"+this.endpoint);
      } catch { /* still track in this tab */ }
    },
    async forgetReceipt(){
      if(!this.receipt || this.checking || !confirm("任务可能已提交。继续制作可能重复生成，确定已核对制作历史？"))return;
      const load=this.loadId, id=this.receipt.request_id;
      this.checking=true;
      try{
        await api.del(this.endpoint.replace("?","/render/"+id+"?"));
        if(load!==this.loadId)return;
        this.stash(null);this.notice="";this.error="";this.settings();
      }catch(e){if(load===this.loadId)this.error=e.message}
      finally{if(load===this.loadId)this.checking=false}
    },
    async reconcile(){
      if(!this.receipt || this.checking)return;
      const {request_id}=this.receipt, load=this.loadId;
      this.checking=true;
      this.notice="正在核对是否已提交…";
      try{
        const record=await api.get(this.endpoint.replace("?","/render/"+request_id+"?"));
        if(load!==this.loadId)return;
        if(record.job_id && this.belongs(record) && record.params?.request_id===request_id){
          this.accept(record);return;
        }
        this.notice="暂未找到对应任务。请稍后再次查询，或查看制作历史。";
      }catch(e){
        if(load===this.loadId)this.notice="暂时无法核对任务。请稍后再次查询。";
      }finally{if(load===this.loadId && this.receipt)this.checking=false}
    },
    belongs(job){
      return job.script===this.name && job.params?.application_title===this.title;
    },
    accept(job){
      this.resetJobWatch();
      this.job=job;
      this.quality=job.params?.quality||this.receipt?.quality||this.quality;
      this.activeJob=job.job_id;
      try {localStorage.setItem(this.endpoint,job.job_id)} catch { /* local storage unavailable */ }
      this.stash(null);
      this.notice="";this.error="";
      this.showJob();
      this.watch(job.job_id,this.endpoint);
    },
    async rerunVideo(){
      if(this.busy || this.submitting || this.receipt || !this.canRerun)return;
      const old={seeds:this.seeds,quality:this.quality,audit:this.audit,data:this.data};
      const used=new Set(this.data.preflight.acts.map(a=>a.seed));
      const seeds={};
      for(const act of this.data.acts){
        let seed=crypto.getRandomValues(new Uint32Array(1))[0];
        while(used.has(seed))seed=(seed+1)>>>0;
        used.add(seed);
        seeds[act.id]=seed;
      }
      this.seeds=seeds;
      this.audit=[];
      this.quality=this.job.params.quality;
      await this.start();
      if(this.data===old.data && !this.receipt){
        this.seeds=old.seeds;this.quality=old.quality;this.audit=old.audit;
        this.checkedPlan={key:this.planKey,report:old.data.preflight};
      }
    },
    async start(reuse=false) {
      if(this.busy||this.submitting||this.running||this.checking||this.receipt)return;
      if(reuse && !this.canRefine)return;
      const quality=reuse?"standard":this.quality;
      const preview_job=reuse?this.job.job_id:undefined;
      const load=this.loadId;
      this.submitting=true;
      try{
        const saved=await this.send("confirm");
        if(load!==this.loadId)return;
        if(!saved?.confirmed){
          if(this.notice && !this.error)this.settings();
          return;
        }
        this.audit=[];
        this.busy=true;this.notice="正在提交制作任务…";
        const request_id=Array.from(crypto.getRandomValues(new Uint8Array(16)),n=>n.toString(16).padStart(2,"0")).join("");
        const pending={request_id,board_hash:saved.board_hash,revision:saved.revision,input_hash:saved.input_hash,
          plan_sha256:saved.preflight.plan_sha256,quality,preview_job};
        this.stash(pending);
        const submitted=await api.post(this.endpoint.replace("?","/render?"),pending);
        if(load!==this.loadId)return;
        if(!submitted.job_id)return await this.reconcile();
        this.accept(submitted);
      }catch(e){
        if(load!==this.loadId)return;
        if(this.receipt && ![400,409,422].includes(e.status))return await this.reconcile();
        this.stash(null);this.error=e.message;this.notice="方案已保留";
      }finally{
        if(load===this.loadId){this.busy=false;this.submitting=false}
      }
    },

    resetJobWatch() {
      this.watchId++;
      this.cancelState=this.cancelError="";
      clearTimeout(this.jobTimer);
      clearTimeout(this.videoTimer);
      this.videoAttempt=0;this.videoVersion=0;this.videoState="";this.checking=false;
    },
    retryWatch(){
      if(!this.activeJob || this.checking)return;
      this.notice="";this.checking=true;
      this.watch(this.activeJob,this.endpoint);
    },
    async watch(id,key,refresh=false,cached=false,keepSettings=false) {
      const token=++this.watchId;
      clearTimeout(this.jobTimer);
      try {
        const result=await api.get("/api/render/"+encodeURIComponent(id));
        if(token!==this.watchId || key!==this.endpoint)return;
        this.checking=false;
        if(result.status==="unknown" || result.job_id!==id || !this.belongs(result)){
          this.job=null;this.activeJob="";this.settings();
          if(!cached)this.error="未找到属于当前剧本和方案的任务，请查看制作历史。";
          try{for(const s of [localStorage,sessionStorage])if(s.getItem(key)===id)s.removeItem(key)}catch{}
          return;
        }
        const p=result.params;
        const same=this.matchesVersion(p);
        if(cached && !same && ["queued","running"].includes(result.status)){
          this.activeJob="";
          this.notice="上一版仍在制作，可从制作历史查看。";
          this.settings();
          return;
        }
        const firstResult = !this.job && this.view==="result";
        this.job=result;
        if(!this.running){
          this.cancelError="";
          this.cancelState=this.cancelState && result.status==="interrupted" && !result.missing_since ? "cancelled" : "";
        }
        if(firstResult)this.updateUrl();
        if(this.view==="result" && !refresh && ["standard","preview"].includes(p.quality))this.quality=p.quality;
        this.updatedAt=new Date().toLocaleTimeString();
        if(cached && this.running && !this.edited && !keepSettings){
          this.quality=p.quality||this.quality;
          this.showJob();
          cached=false;
        }
        if(result.status==="success"){
          this.marking=null;this.markError="";this.marks=[];
          try {
            const saved=JSON.parse(localStorage.getItem(this.markKey));
            if(Array.isArray(saved))this.marks=saved.filter(m=>m && Number.isFinite(m.time) && Number.isInteger(m.act));
          } catch {this.markError="无法读取本机标记。"}
        }
        if(result.status==="success") {
          if(refresh)this.videoVersion=Date.now();
          this.videoState="loading";
          if(!this.videoUrl)return this.videoFailed();
          // A stalled request need not fire a media error.
          clearTimeout(this.videoTimer);
          this.videoTimer=setTimeout(()=>this.videoFailed(),15000);
          return;
        }
        if(!this.running)return;
      } catch(e) {
        if(token!==this.watchId || key!==this.endpoint)return;
        if(this.job?.status==="success")return this.videoFailed();
        if(!this.job){
          this.checking=false;
          this.notice="暂时无法查询上次任务，可从制作历史核对，避免重复生成。";
          return;
        }
        this.checking=true;
      }
      this.jobTimer=setTimeout(()=>this.watch(id,key,false,cached,keepSettings),3500);
    },
    videoReady(el) {
      if(!el.isConnected || el.getAttribute("src")!==this.videoUrl || !el.videoWidth)return;
      clearTimeout(this.videoTimer);
      this.videoState="ready";
    },
    videoFailed(el) {
      if(this.job?.status!=="success" || (el && (!el.isConnected || el.getAttribute("src")!==this.videoUrl)))return;
      clearTimeout(this.videoTimer);
      if(this.videoAttempt>=3){this.videoState="failed";return}
      this.videoState="retry";
      this.videoTimer=setTimeout(()=>this.reloadVideo(),[1000,2000,4000][this.videoAttempt]);
    },
    reloadVideo(manual=false) {
      if(this.job?.status!=="success")return;
      clearTimeout(this.videoTimer);
      this.videoState="loading";
      this.videoAttempt=manual?0:this.videoAttempt+1;
      this.watch(this.job.job_id,this.endpoint,true);
    },
    get videoUrl(){
      // The output scan can find an MP4 while SaveVideo is still muxing it.
      if(this.job?.status!=="success")return "";
      const path=this.job?.deliverable?.relpath;
      if(!path)return "";
      const url="/media/"+path.replaceAll("\\","/").split("/").filter(Boolean).map(encodeURIComponent).join("/");
      return this.videoVersion ? url+"?retry="+this.videoVersion : url;
    },
  };
}
