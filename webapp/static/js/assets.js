/* 角色与场景资产页。
 *
 * 依赖的浏览器原生能力：fetch（网络）、FileReader（读上传的图片）、
 * localStorage（记住本机的选择）。
 */

/* ------------------------------------------------------------------ */
/* 角色与场景资产                                                        */
/* ------------------------------------------------------------------ */

// Both asset entry points edit the same English card. Re-check the draft
// after the request so a late response cannot overwrite an author's edit.
async function draftIdentityFromText(form, current, kind="portrait") {
  const key=kind==="scene"?"environment_en":"identity_en";
  const description=form.description, previous=form[key];
  const result=await api.post("/api/application-description",{kind,description});
  if(!current() || form.description!==description || form[key]!==previous)return false;
  form[key]=result.description_en;
  return true;
}

// The same item can appear in more than one view of a turnaround.
// Flag uncertain readings while the author can still inspect the source.
function portraitSideNote(text) {
  // "bows on both ears, and a bracelet on one wrist" still needs a side.
  const parts=(text||"").split(/[.;]|(?:,\s*|\s+and\s+)(?=(?:and )?(?:an?|one|another|the)\b)/i).filter(s=>
    /\b(?:bracelet|bangle|wristband|wristwatch|anklet|earring|eyepatch)s?\b/i.test(s));
  if(parts.some(s=>/\b(?:both|pair|each|bracelets|bangles|wristbands|anklets|earrings)\b/i.test(s)
    || (/\bleft\b/i.test(s) && /\bright\b/i.test(s))))
    return "请核对配饰数量。正面和背面看到的可能是同一件。";
  if(parts.some(s=>!/\b(?:left|right)\b/i.test(s)))
    return "配饰未标明左右。请对照肖像，能确定时按角色自身左右填写。";
  return "";
}

async function requestDesign(medium, data, isCurrent, queued) {
  const endpoint = "/api/assets/" + medium + "-design";
  const {ticket} = await api.post(endpoint, data);
  if (!isCurrent()) return;
  queued();
  const deadline = Date.now() + 600000;
  while (Date.now() < deadline) {
    await new Promise(resolve => setTimeout(resolve, 1500));
    if (!isCurrent()) return;
    const result = await api.get(endpoint + "/" + encodeURIComponent(ticket));
    if (!isCurrent()) return;
    if (result.state === "pending") continue;
    if (!result.url) throw new Error("没有收到生成结果，请检查 ComfyUI 的任务记录。");
    const response = await fetch(result.url);
    if (!response.ok) throw new Error("暂时无法读取生成结果。");
    return response.blob();
  }
  throw new Error("等待已超时，任务可能仍在 ComfyUI 中运行。");
}

