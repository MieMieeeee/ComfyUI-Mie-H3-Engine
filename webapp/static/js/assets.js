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

function assetsPage() {
  return {
    kind: "character",
    payload: { characters: [], scenes: [], storyboards: [] },
    libraryDir: "",
    selected: "",
    detail: {},
    editing: false,
    form: { name: "", description: "", identity_en:"", environment_en:"", voice: "", ambience: "" },
    imageFile: null,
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
      window.addEventListener("beforeunload", (event) => {
        this.releaseMedia();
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
      if (this.imageFile || this.audioFile || this.confirmDescription || this.confirmVoice) return true;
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
      this.resetImageDraft();
      if (this.imageObjectUrl) URL.revokeObjectURL(this.imageObjectUrl);
      this.imageFile = file;
      this.imageObjectUrl = URL.createObjectURL(file);
    },

    undoImagePick() {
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
      audioPreview.stop();
      if (this.audioObjectUrl) URL.revokeObjectURL(this.audioObjectUrl);
      this.audioFile = file;
      this.confirmVoice = false;
      this.audioObjectUrl = URL.createObjectURL(file);
    },

    /* 保存前反悔：文件选择撤掉（U01/U03），原媒体原样保留。 */
    undoAudioPick() {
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