function assetsPage() {
  const defaultLine = "窗外的阳光照进来，我把刚买的书放在桌上。";
  return {
    voiceExamples: [
      {name:"慵懒烟嗓御姐", description:"成年女性，偏低的女中音，声线柔亮，略带沙哑和轻微的鼻腔共鸣。像刚睡醒一样松弛，用普通话贴近耳边说话，气息稍重，语速偏慢，短句之间自然停顿，尾音轻轻下沉，带一点若有若无的笑意。",
        line:"早啊，昨晚又熬夜了吧？别急，咖啡刚煮好，坐下来陪我喝一杯。"},
      {name:"丝绒贵妇", description:"成熟女声，柔和的女中音，有丝绒般细腻的质感，胸腔共鸣适度。普通话吐字圆润清楚，语速从容，句中换气轻而短。重要的词放慢半拍，问句尾音稍稍上扬，语气优雅而笃定。",
        line:"这件礼服我很喜欢。麻烦你把窗帘拉开，我想看看它在阳光下的颜色。"},
      {name:"俏皮甜心", description:"年轻成年女声，音色明亮清甜，发声靠前，咬字轻巧有弹性。普通话口语，开头语速稍快，转折前短暂停顿，关键字压低到女声中音区，末尾扬起一点笑音，像故意卖个关子。",
        line:"你猜我带了什么回来？答对了有奖，答错了嘛，就陪我去洗碗。"},
      {name:"清冷女声", description:"成年女声，清亮偏薄的女中音，气息平稳，普通话发音干净利落。语速中等，音高起伏小，短句收得干脆。强调时稍微放轻声音，辅音仍清晰，像在冷静地陈述一个已经决定的事实。",
        line:"文件我看完了。明天上午九点，带上原件，我们在会议室见。"},
      {name:"深夜电台", description:"成年女性，温暖柔软的中低女声，近距离说话，呼吸轻柔，气声略多但字音清楚。标准普通话，语速舒缓，长句按意思停顿，重音柔和，句尾慢慢收住，像在陪一位老朋友聊天。",
        line:"今晚的最后一封信，来自一个刚搬到海边的朋友。她说，那里连风都是咸的。"},
      {name:"猫系慵懒", description:"年轻成年女声，柔软轻盈的女中音，带一点鼻音，发声轻松自然。普通话口语，开头把元音稍稍拖长，中间几字轻快连读，停顿后尾音微扬，带着像在逗熟人一样的笑意。",
        line:"我可没在等你啊。只是这把椅子晒得到太阳，坐着刚好很舒服。"},
      {name:"清朗青年", description:"年轻成年男声，中高男声区，声音干净明亮，有轻微的口腔共鸣。普通话自然流畅，语速稍快但字头清楚，换气轻，问句末尾小幅上扬，像兴奋地和朋友分享刚发现的好消息。",
        line:"你快来看，我找到那条小路了！从这里穿过去，十分钟就能到海边。"},
      {name:"沉稳大叔", description:"成熟男性，偏低的男中音，胸腔共鸣饱满，嗓音略粗，有细微的颗粒感。普通话日常交谈，语速稍慢，气息扎实，前半句平实，关照对方时放轻音量，句尾稳稳落下。",
        line:"雨这么大，就别急着走了。先把外套晾在这儿，我去给你倒杯热水。"},
      {name:"纪实旁白", description:"成年男声，温润结实的中音，呼吸均匀，发声稳定。标准普通话，咬字清晰而自然，中等语速，按语义分组停顿，时间和地点稍加重音，句末平缓收束，保持克制的叙述感。",
        line:"清晨五点，第一班渡船离开了码头。沿岸的店铺，也陆续亮起了灯。"},
    ],
    beforeExample: null, exampleLine: "",
    fillVoice(example) {
      if (!this.beforeExample) this.beforeExample = {voice:this.form.voice, line:this.voiceLine};
      if (!this.voiceLine.trim() || this.voiceLine === defaultLine || this.voiceLine === this.exampleLine) {
        this.voiceLine = example.line;
      }
      this.exampleLine = example.line;
      this.form.voice = example.description;
      this.confirmVoice = false;
    },
    restoreVoice() {
      this.form.voice = this.beforeExample.voice;
      if (this.voiceLine === this.exampleLine) this.voiceLine = this.beforeExample.line;
      this.beforeExample = null;
      this.exampleLine = "";
      this.confirmVoice = false;
    },
    kind: "character",
    payload: { characters: [], scenes: [], storyboards: [] },
    libraryDir: "",
    selected: "",
    detail: {},
    editing: false,
    form: { name: "", description: "", identity_en:"", environment_en:"", voice: "", ambience: "" },
    imageFile: null,
    pictureRun: 0, pictureBusy: false, pictureHint: "", pictureCandidate: null,
    stopPictureWait() {
      this.pictureRun++;
      this.pictureBusy = false;
      this.pictureHint = "已停止等待。已提交的任务仍可能在 ComfyUI 中运行。";
    },
    async designPicture() {
      const description = this.form.description.trim(), kind = this.kind;
      if (this.pictureBusy || !description) return;
      const run = ++this.pictureRun;
      this.pictureBusy = true;
      this.pictureHint = "正在提交生图…";
      try {
        const blob = await requestDesign("image", {description, kind}, () => run === this.pictureRun,
          () => { this.pictureHint = "正在等待 ComfyUI 生成图片…"; });
        if (run !== this.pictureRun || !blob) return;
        if (this.pictureCandidate) URL.revokeObjectURL(this.pictureCandidate.url);
        this.pictureCandidate = {description, url:URL.createObjectURL(blob),
          file:new File([blob], "z-image-turbo.png", {type:"image/png"})};
        this.pictureHint = "";
      } catch (error) {
        if (run === this.pictureRun) this.pictureHint = error.message || "未能生成图片，可继续编辑或上传。";
      } finally {
        if (run === this.pictureRun) this.pictureBusy = false;
      }
    },
    usePicture() {
      if (this.pictureBusy || !this.pictureCandidate) return;
      this.selectImage(this.pictureCandidate.file);
      URL.revokeObjectURL(this.pictureCandidate.url);
      this.pictureCandidate = null;
      this.pictureHint = "图片已选中，保存资产后生效。";
    },
    draftedFields: {},
    confirmDescription: false,
    confirmVoice: false,
    get inferredVoice() {
      return !!this.draftedFields.voice && this.form.voice === this.draftedFields.voice;
    },
    get needsVoiceReview() {
      const same = this.form.name === this.detail.name;
      return this.kind === "character" && !!(this.audioFile || (same && this.detail.audio_count))
        && (this.inferredVoice || (same && this.form.voice === this.detail.voice
            && !!(this.audioFile || this.detail.voice_description_pending)));
    },
    audioFile: null,
    voiceLine: defaultLine,
    voiceRun: 0, voiceBusy: false, voiceHint: "", voiceCandidate: null,
    get voiceTooLong() {
      return Array.from(this.form.voice.trim()).length > 200;
    },
    get sameVoiceRequest() {
      return this.voiceCandidate && this.voiceCandidate.description === this.form.voice.trim()
        && this.voiceCandidate.text === this.voiceLine.trim();
    },
    stopVoiceWait() {
      this.voiceRun++;
      this.voiceBusy = false;
      this.voiceHint = "已停止等待。已提交的任务仍可能在 ComfyUI 中运行。";
    },
    async designVoice() {
      const description = this.form.voice.trim(), text = this.voiceLine.trim();
      if (this.voiceBusy || this.voiceTooLong || !description || !text) return;
      const run = ++this.voiceRun;
      this.voiceBusy = true;
      this.voiceHint = "正在提交试音…";
      try {
        const blob = await requestDesign("voice", {description, text}, () => run === this.voiceRun,
          () => { this.voiceHint = "正在等待 ComfyUI 生成声样…"; });
        if (run !== this.voiceRun || !blob) return;
        audioPreview.stop();
        if (this.voiceCandidate) URL.revokeObjectURL(this.voiceCandidate.url);
        this.voiceCandidate = {description, text, url:URL.createObjectURL(blob),
          file:new File([blob], "voice-design.wav", {type:"audio/wav"})};
        this.voiceHint = "";
      } catch (error) {
        if (run === this.voiceRun) this.voiceHint = error.message || "未能生成声样，可以继续编辑。";
      } finally {
        if (run === this.voiceRun) this.voiceBusy = false;
      }
    },
    useVoice() {
      if (this.voiceBusy || !this.voiceCandidate || this.form.voice.trim() !== this.voiceCandidate.description) return;
      this.selectAudio(this.voiceCandidate.file);
      URL.revokeObjectURL(this.voiceCandidate.url);
      this.voiceCandidate = null;
      this.voiceHint = "声样已选中，保存角色后生效。";
    },
    message: "",
    autoHint: "",
    autoBusy: false,
    baselineForm: "",
    /* U01/U03：本地试听与预览的临时地址（撤销/保存后回收）。 */
    audioObjectUrl: "",
    imageObjectUrl: "",
    audioPreviewState: { key: "", playing: false, position: 0, duration: 0 },
    lightbox: "",

    async init() {
      await this.load();
      // 本页接管统一播放器；离开或切换时把本地文件引用一起释放。
      audioPreview.listen((state) => { this.audioPreviewState = state; });
      window.addEventListener("pagehide", (event) => {
        if (!event.persisted) this.releaseMedia();
      });
      window.addEventListener("beforeunload", (event) => {
        if (!this.isDirty) return;
        event.preventDefault();
        event.returnValue = "";
      });
      // 深链（F08 的补齐入口）：?kind=character&asset=名字 直达那份资产。
      const params = new URLSearchParams(window.location.search);
      const wantedKind = params.get("kind");
      if (wantedKind === "character" || wantedKind === "scene") {
        await this.setKind(wantedKind);
      }
      const wantedAsset = params.get("asset");
      if (wantedAsset && (this.items || []).some((x) => x.name === wantedAsset)) {
        await this.open(wantedAsset);
      } else if (wantedKind === "character" && params.get("new_name")) {
        this.startNew();
        this.form.name = params.get("new_name");
        this.baselineForm = JSON.stringify(this.form);
      }
    },

    /* 回收本地预览地址并停掉播放（同一个时间只有一个样本在响）。 */
    releaseMedia() {
      this.stopPictureWait();
      if (this.pictureCandidate) URL.revokeObjectURL(this.pictureCandidate.url);
      this.pictureCandidate = null;
      this.pictureHint = "";
      this.stopVoiceWait();
      this.voiceHint = "";
      if (this.voiceCandidate) URL.revokeObjectURL(this.voiceCandidate.url);
      this.voiceCandidate = null;
      this.voiceLine = defaultLine;
      this.beforeExample = null;
      this.exampleLine = "";
      audioPreview.stop();
      if (this.audioObjectUrl) URL.revokeObjectURL(this.audioObjectUrl);
      if (this.imageObjectUrl) URL.revokeObjectURL(this.imageObjectUrl);
      this.audioObjectUrl = "";
      this.imageObjectUrl = "";
      this.lightbox = "";
    },

    playSample(key, src) {
      audioPreview.toggle(key, src);
    },

    replaySample() {
      audioPreview.replay();
    },

    seekSample(event) {
      audioPreview.seek(Number(event.target.value) || 0);
    },

    fmtSeconds(seconds) {
      const total = Math.max(0, Math.round(Number(seconds) || 0));
      return Math.floor(total / 60) + ":" + String(total % 60).padStart(2, "0");
    },

    /* 切角色/场景也是换一份表单：脏了就问。 */
    setKind(kind) {
      if (kind === this.kind) return;
      if (!this.confirmDiscard("切换类型")) return;
      this.kind = kind;
      this.selected = "";
      this.detail = {};
      this.editing = false;
      this.message = "";
      this.releaseMedia();
    },

    /* 资产页也有同样的问题：改了一半切到别的资产，改动就没了。
       只选了新图/新音频（U03）也是改动：文件选择计入未保存。 */
    get isDirty() {
      if (!this.editing) return false;
      if (this.pictureBusy || this.pictureCandidate) return true;
      if (this.imageFile || this.audioFile || this.voiceBusy || this.voiceCandidate || this.confirmDescription || this.confirmVoice) return true;
      try { return JSON.stringify(this.form) !== this.baselineForm; }
      catch { return true; }
    },

    confirmDiscard(what) {
      if (!this.isDirty) return true;
      return window.confirm(`${what}会丢掉当前未保存的修改。继续吗？`);
    },

    get items() {
      const list = this.kind === "character" ? this.payload.characters : this.payload.scenes;
      const broken = (this.payload.broken || {})[this.kind] || [];
      // 库跳过读不出来的资产，所以它们本来不在列表里——也就没法点、
      // 没法删。放回列表，标着"损坏"，让人能处理它。
      return (list || []).filter((x) => x && x.name).concat(broken);
    },

    async load() {
      try {
        this.payload = await api.get("/api/assets");
        this.libraryDir = this.payload.library_dir || "";
      } catch (error) {
        this.message = `读取失败：${error.message}`;
      }
    },

    async open(name) {
      if (name !== this.selected && !this.confirmDiscard("切换资产")) return;
      this.selected = name;
      this.editing = false;
      this.message = "";
      this.releaseMedia();
      try {
        this.detail = await api.get(`/api/assets/${this.kind}/${encodeURIComponent(name)}`);
      } catch (error) {
        this.detail = {};
        this.message = `读取失败：${error.message}`;
      }
    },

    startNew() {
      if (!this.confirmDiscard("新建资产")) return;
      this.releaseMedia();
      this.selected = "";
      this.detail = {};
      this.editing = true;
      this.imageFile = null;
      this.audioFile = null;
      this.autoHint = "";
      this.confirmDescription = false;
      this.confirmVoice = false;
      this.form = { name: "", description: "", identity_en:"", environment_en:"", voice: "", ambience: "" };
      this.draftedFields = {};
      this.baselineForm = JSON.stringify(this.form);
      this.message = "";
    },

    startEdit() {
      if (!this.confirmDiscard("进入编辑")) return;
      this.releaseMedia();
      this.editing = true;
      this.confirmDescription = false;
      this.confirmVoice = false;
      this.imageFile = null;
      this.audioFile = null;
      this.autoHint = "";
      this.draftedFields = {};
      this.form = {
        name: this.detail.name || "",
        description: this.detail.description || "",
        identity_en: this.detail.identity_en || "",
        environment_en: this.detail.environment_en || "",
        voice: this.detail.voice || "",
        ambience: this.detail.ambience || "",
      };
      this.baselineForm = JSON.stringify(this.form);
    },

    cancel() {
      if (!this.confirmDiscard("取消编辑")) return;
      this.editing = false;
      this.discardPicks();
      this.releaseMedia();
    },

    resetImageDraft() {
      for(const [field,value] of Object.entries(this.draftedFields)){
        if(this.form[field]===value)this.form[field]="";
      }
      this.draftedFields={};
      this.confirmDescription = false;
    },

    pickImage(event) {
      const file = event.target.files[0] || null;
      event.target.value = "";
      if (!file) return;
      this.selectImage(file);
    },
    selectImage(file) {
      this.pictureHint = "";
      const description = this.form.description;
      this.resetImageDraft();
      if (this.pictureCandidate?.file === file) this.form.description = description;
      if (this.imageObjectUrl) URL.revokeObjectURL(this.imageObjectUrl);
      this.imageFile = file;
      this.imageObjectUrl = URL.createObjectURL(file);
    },

    undoImagePick() {
      this.pictureHint = "";
      this.resetImageDraft();
      this.confirmDescription = false;
      if (this.imageObjectUrl) URL.revokeObjectURL(this.imageObjectUrl);
      this.imageObjectUrl = "";
      this.imageFile = null;
    },

    pickAudio(event) {
      const file = event.target.files[0] || null;
      event.target.value = "";
      if (!file) return;
      this.selectAudio(file);
    },

    selectAudio(file) {
      this.voiceHint = "";
      audioPreview.stop();
      if (this.audioObjectUrl) URL.revokeObjectURL(this.audioObjectUrl);
      this.audioFile = file;
      this.confirmVoice = false;
      this.audioObjectUrl = URL.createObjectURL(file);
    },

    /* 保存前反悔：文件选择撤掉（U01/U03），原媒体原样保留。 */
    undoAudioPick() {
      this.voiceHint = "";
      this.confirmVoice = false;
      audioPreview.stop();
      if (this.audioObjectUrl) URL.revokeObjectURL(this.audioObjectUrl);
      this.audioObjectUrl = "";
      this.audioFile = null;
    },

    discardPicks() {
      this.confirmDescription = false;
      this.undoImagePick();
      this.undoAudioPick();
    },

    /* 把一张图读成 dataURL：优先刚选的文件，其次已有资产图。 */
    async _currentImage() {
      const file = this.imageFile;
      const read = (blob) => new Promise((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(reader.result);
        reader.onerror = () => reject(new Error("图片读取失败"));
        reader.readAsDataURL(blob);
      });
      if (file) return read(file);
      if (this.detail && this.detail.image) {
        const response = await fetch(this.detail.image);
        if (response.ok) return read(await response.blob());
      }
      return null;
    },

    /* AI 补全空字段：对标 auto 保存节点——填了的字段原样保留。 */
    async draftIdentity() {
      if(this.autoBusy)return;
      this.autoBusy=true;
      try {
        const form=this.form, photo=this.imageFile;
        if(!await draftIdentityFromText(form,()=>form===this.form && photo===this.imageFile))return;
        this.draftedFields.identity_en=form.identity_en;
        this.message="请核对英文外貌和配饰位置，保存后在各幕复用。";
      } catch(e){this.message=e.message}
      finally{this.autoBusy=false}
    },

    async draftEnvironment() {
      if(this.autoBusy)return;
      const form=this.form, photo=this.imageFile;
      this.autoBusy=true;
      try {
        if(!await draftIdentityFromText(form,()=>form===this.form && photo===this.imageFile,"scene"))return;
        this.draftedFields.environment_en=form.environment_en;
        this.confirmDescription=false;
        this.message="已根据文字起草英文布景，请对照场景图核对。";
      }catch(e){this.message=e.message}
      finally{this.autoBusy=false}
    },
    async autoFill() {
      if (this.autoBusy) return;
      this.autoBusy = true;
      this.message = "AI 补全中…（有图时看图写描述，可能要几十秒）";
      const form=this.form, photo=this.imageFile, initial=form.description;
      try {
        const result = await api.post("/api/assets/auto", {
          kind: this.kind,
          name: this.form.name || "",
          hint: this.autoHint,
          current: {
            description: this.form.description,
            identity_en: this.form.identity_en,
            voice: this.form.voice,
            ambience: this.form.ambience,
          },
          image: await this._currentImage(),
        });
        if(form!==this.form || photo!==this.imageFile || initial!==form.description)return;
        const keys=this.kind==="character"?["description","identity_en","voice"]:["description","ambience"];
        const filled=[];
        for(const key of keys){
          if(!form[key] && result[key]){
            this.draftedFields[key]=form[key]=result[key];
            filled.push(({description:"描述",identity_en:"英文外貌",voice:"音色",ambience:"环境音"})[key]);
          }
        }
        this.message = filled.length
          ? `已补全：${filled.join("、")}（检查后按保存入库）`
          : "没有空字段需要补全。";
      } catch (error) {
        this.message = `补全失败：${error.message}`;
      } finally {
        this.autoBusy = false;
      }
    },

    async save() {
      if(this.autoBusy)return;
      const body = new FormData();
      body.append("name", this.form.name || "");
      if (!this.selected || this.form.name.trim() !== this.selected) {
        body.append("on_exists", "create");
      }
      body.append("description", this.form.description || "");
      if (this.kind === "character") {
        body.append("voice", this.form.voice || "");
        if (this.inferredVoice) body.append("voice_inferred", "yes");
        if (this.needsVoiceReview && this.confirmVoice) body.append("confirm_voice", "yes");
        if(this.form.identity_en || this.detail.identity_en)
          body.append("identity_en", this.form.identity_en || "");
        if (this.confirmDescription && this.form.name===this.detail.name)
          body.append("confirm_description", "yes");
      } else {
        body.append("ambience", this.form.ambience || "");
        body.append("environment_en", this.form.environment_en || "");
        if (this.confirmDescription && this.form.name===this.detail.name)
          body.append("confirm_description","yes");
      }
      if (this.imageFile) body.append("image", this.imageFile);
      if (this.audioFile) body.append("audio", this.audioFile);
      try {
        const response = await fetch(`/api/assets/${this.kind}`, {
          method: "POST", body,
        });
        const data = await response.json();
        if (!response.ok) throw new Error(data.error || response.statusText);
        this.editing = false;
        this.discardPicks();
        await this.load();
        await this.open(data.name);
        // After the reload, not before: open() clears the message, so a
        // confirmation set beforehand was wiped before anyone could read it.
        this.message = `已保存：${data.name}（${data.status}）`;
      } catch (error) {
        // 保存失败：表单和已选文件都保留（U03），改好再存。
        this.message = `保存失败：${error.message}`;
      }
    },

    async remove() {
      if (!this.selected) return;
      if (!window.confirm(`删除 ${this.selected}？`)) return;
      try {
        await api.post(`/api/assets/${this.kind}/${encodeURIComponent(this.selected)}/delete`);
        this.selected = "";
        this.detail = {};
        this.message = "已删除";
        await this.load();
      } catch (error) {
        this.message = `删除失败：${error.message}`;
      }
    },
  };
}
