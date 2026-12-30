const SCRIPT_CHAT_CACHE = "mie-script-chat:v1";
const STORY_STEPS = {
  image: [0, "识读图片文字"], understand: [0, "理解素材与发言归属"],
  direction: [1, "设计表演、氛围和视觉重点"],
  cast: [1, "确定人物和场景"], places: [1, "设置场景与站位"], place_fields: [1, "补齐场景信息"],
  performance: [1, "整理表演要求"], events: [2, "编排动作与对白"], positions: [1, "修正人物站位"],
  cue_translation: [2, "翻译同步动作"],
  audit: [3, "核对原文和剧情"], revise: [3, "按核对意见修订"], fantasy: [3, "设计内心戏"],
  beats: [3, "编排同步动作与对白"], review: [3, "核对剧情与作者要求"], camera: [3, "核对分镜与拍法"],
};

const SCRIPT_STYLES = {
  solo: ["单人脱口秀", "一人对镜开口，每段发问前换一个小动作。"],
  duo: ["双人捧哏", "一人发问，搭档只用表情和动作接梗。"],
  dialogue: ["对话喜剧", "保留原来的问答，把长停顿演成无声反应，最后再揭底。"],
  scene: ["情景喜剧", "把情境演出来，用场景、动作和表情交代转折。"],
  voice: ["旁白配表演", "画外旁白讲述，画面里的人只表演，不开口。"],
  auto: ["按素材演绎", "沿用原有角色与叙事方式，按剧情安排出镜和发声。"],
  custom: ["自己设计", "按你的说明安排画面和发言人。"],
};

function scriptStyleFor(text) {
  if (/旁白|画外|无对白|无台词|默剧|无声短剧/.test(text)) return "auto";
  if (/^[^“”「」：:\n]+[?？]$/u.test(text) ||
      (text.includes("\n") && text.split("\n").every(s => /[?？]$/.test(s) && !/[：:“”「」]/.test(s)))) return "solo";
  if ((text.match(/[“「]/g) || []).length >= 3 ||
      (text.match(/^.{1,10}[：:]/gm) || []).length >= 2) return "dialogue";
  return "auto";
}

// Compare what the author reads. Unchanged rows keep their alignment when a line is inserted.
function scriptStoryDiff(before, after) {
  if (!before || !after) return [];
  function rows(plan) {
    const rows = [];
    const kinds = {action:"动作", dialogue:"对白", thought:"心声", enter:"入场", exit:"离场"};
    for (const block of sceneTimeline(plan.events, plan.setting, plan.scenes, plan.roles, plan)) {
      const title = "第 " + block.act + " 幕";
      rows.push({label:title+" · 场景与站位", kind:"scene", text:[block.title,block.composition,block.description,
        ...Object.entries(block.positions || {}).sort().map(([name,pos])=>name+" "+pos)
      ].filter(Boolean).join(" · ")});
      for (const row of block.events) {
        const text = [row.actors?.join("、") || row.actor, row.label || kinds[row.type],
          row.delivery?.text || row.delivery, row.during?.text || row.during,
          row.staging?.performance, row.staging?.scene_shift, row.text].filter(Boolean).join(" · ");
        const timing = [row.simultaneous && "与第 "+row.beat+" 拍的其他表演同时发生", row.through && "持续到第 "+row.through+" 拍",
          row.pause && "停顿 "+row.pause+" 秒"].filter(Boolean).join(" · ");
        rows.push({label:title+" · 第 "+row.number+" 条", kind:row.type, actor:row.actor, line:row.text, text, timing});
      }
    }
    return rows;
  }
  const a = rows(before), b = rows(after);
  // Anchor identical lines ahead of any number of edits. A beat change
  // shouldn't turn an unchanged line into a deletion and an insertion.
  function match(x,y) {
    if (x.kind !== y.kind) return 0;
    if (x.text === y.text) return a.length+b.length+1;
    return x.kind === "scene" || x.actor === y.actor || x.line === y.line ? 1 : 0;
  }
  const common = Array.from({length:a.length+1},()=>new Uint32Array(b.length+1));
  for (let i=a.length-1; i>=0; --i) for (let j=b.length-1; j>=0; --j)
    common[i][j] = Math.max(match(a[i],b[j])+common[i+1][j+1],common[i+1][j],common[i][j+1]);
  const changes = [];
  const full = row => [row.text,row.timing].filter(Boolean).join(" · ");
  let i=0, j=0;
  while (i<a.length || j<b.length) {
    const score = a[i] && b[j] && match(a[i],b[j]);
    if (score && common[i][j] === score + common[i+1][j+1]) {
      const old = a[i++], next = b[j++];
      if (old.text !== next.text)
        changes.push({label:"修改 · "+next.label, was:full(old), now:full(next)});
      else if (old.timing !== next.timing)
        changes.push({label:"仅节拍调整 · "+next.label, same:next.text,
          was:old.timing || "单独一拍", now:next.timing || "单独一拍"});
    } else if (j===b.length || (i<a.length && common[i+1][j]>=common[i][j+1])) {
      changes.push({label:"删除 · "+a[i].label, was:full(a[i++])});
    } else {
      changes.push({label:"新增 · "+b[j].label, now:full(b[j++])});
    }
  }
  return changes;
}

function scriptConversation(looks = {}, allowReplay = false) {
  // Keep the exact snapshot owned by this editor. A later save must not
  // delete a newer draft written by another tab.
  let cacheKey, snapshot, finished = false;
  const newId = () => Array.from(crypto.getRandomValues(new Uint8Array(16)),
    n => n.toString(16).padStart(2, "0")).join("");
  return {
    replayId: "",
    recordStory: allowReplay,
    speechNotice: "",
    get replayInfo() {
      return allowReplay && this.recordStory ? {replay_id:this.replayId} : {};
    },
    logAction(action, items=[]) {
      if (!this.replayInfo.replay_id) return;
      api.post("/api/scripts/story-action", {...this.replayInfo, action, items, version:this.versions.length}).catch(() => {});
    },
    toggleRecording(value) {
      this.recordStory = value;
      try { localStorage.setItem("mie-story-record", value ? "1" : "0"); } catch {}
    },
    turns: [],
    message: "",
    attachment: null,
    pendingTurn: "",
    busy: "",
    chatError: "",
    unapplied:null,
    restoreEdit() {
      if (this.busy || this.message.trim() || this.attachment || !this.unapplied) return;
      this.message = this.unapplied.text;
      if (this.unapplied.file) {
        this.attachment = this.unapplied.file;
        this.pendingPhoto = URL.createObjectURL(this.attachment);
      }
      this.unapplied = null;
      this.stashChat();
      this.$refs.composer.focus();
    },
    storyTrace: "",
    storyStage: "",
    storySeconds: 0,
    storyAttempt: 1,
    get stageIndex() { return STORY_STEPS[this.storyStage]?.[0] ?? 0; },
    get stageText() {
      const label = STORY_STEPS[this.storyStage]?.[1];
      return (label ? "正在" + label : this.progressLabel) +
        (this.storyAttempt > 1 ? " · 第 " + this.storyAttempt + " 次尝试" : "");
    },
    watchStory(image) {
      const trace = newId();
      this.storyTrace = trace;
      this.storyStage = image ? "image" : "understand";
      this.storyAttempt = 1;
      this.storySeconds = 0;
      this.$nextTick(() => this.$refs.storyProgress?.scrollIntoView({block:"nearest"}));
      const started = Date.now();
      let polling = false, stopped = false;
      const timer = setInterval(async () => {
        this.storySeconds = Math.floor((Date.now()-started)/1000);
        if (polling) return;
        polling = true;
        try {
          const info = await api.get("/api/scripts/progress/" + trace);
          if (!stopped && info.stage in STORY_STEPS) {
            this.storyStage = info.stage;
            this.storyAttempt = info.attempt;
          }
        } catch { /* A status lookup must not interrupt writing. */ }
        finally { polling = false; }
      }, 1000);
      return () => { stopped = true; clearInterval(timer); };
    },
    synopsis: "",
    discussionStart: 0,
    draft: null,
    draftAt: 0,
    target: "",
    parked: null,
    applying: false,
    quick: {}, quickOpen: false,
    shotFramings: SHOT_FRAMINGS,
    proposal: null,
    storyProposal: null,
    arrangeBeats: true, beatIndex: 1, beatEnd: 1, beatPause: 0.5, firstPart: "", firstCue: "", lastCue: "",
    async previewBeat(op) {
      if (this.busy || this.storyProposal || !this.outline) return;
      const row = this.outline.events[this.beatIndex-1];
      if (!row) return;
      this.busy = "正在核对节拍…";
      this.chatError = "";
      try {
        const change = {op, event: this.beatIndex};
        if (op === "pause") change.seconds = this.beatPause;
        if (op === "sustain") change.end = this.beatEnd || null;
        if (op === "split_keep_text") {
          change.parts = [this.firstPart, row.text.slice(this.firstPart.length)];
          if (row.staging) change.performances = [this.firstCue, this.lastCue];
        }
        const result = await api.post("/api/scripts/review", {...this.replayInfo, stage:"beat_edit", outline:this.outline, change});
        this.storyProposal = {beat:true, assistant:{role:"assistant", content:result.reply,
          namedRoles:true, outline:result.outline}};
        this.stashChat();
        this.reviewStoryOrBoard();
      } catch (error) {
        this.chatError = error.message;
      } finally { this.busy = ""; }
    },
    reviewPending: null,
    reviewSequence: 0,
    get versions() {
      const turns = this.draft ? this.turns.slice(0, this.discussionStart) : this.turns;
      return turns.flatMap((turn,i) => turn.role === "assistant" && !turn.legacyReading
        ? [{request:turns[i-1], reply:turn}] : []);
    },
    get activeVersion() { return this.versions.at(-1)?.reply; },
    exportStory() {
      const versions = this.versions.map(({request, reply}, i) => ({
        version:i+1, instruction:request?.content, image_text:request?.image_text,
        performance:request?.performance, synopsis:reply.content, outline:reply.outline,
        reading:reply.outline?.intent || reply.material, review:reply.authorReview,
      }));
      const json = JSON.stringify({format:"story-versions-v1", session:this.replayId, versions}, null, 2);
      const link = document.createElement("a");
      link.download = "story-versions-"+this.replayId.slice(0,12)+".json";
      link.href = URL.createObjectURL(new Blob([json], {type:"application/json"}));
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 1000);
    },
    revealRevision() {
      this.$nextTick(() => {
        const title = this.$refs.storyTitle;
        if (title && (title.getBoundingClientRect().top < 0 || innerWidth <= 820))
          title.scrollIntoView({block:"start"});
      });
    },
    get displayOutline() { return this.storyProposal?.assistant.outline || this.outline; },
    get storyDiff() {
      return scriptStoryDiff(this.storyProposal ? this.outline : this.turns.at(-3)?.outline, this.displayOutline);
    },
    get writingStory() {
      return !this.draft && !!this.pendingTurn && ["understand","chat"].includes(this.busy);
    },
    get progressLabel() {
      if (this.busy === "understand") return this.synopsis ? "正在理解修改要求…" : "正在理解素材与拍摄要求…";
      if (this.busy === "chat") return this.draft ? "正在等助手回复…" : this.synopsis ? "正在修改剧情…" : "正在写剧情…";
      if (this.busy === "draft") return this.draft ? "正在准备修改对比…" : "正在自动分镜…";
      if (this.busy === "reading") return "正在识读素材…";
      if (this.busy === "names") return "正在整理人物称呼…";
      if (this.busy) return this.busy;
      if (this.reviewPending && this.reviewPending === this.reviewItem)
        return this.draft ? "正在核对分镜…" : "正在核对剧情…";
      return "";
    },
    sourcePhoto: "", pendingPhoto: "",
    clearPhoto() {
      if (this.sourcePhoto) URL.revokeObjectURL(this.sourcePhoto);
      this.sourcePhoto = "";
    },
    removeAttachment() {
      if (this.pendingPhoto) URL.revokeObjectURL(this.pendingPhoto);
      this.pendingPhoto = "";
      this.attachment = null;
    },
    destroy() { this.reviewPending = null; this.clearPhoto(); this.removeAttachment(); },
    addFeedback(text, action="suggestion_written", items=[]) {
      if (this.busy || this.storyProposal || !text) return;
      this.logAction(action, items);
      this.message = [this.message.trim(),text].filter(Boolean).join("\n");
      this.stashChat();
      this.$nextTick(() => this.$refs.composer.focus());
    },
    editSuggestion(issue) {
      const suggestion = issue.fix || "";
      this.addFeedback(issue.location+"，"+suggestion, "suggestion_written", [issue.event || 0]);
      this.$nextTick(() => {
        const box = this.$refs.composer;
        box.setSelectionRange(box.value.length - suggestion.length, box.value.length);
      });
    },
    get sourceReading() {
      return (this.activeVersion?.outline?.intent || this.activeVersion?.material) || null;
    },
    get correctedImageText() {
      return this.turns.findLast(turn => turn.image_correction)?.image_text || "";
    },
    speechChanges(section) {
      const edits = [], items = [];
      for (const [i, field] of [...section.querySelectorAll("input")].entries()) {
        const name = field.value.trim();
        const row = this.sourceReading.lines[i];
        if (!name) {
          this.speechNotice = "第 "+(i+1)+" 句还没填发言人。";
          field.focus();
          this.logAction("speech_blank", [i+1]);
          return;
        }
        const audit = this.authorReview?.speech?.[i];
        const actual = this.outline?.events[audit?.event-1];
        if (name !== row.speaker || (actual?.text === row.text && actual.actor !== name)) {
          items.push(i+1);
          edits.push("把第 "+(i+1)+" 句“"+row.text+"”的发言人改为"+name+"，保留原场景和发声方式。");
        }
      }
      if (!edits.length) {
        this.speechNotice = "发言人没有变化，无需重复确认。只改台词可在当前剧情中点「改台词」。";
        this.logAction("speech_unchanged");
        return;
      }
      this.speechNotice = "已写入 "+edits.length+" 处修改意见。请在右侧点「修改剧情」后查看新稿。";
      this.addFeedback(edits.join("\n"), "speech_written", items);
    },
    get reviewItem() {
      return this.draft ? (this.proposal || this.draft) : (this.storyProposal?.assistant || this.turns.at(-1));
    },
    get authorReview() {
      const report = this.reviewItem?.authorReview;
      return report?.stage === "camera" && report.target !== this.target ? null : report;
    },
    get keptReviews() {
      return this.draft ? [] : this.displayOutline?.intent?.kept_reviews || [];
    },
    async keepReview(issue, undo=false) {
      if (this.busy || this.draft || this.storyProposal || this.reviewPending === this.reviewItem) return;
      const item = this.reviewItem;
      const resume = this.canResume;
      this.busy = "正在记录选择…";
      this.chatError = "";
      try {
        const result = await api.post("/api/scripts/review", {...this.replayInfo, stage:"keep_review",
          outline:item.outline, choice:undo ? {undo:issue.key} : issue});
        if (this.reviewItem !== item) return;
        const intent = result.outline.intent;
        // This decision annotates the current revision. It doesn't create a new draft.
        item.outline.intent = item.material = intent;
        if (resume) {
          this.parked.basis = this.storyKey;
          for (const board of [this.parked.draft, this.parked.proposal, this.parked.previous]) {
            if (board) board.author_intent = {...(board.author_intent || intent), kept_reviews:intent.kept_reviews};
          }
        }
        if (undo) {
          const matches = item.authorReview?.checks?.filter(c => c.kept === issue.key) || [];
          for (const prior of matches) {
            prior.status = prior.previous_status;
            delete prior.kept;
            delete prior.previous_status;
          }
          if (!matches.length) this.reviewStoryOrBoard();
        } else {
          issue.previous_status = issue.status;
          issue.kept = result.decision;
          issue.status = "kept";
        }
        this.stashChat();
      } catch (error) { this.chatError = error.message; }
      finally { this.busy = ""; }
    },
    get reviewIssues() {
      const issues = (this.authorReview?.checks || []).filter(c => ["issue", "ask"].includes(c.status));
      const o = this.displayOutline;
      // A line with nothing to pronounce needs an author choice even before the review arrives.
      if (!this.draft && o?.events?.some(unpronounceableDialogue)) {
        for (const block of sceneTimeline(o.events, o.setting, o.scenes, o.roles, o)) {
          for (const row of block.events) {
            if (!unpronounceableDialogue(row) || issues.some(c => c.marks && c.event === row.sourceIndex)) continue;
            issues.push({status:"ask", marks:true, event:row.sourceIndex, actor:row.actor, source:row.text,
              location:"第 "+block.act+" 幕第 "+row.number+" 条",
              note:row.actor+"的「"+row.text+"」只演反应，还是要说出一句话？"});
          }
        }
      }
      return issues;
    },
    locateReview(issue) {
      const panel = this.draft ? this.$refs.chatPreview : this.$refs.currentStory;
      if (!panel || !Number.isInteger(issue.event) || issue.event < 1) return;
      const rows = panel.querySelectorAll('[data-source-index="'+issue.event+'"]');
      const target = Array.from(rows).find(r => r.dataset.entry === String(issue.entry)) || rows[rows.length-1];
      if (!target) return;
      target.focus({preventScroll:true});
      target.scrollIntoView({block:"center", inline:"nearest"});
      for (const row of rows)
        row.animate([{backgroundColor:"rgba(139,204,82,.28)",offset:0.65},{backgroundColor:"transparent"}], 2400);
    },
    get reviewStatus() {
      const issues = this.reviewIssues;
      if (!issues.length && (this.authorReview?.error || this.authorReview?.incomplete || !this.authorReview)) return "";
      if (this.draft) return issues.length ? "有 " + issues.length + " 条拍法建议，可按需采纳。" : "当前拍法可以继续。";
      if (issues.some(i => i.marks)) return "有台词只有标点，请先选演法。";
      if (issues.some(i => i.status === "issue" && i.source)) return "说话人与原文不一致，请核对。";
      if (issues.length) return "有 " + issues.length + " 处供核对，可按当前剧情继续。";
      if (this.authorReview?.partial) return "已核对部分改稿记录，可以继续。";
      if (this.keptReviews.length) return "已按你的选择保留原稿，可以继续。";
      return "剧情核对通过。";
    },
    lineEdit: null,
    beginLine(index, act, number) {
      const row = this.outline?.events[index-1];
      if (this.busy || this.storyProposal || this.draft || !row) return;
      const mode = row.staging?.mode || row.type;
      const hint = mode === "fantasy" ? "保留幻想场景，角色只在幻想中开口。" :
                   mode === "voiceover" ? "保留画外心声，角色在画面里不开口。" : "保留说话人、场景和原来的演法。";
      this.lineEdit = {label:"第 "+act+" 幕第 "+number+" 条 · "+row.actor, hint, text:row.text, error:"",
        choice:{event:index, type:row.type, actor:row.actor, source:row.text, mode}};
      this.$nextTick(() => {
        this.$refs.lineDialog.showModal();
        this.$refs.lineDialog.querySelector("textarea")?.select();
      });
    },
    async saveLine() {
      const edit = this.lineEdit;
      if (edit && await this.applyReading("edit_line", {...edit.choice, text:edit.text.trim()})) {
        this.$refs.lineDialog.close();
        this.revealRevision();
      }
    },
    confirmReading(issue, type, text, retain=false) {
      if (!text?.trim()) return;
      return this.applyReading("confirm_reading", retain ? issue.retain :
        {event:issue.event, actor:issue.actor, source:issue.source, type, text:text.trim()});
    },
    async applyReading(stage, choice) {
      if (this.busy || this.storyProposal || this.draft) return;
      this.busy = "chat";
      this.chatError = "";
      try {
        const data = await api.post("/api/scripts/review", {...this.replayInfo, stage, outline:this.outline, choice});
        this.turns = [...this.turns, {role:"user",actionRepair:true,content:data.evidence},
          {role:"assistant",content:data.reply,namedRoles:true,outline:data.outline,material:data.outline.intent}];
        this.synopsis = data.reply;
        this.stashChat();
        this.reviewStoryOrBoard();
        return true;
      } catch (error) {
        if (this.lineEdit) this.lineEdit.error = error.message;
        else this.chatError = error.message;
      }
      finally { this.busy = ""; }
    },
    fitWriter() {
      const panel = this.$refs.writerPanel;
      if (!panel || !(this.draft || this.synopsis)) return;
      const top = Math.max(14, panel.getBoundingClientRect().top);
      panel.style.setProperty("--writer-inset", Math.ceil(top + 14) + "px");
    },
    followChat: true,
    scrollChat(force=false) {
      if (force) this.followChat = true;
      this.$nextTick(() => {
        const box = this.$refs.dialogBody;
        if (!box || (!this.draft && !this.pendingTurn) || !this.followChat) return;
        box.scrollTop = box.scrollHeight;
      });
    },
    readableReply(text) {
      return text.replace(/^#{1,6}\s+/gm, "").replace(/\*\*([^*]+)\*\*/g, "$1")
        .replace(/^\s*[-*] /gm, "• ");
    },
    get canPreviewReview() {
      if (this.proposal) return false;
      return this.draft ? Object.keys(this.authorReview?.plan || {}).length > 0
        : this.reviewIssues.some(c => c.fix && c.repair === "action");
    },
    reviewHistory(limit = 40) {
      const turns = this.storyProposal?.user ? [...this.turns, this.storyProposal.user, this.storyProposal.assistant] : this.turns;
      const history = turns.length > limit ? [...turns.slice(0, 2), ...turns.slice(2 - limit)] : turns;
      return history.map(({authorReview, material, draftNote, ...turn}) => turn);
    },
    async reviewStoryOrBoard() {
      const item = this.reviewItem;
      if (!item || (!item.json && !item.outline)) return;
      const seq = ++this.reviewSequence;
      this.reviewPending = item;
      const current = () => seq === this.reviewSequence && this.reviewPending === item && this.reviewItem === item;
      try {
        const result = await api.post("/api/scripts/review", item.json
          ? this.cameraRequest(item, this.target)
          : {...this.replayInfo, stage: "story", outline: item.outline, messages: this.reviewHistory(42)});
        const total = this.turns.length + (this.storyProposal?.user ? 2 : 0);
        if (!item.json && total > 42) {
          result.partial = true;
          for (const check of result.checks) {
            if (check.turn > 1) check.turn += (total - 42) / 2;
          }
          result.warning = [result.warning,"本次仅核对首轮与最近 20 轮要求。"].filter(Boolean).join(" ");
        }
        if (current()) item.authorReview = result;
      } catch (error) {
        if (current()) item.authorReview = {error: error.message, trace_id:error.traceId};
      } finally {
        if (current()) this.stashChat();
        if (seq === this.reviewSequence && this.reviewPending === item) {
          this.reviewPending = null;
          if (this.turns.length > this.discussionStart) this.scrollChat();
        }
      }
    },
    async previewTiming(option) {
      if (!this.draft || this.busy || this.proposal) return;
      this.busy = "正在预览拍法…";
      this.chatError = "";
      try {
        await this.previewDirectorPlan(option.plan, "");
        this.target = "";
        this.stashChat();
        this.reviewStoryOrBoard();
        this.$nextTick(() => this.$refs.timingDiff?.scrollIntoView({block:"nearest"}));
      } catch (error) {
        this.chatError = "这份拍法暂时无法预览，当前稿未变。"+error.message;
      } finally { this.busy = ""; }
    },
    async previewDirectorPlan(plan, target) {
      const source = this.draft;
      const data = await api.post("/api/scripts/auto", {
        mode:"revise", base_asset:source.json, discussion:{target, director_plan:plan, shot_pairs:source.shot_pairs},
      });
      if (source !== this.draft || this.proposal) throw new Error("分镜已变化，请重新选择。");
      data.author_intent ??= source.author_intent;
      data.slow_events ??= source.slow_events;
      this.proposal = data;
    },
    async previewReview(issue) {
      if (this.busy || this.message.trim() || this.attachment || !(issue?.fix || this.canPreviewReview)) return;
      const report = this.authorReview;
      if (report) delete report.previewNotice;
      if (issue && issue.repair !== "action")
        return this.sendChat(issue.location+"，"+issue.fix+" 其余剧情保持不变。");
      this.busy = this.draft ? "draft" : "正在预览动作修订…";
      this.chatError = "";
      try {
        if (this.draft) {
          await this.previewDirectorPlan(report.plan, report.target);
        } else {
          const fixes = (issue ? [issue] : this.reviewIssues.filter(c => c.fix && c.repair === "action"))
            .map(c => c.location + "，" + c.fix);
          const user = {role:"user", content:"按原素材和已确认要求，仅修正以下问题。逐字保留所有对白和心声、说话人及顺序。语气和同步表演随本人对白修订，不能在台词里添加标注。其他内容保持原样。\n" + fixes.join("\n")};
          const result = await api.post("/api/scripts/review", {
            ...this.replayInfo, stage: "repair_actions", outline: this.reviewItem.outline, instruction: user.content, messages: this.reviewHistory(42),
          });
          if (!result.outline || !result.reply) throw new Error("未收到完整的剧情修订，已保留当前稿。");
          this.storyProposal = {user:this.storyProposal?.user, actionInstruction:fixes.join("\n"),
            assistant:{role:"assistant", content:result.reply,
            namedRoles:true, outline:result.outline}};
        }
        this.stashChat();
        this.reviewStoryOrBoard();
      } catch (error) {
        if (this.draft) this.chatError = error.message;
        else this.previewFailed(report, error);
      } finally {
        this.busy = "";
      }
    },
    previewFailed(report, error) {
      if (!report || report !== this.authorReview) return;
      report.previewNotice = "这条建议暂时无法预览，剧情没有改动。可以继续使用当前稿。"
        + (error.traceId ? "（排查编号 " + error.traceId.slice(0,12) + "）" : "");
    },
    decideStoryProposal(accept) {
      if (!this.storyProposal || this.busy) return;
      this.logAction(accept ? "proposal_accepted" : "proposal_dismissed");
      if (accept) {
        const {assistant} = this.storyProposal;
        const user = this.storyProposal.user || {role:"user", actionRepair:true, content:this.storyProposal.beat ?
          "采纳当前建议稿的节拍安排，保留其他内容。" : this.storyProposal.actionInstruction || "采纳当前建议稿的动作修订，保留其他内容。"};
        this.turns = [...this.turns, user, assistant];
        this.synopsis = assistant.content;
      }
      this.storyProposal = null;
      this.stashChat();
    },
    chatDelivery: null,
    keptTiming: {},
    get timingIssues(){
      return (this.chatDelivery?.checks || []).filter(c=>c.code==="frame_range" && c.frames);
    },
    get otherChecks(){
      const d=this.chatDelivery;
      return d && {...d, checks:(d.checks||[]).filter(c=>c.level!=="info" && (c.code!=="frame_range" || !c.frames))};
    },
    timingTitle(mode){
      return {tight:"一镜拍完",video_only:"接着上个画面拍",hard_cut:"切到下一镜"}[mode];
    },
    timingDetail(option){
      if(option.mode==="tight")return "缩短到 "+option.seconds[0]+" 秒，不换镜头，表演会更紧凑。";
      const quote=option.after.length>26 ? "…"+option.after.slice(-25) : option.after;
      const change=option.mode==="video_only"?"沿用之前的画面，动作更连贯。":"重新取景，人物位置可能变化。";
      return "在「"+quote+"」后分开，前后约 "+option.seconds.join(" 秒和 ")+" 秒。"+change;
    },
    deliveryError: "",
    deliveryVersion: 0,
    get reviewBoard() { return this.styledBoard((this.proposal || this.draft)?.json || null); },
    async checkDelivery(board, item=this.reviewItem) {
      const version = ++this.deliveryVersion;
      this.chatDelivery = null;
      this.keptTiming = {};
      this.deliveryError = "";
      if (!board) return;
      try {
        const result = await api.post("/api/scripts/validate", { json: board, slow_events:item?.slow_events });
        if (version !== this.deliveryVersion) return;
        this.chatDelivery = result.delivery || null;
        if (!this.chatDelivery) this.deliveryError = result.errors?.[0] || result.review_notes?.[0] || "未取得导演核对结果";
      } catch (error) {
        if (version === this.deliveryVersion) this.deliveryError = error.message;
      }
    },
    previous: null,
    draftName: "",
    lookChoice: null,
    get visualStyle(){
      return this.lookChoice ?? this.outline?.intent?.visual_style ?? "";
    },
    styledBoard(board){
      const look=this.visualStyle;
      if(!board || !look || !Object.hasOwn(looks,look))return board;
      return {...board,look,execution:{...board.execution,look:looks[look]}};
    },
    styleId: "",
    styleNote: "",
    directStory: true,
    series: null,

    get choosingStyle() {
      return !this.draft && !this.turns.length && (!!this.message.trim() || !!this.attachment);
    },
    get segments() {
      return this.message.replace(/[\u200b-\u200d\ufeff]/g, "").split(/\r?\n/).map(x => x.trim()).filter(Boolean);
    },
    get suggestedStyle() {
      return this.attachment ? "auto" : scriptStyleFor(this.segments.join("\n"));
    },
    get chosenStyle() {
      return this.styleId || this.suggestedStyle;
    },
    get styleOptions() {
      const first = this.suggestedStyle;
      const ids = first === "solo" ? ["solo","duo","scene","dialogue","voice","auto","custom"]
        : [...new Set([first,"dialogue","scene","voice","solo","duo","auto","custom"])];
      return ids.map(id => ({id, name: SCRIPT_STYLES[id][0]}));
    },
    get styleDescription() {
      return SCRIPT_STYLES[this.chosenStyle][1];
    },
    get styleSummary() {
      const selected = this.turns[0]?.performance;
      return selected ? SCRIPT_STYLES[selected.mode][0] + (selected.note ? " · " + selected.note : "") : "";
    },

    async readMaterial() {
      if (this.busy || !this.attachment) return;
      this.busy = "reading";
      this.chatError = "";
      try {
        const data = await api.post("/api/scripts/chat", {
          ...this.replayInfo, mode: "read_material", image: await blobToDataUrl(this.attachment),
        });
        const next = [data.image_text, this.message.trim()].filter(Boolean).join("\n");
        if (!data.image_text || next.length > 6000) throw new Error("未能读入图片，请检查素材和文字长度。");
        this.message = next;
        this.clearPhoto();
        this.sourcePhoto = this.pendingPhoto;
        this.pendingPhoto = "";
        this.removeAttachment();
        this.stashChat();
      } catch (error) {
        this.chatError = error.message;
      } finally {
        this.busy = "";
      }
    },

    splitStories() {
      if (this.busy || this.attachment || this.series || this.segments.length < 2) return;
      this.series = {index: 0, items: this.segments.map(message =>
        ({message, styleId: this.styleId, styleNote: this.styleNote, directStory:this.directStory}))};
      this.restoreStory(this.series.items[0]);
      this.stashChat();
    },
    switchStory(index) {
      if (this.busy || this.attachment || !this.series || !this.series.items[index]) return;
      this.series.items[this.series.index] = this.storyState();
      this.series.index = index;
      this.restoreStory(this.series.items[index]);
      this.stashChat();
    },

    get cacheKey() {
      return this.chatSeed ? SCRIPT_CHAT_CACHE + ":" + this.chatSeed.name : SCRIPT_CHAT_CACHE;
    },

    init() {
      this.$watch("reviewBoard", board => this.checkDelivery(board));
      this.$watch("outline", () => { this.speechNotice = ""; });
      this.$watch("storyProposal", proposal => { if (proposal) this.revealRevision(); });
      try {
        cacheKey = this.cacheKey;
        this.recordStory = allowReplay && localStorage.getItem("mie-story-record") !== "0";
        snapshot = localStorage.getItem(cacheKey);
        let saved = JSON.parse(snapshot || "{}");
        if (this.chatSeed && JSON.stringify(this.chatSeed) !== JSON.stringify(saved.seed)) saved = {};
        this.series = saved.series || null;
        this.restoreStory(this.series ? this.series.items[this.series.index] : saved);
      } catch {
        this.chatError = "读不到上次的对话。";
      }
    },

    restoreStory(saved) {
      this.unapplied = saved.unapplied || null;
      this.replayId = saved.replayId || newId();
      this.speechNotice = "";
      this.clearPhoto();
      this.removeAttachment();
      this.storyTrace = saved.storyTrace || "";
        this.reviewPending = null;
        this.storyProposal = saved.storyProposal || null;
        this.chatError = "";
        this.lookChoice = saved.lookChoice==="" || Object.hasOwn(looks,saved.lookChoice) ? saved.lookChoice : null;
        this.styleId = Object.hasOwn(SCRIPT_STYLES, saved.styleId) ? saved.styleId : "";
        this.styleNote = saved.styleNote || "";
        this.directStory = saved.directStory !== false;
        this.turns = saved.turns || [];
        this.synopsis = saved.synopsis || "";
        this.discussionStart = saved.discussionStart || 0;
        this.message = saved.message || "";
        this.parked = saved.parked || null;
        this.draft = saved.draft || (this.chatSeed && !this.parked ? this.seedDraft() : null);
        if (!this.draft && !Object.hasOwn(saved, "synopsis")) {
          this.turns.forEach(turn => { if (turn.role === "assistant") turn.legacyReading = true; });
        }
        this.draftName = saved.draftName || this.draft?.json.name || "";
        this.proposal = saved.proposal || null;
        this.quickOpen = false;
        this.previous = saved.previous || null;
        this.target = saved.target || "";
        this.draftAt = saved.draftAt || 0;
    },

    storyState() {
        return {
          unapplied: this.unapplied ? {text:this.unapplied.text, trace:this.unapplied.trace} : null,
          styleId: this.styleId, styleNote: this.styleNote, directStory:this.directStory, lookChoice:this.lookChoice,
          seed: this.chatSeed, target: this.target, proposal: this.proposal, parked: this.parked,
          storyProposal: this.storyProposal,
          replayId:this.replayId, storyTrace: this.storyTrace,
          previous: this.previous, draftName: this.draftName,
          synopsis: this.synopsis, discussionStart: this.discussionStart,
          turns: this.turns, message: this.message, draft: this.draft, draftAt: this.draftAt,
        };
    },

    finishChat() {
      finished = true;
      this.reviewPending = null;
      try {
        if (localStorage.getItem(cacheKey) !== snapshot) return;
        if (this.series) {
          const {items,index} = this.series;
          items[index] = {saved:true};
          const next = items.findIndex(item => !item.saved);
          if (next >= 0) {
            localStorage.setItem(cacheKey, JSON.stringify({series:{items,index:next}}));
            return;
          }
        }
        localStorage.removeItem(cacheKey);
      } catch { /* The script itself is already saved. */ }
    },

    stashChat() {
      if (finished) return;
      try {
        const state = this.storyState();
        if (this.series) this.series.items[this.series.index] = state;
        const value = JSON.stringify(this.series ? {series: this.series} : state);
        localStorage.setItem(cacheKey, value);
        snapshot = value;
      } catch {
        this.chatError = "浏览器暂存空间不足。当前对话仍可继续使用。";
      }
    },

    resetChat() {
      if (this.busy || !window.confirm(this.series ? "开始新对话？所有分条草稿将清空，已保存的资产不受影响。" : "开始新对话？本次对话和对话中的草稿将清空。")) return;
      this.styleId = this.styleNote = "";
      this.directStory = true;
      this.lookChoice = null;
      this.storyTrace = "";
      this.replayId = newId();
      this.unapplied = null;
      this.series = null;
      this.reviewPending = this.storyProposal = null;
      this.turns = [];
      this.synopsis = "";
      this.discussionStart = 0;
      this.message = "";
      this.clearPhoto();
      this.removeAttachment();
      this.draft = this.chatSeed ? this.seedDraft() : null;
      this.draftName = this.draft?.json.name || "";
      this.target = "";
      this.proposal = this.previous = null;
      this.parked = null;
      this.quickOpen = false;
      this.draftAt = 0;
      this.chatError = "";
      this.stashChat();
    },

    pickChatImage(event) {
      const file = event.target.files[0];
      event.target.value = "";
      this.attachImage(file);
    },

    pasteImage(event) {
      const image = Array.from(event.clipboardData?.files || []).find(f => f.type.startsWith("image/"));
      if (image) { event.preventDefault(); this.attachImage(image); }
    },

    attachImage(file) {
      if (!file) return;
      if (!file.type.startsWith("image/") || file.size > 8 * 1024 * 1024) {
        this.chatError = "请选择 8 MB 以内的图片。";
        return;
      }
      this.removeAttachment();
      this.pendingPhoto = URL.createObjectURL(file);
      this.attachment = file;
      this.chatError = "";
    },

    focusShot(shot) {
      this.target = shot?.id || "";
      this.quickOpen = false;
      this.chatError = "";
      this.stashChat();
      this.$refs.composer.focus({preventScroll: true});
    },

    get selectedShot() {
      return this.draft?.json.shots.find(s => s.id === this.target);
    },

    get reviewShots() {
      const shots = storyboardPreview(this.reviewBoard, this.reviewItem?.shot_pairs).shots;
      shots.forEach(shot => {
        const speakers = new Set(shot.events.filter(e => e.type === "dialogue").map(e => e.actor));
        shot.silent = shot.cast.filter(r => !speakers.has(r.name)).map(r => r.name);
      });
      return shots;
    },

    get cutOptions() {
      const shot = this.reviewShots.find(s => s.id === this.target);
      return (shot?.scenes || []).flatMap(block => block.events.map(e => ({
        id: e.eventId,
        label: "第 " + block.act + " 幕第 " + (e.performanceNumber || e.number) + " 条前 · " + e.text.slice(0,16),
      }))).slice(1);
    },

    get pairRoles() {
      const shot = this.reviewShots.find(s => s.id === this.target);
      const ids = shot?.events.find(e => e.eventId === this.quick.event)?.inFrame || [];
      return (this.reviewBoard?.roles || []).filter(r => ids.includes(r.id));
    },

    loadCut(id) {
      const pair = this.draft.shot_pairs?.[id];
      this.quick.cut = this.selectedShot?.camera_cuts?.find(c => c.before_event === id)?.framing || "close_up";
      Object.assign(this.quick, {left:pair?.left || "", right:pair?.right || "", behind:pair?.behind || ""});
    },

    toggleCamera() {
      this.quickOpen = !this.quickOpen;
      if (this.quickOpen) this.quick = {
        ...this.draft.json.camera, seconds: this.selectedShot?.duration_seconds.toFixed(2),
        event: "", cut: "close_up", left:"", right:"", behind:"", connection: this.selectedShot?.connection?.mode || "",
      };
      this.chatError = "";
    },

    async previewCamera() {
      if (this.busy || this.proposal || !this.quickOpen || !this.draft) return;
      const {framing, movement, perspective, seconds, event, cut} = this.quick;
      const shot = this.selectedShot;
      const board = this.draft.json;
      const plan = {};
      if (!shot || board.shots.length === 1) plan.camera = {framing, movement, perspective};
      if (shot) {
        const mode = this.quick.connection;
        if (mode && mode!==shot.connection?.mode) {
          const reason = {hard_cut:"画面与声音都重新开始。",video_only:"接住上一镜的动作，声音重新开始。",
            audio_only:"画面切换，声音接着上一镜。",audio_video:"延续上一镜的画面和原声。"}[mode];
          plan.connections = [{shot:board.shots.findIndex(s=>s.id===this.target)+1,connection:{mode,reason}}];
        }
        if (Number(seconds) !== Number(shot.duration_seconds.toFixed(2))) {
          plan.timing = [{shot: board.shots.findIndex(s => s.id === this.target) + 1, seconds: Number(seconds)}];
        }
        if (event) plan.cuts = [{event: board.shots.flatMap(s => s.events).findIndex(e => e.id === event) + 1, framing: cut || null}];
        if (event && cut === "two_shot") {
          const {left, right, behind} = this.quick;
          if ((left || right) && (!left || !right || left === right)) {
            this.chatError = "请选择两位不同的在场人物，或把两侧都留给导演安排。";
            return;
          }
          plan.cuts[0].pair = left ? {left, right, behind} : null;
        }
      }
      this.busy = "draft";
      this.chatError = "";
      try {
        await this.previewDirectorPlan(plan, this.target);
        this.quickOpen = false;
        this.stashChat();
        this.$nextTick(() => this.$refs.chatPreview?.scrollIntoView({block: "start"}));
      } catch (error) {
        this.chatError = error.message;
      } finally {
        this.busy = "";
      }
    },

    get previousSynopsis() {
      if (this.draft || !this.synopsis || this.turns.at(-1)?.content !== this.synopsis) return "";
      const previous = this.turns.at(-3);
      return previous?.role === "assistant" && !previous.legacyReading ? previous.content : "";
    },

    get outline() {
      return this.turns.at(-1)?.outline || null;
    },

    undoSynopsis() {
      const previous = this.previousSynopsis;
      if (this.busy || this.storyProposal || !previous) return;
      this.logAction("undo");
      const request = this.turns.at(-2);
      if (!this.message.trim() && !request.actionRepair) {
        this.message = [request.content, !request.image_correction && request.image_text].filter(Boolean).join("\n");
      }
      this.turns = this.turns.slice(0, -2);
      this.synopsis = previous;
      this.chatError = "";
      this.stashChat();
    },

    get rowBoundary() {
      const o=this.outline;
      if (!o || this.draft || this.storyProposal || !this.message.includes("条")) return null;
      const match=/(?:第\s*([\d一二三四五六七八九十]+)\s*幕\s*)?第\s*([\d一二三四五六七八九十]+)\s*条\s*(?:之后|以后)/u.exec(this.message);
      if (!match) return null;
      const ordinal = s => {
        if (Number(s)) return Number(s);
        const digit = c => "零一二三四五六七八九".indexOf(c);
        if (!s.includes("十")) return digit(s);
        const [a,b]=s.split("十");
        return (a ? digit(a) : 1)*10 + (b ? digit(b) : 0);
      };
      const rows=sceneTimeline(o.events,o.setting,o.scenes,o.roles,o).flatMap(block =>
        outlineReadingGroups(block.events).flatMap(g => g.events.map(e=>({
          act:block.act, number:e.number, text:e.text, actor:g.actor,
        }))));
      const hits=rows.filter(r=>r.number===ordinal(match[2]) && (!match[1] || r.act===ordinal(match[1])));
      if (hits.length!==1) return null;
      const index=rows.indexOf(hits[0]);
      if (!rows[index+1]) return null;
      return {start:match.index,end:match.index+match[0].length, choices:rows.slice(index,index+2)};
    },
    specifyStart(row) {
      const range=this.rowBoundary;
      if (!range || this.busy) return;
      const prefix=this.message.slice(0,range.start);
      this.message=prefix+(prefix.endsWith("从")?"":"从")+"第"+row.act+"幕第"+row.number+"条开始"+this.message.slice(range.end);
      this.stashChat();
      this.$refs.composer.focus();
    },
    async sendChat(previewInstruction="") {
      const text = previewInstruction || this.message.trim();
      const attachment = this.attachment;
      const resume = !this.draft && !this.synopsis && this.turns.length > 0;
      if (this.busy || this.storyProposal || (!text && !attachment && !resume)) return;
      this.chatError = "";
      this.busy = "chat";
      const user = { role: "user", content: (this.target ? "分镜 " + this.target + "：" : "") +
        (text || (attachment ? "请根据这张素材图写作。" : "请把前面的素材整理成剧本梗概。")) };
      if (this.choosingStyle) user.performance = {mode: this.chosenStyle, note: this.styleNote.trim(), direct:this.directStory};
      const original = this.message;
      const previewReport = previewInstruction && this.authorReview;
      this.message = "";
      this.pendingTurn = user.content;
      this.speechNotice = "";
      const stopProgress = this.draft ? null : this.watchStory(!!attachment);
      this.scrollChat(true);
      try {
        const history = this.draft ? this.turns.slice(this.draftAt).slice(-40) : this.reviewHistory();
        const request = {
          mode: this.draft ? "discuss" : "synopsis",
          ...(!this.draft ? {...this.replayInfo, trace_id:this.storyTrace} : {}),
          ...(!this.draft && (this.arrangeBeats || this.outline?.event_beats) ? {arrange_beats:true} : {}),
          messages: [...history, user],
          board_context: this.draft ? JSON.stringify({
            允许修改剧情: false,
            camera: this.reviewBoard.camera,
            look: this.reviewBoard.look,
            setting: this.reviewBoard.setting,
            participants: this.reviewBoard.action_participants,
            event_beats: this.reviewBoard.event_beats,
            sustained_actions: this.reviewBoard.sustained_actions,
            beat_pauses: this.reviewBoard.beat_pauses,
            staging: this.reviewBoard.thought_staging,
            roles: this.reviewBoard.roles.map(({id,name,presence}) => ({id,name,presence})),
            locations: this.reviewBoard.event_locations,
            已确认演法: (this.reviewItem.author_intent || this.outline?.intent)?.directives?.filter(d => d.confirmation).map(d => d.evidence),
            shots: this.reviewBoard.shots.filter(s => !this.target || s.id === this.target).map((shot,index) => ({
              ...shot, 镜号: this.target ? this.reviewBoard.shots.indexOf(shot)+1 : index+1,
              events: shot.events.map(({text,...event}) => ({
                双人景构图: this.reviewItem.shot_pairs?.[event.id]
                  ? shotPairLabel(this.reviewBoard.roles, this.reviewItem.shot_pairs[event.id]) : undefined,
                ...event, [event.type === "dialogue" ? "台词" : "无声表演"]:text,
              })),
            })),
          }) : undefined,
          image: attachment ? await blobToDataUrl(attachment) : undefined,
        };
        let result;
        if (!this.draft && (!history.length || this.outline)) {
          this.busy = "understand";
          const first = await api.post("/api/scripts/chat", {...request,phase:"understand"});
          if (first.reply) result = first;
          else {
            if (!first.material) throw new Error("未能核对素材，请重试。");
            request.messages = [...history, {...user,reading:first.material,image_text:first.image_text,
              ...(first.use_source ? {use_source:true} : {}),
              ...(first.reuse_cast ? {reuse_cast:true} : {})}];
            delete request.image;
          }
        }
        this.busy = "chat";
        if (!this.draft) { this.storyStage = "cast"; this.storyAttempt = 1; }
        result ??= await api.post("/api/scripts/chat", request);
        if (!result.reply) throw new Error("没有收到助手回复。");
        this.unapplied = null;
        const assistant = {role:"assistant", content:result.reply, namedRoles:!this.draft,
          ...(this.draft ? {discussion:true, storyRequest:result.story_request} : {}),
          ...(result.material ? {material:result.material} : {}),
          ...(result.outline ? {outline:result.outline, draftNote:result.review_warning} : {})};
        if (previewInstruction || result.timing_conflicts?.length) {
          if (!result.outline) throw new Error("未能生成预览，原稿已保留。");
          if (result.image_text) user.image_text = result.image_text;
          if (result.image_correction) user.image_correction = true;
          this.storyProposal = {user, assistant, conflicts:result.timing_conflicts};
          if (!previewInstruction) {
            this.message = "";
            this.removeAttachment();
          }
          this.stashChat();
          this.reviewStoryOrBoard();
          return;
        }
        this.beatIndex = this.beatEnd = 1;
        if (!this.draft) {
          if(result.outline?.intent?.style_evidence && result.outline.intent.style_evidence !== this.outline?.intent?.style_evidence)
            this.lookChoice=null;
          this.synopsis = result.reply;
        }
        if (result.image_text) user.image_text = result.image_text;
        if (result.image_correction) user.image_correction = true;
        this.pendingTurn = "";
        this.turns = [...this.turns, user, assistant];
        this.message = "";
        if (!history.length && !this.draft && this.pendingPhoto) {
          this.clearPhoto();
          this.sourcePhoto = this.pendingPhoto;
          this.pendingPhoto = "";
        }
        this.removeAttachment();
        this.stashChat();
        if (!this.draft && result.outline) this.reviewStoryOrBoard();
        if (!this.draft) this.revealRevision();
        this.scrollChat();
      } catch (error) {
        if (previewReport && !this.draft) {
          this.previewFailed(previewReport, error);
          return;
        }
        if (!this.draft && this.outline && !previewInstruction) {
          // Unapplied text must not block production or enter the confirmed history.
          this.unapplied = {text:original, file:attachment, trace:error.traceId?.slice(0,12)};
          this.removeAttachment();
          this.stashChat();
          return;
        }
        this.message = original;
        this.chatError = error.message + (error.traceId ? "（排查编号 " + error.traceId.slice(0,12) + "）" : "");
      } finally {
        stopProgress?.();
        this.pendingTurn = "";
        this.busy = "";
      }
    },

    async checkRoleNames() {
      if (this.busy || this.draft || !this.synopsis) return false;
      const current = this.turns.at(-1);
      if (current?.namedRoles && current.content === this.synopsis) return true;
      this.busy = "names";
      this.chatError = "";
      try {
        const { reply } = await api.post("/api/scripts/chat", { mode: "role_names", synopsis: this.synopsis });
        if (!reply) throw new Error("没有收到整理后的梗概。");
        const same = reply === this.synopsis;
        if (same && current?.role === "assistant") current.namedRoles = true;
        if (!same) {
          this.turns = [...this.turns, {role: "user", content: "整理人物称呼，合并重复动作，保留原台词。"},
            {role: "assistant", content: reply, namedRoles: true}];
          this.synopsis = reply;
        }
        this.stashChat();
        return same;
      } catch (error) {
        this.chatError = error.message;
        return false;
      } finally {
        this.busy = "";
      }
    },

    get storyKey() {
      return JSON.stringify([this.synopsis, this.outline]);
    },
    get canResume() {
      return !!this.parked && this.parked.basis === this.storyKey;
    },
    get storyPending() {
      return !!(this.busy || this.storyProposal || this.message.trim() || this.attachment);
    },
    get defaultTitle() {
      return this.series ? "独立短片 " + (this.series.index + 1) : "对话草稿";
    },
    get pendingStoryRequest() {
      return this.draft && this.turns.length > this.draftAt && this.turns.at(-1)?.storyRequest;
    },
    returnToStory(request = "") {
      if (!this.draft || this.busy || this.attachment) return;
      const discussion = this.turns.slice(this.discussionStart);
      const offset = this.draftAt - this.discussionStart;
      this.turns = this.turns.slice(0, this.discussionStart);
      if (!this.turns.length) {
        // A saved asset has a board, but no chat history. Recover the cast and
        // event stream for editing without asking the model to retell it.
        const board = this.draft.json;
        const events = storyboardPreview(board).shots.flatMap(s => s.events.map(e => ({
          actor:e.actor, actors:e.actors, type:e.staging ? "thought" : e.type, text:e.text,
          location:e.location, staging:e.staging, delivery:e.delivery, during:e.during,
        })));
        const outline = {roles:board.roles, language:board.language, setting:board.setting || "", events,
          event_beats:board.event_beats, sustained_actions:board.sustained_actions, beat_pauses:board.beat_pauses};
        if (this.draft.author_intent?.kept_reviews?.length) {
          outline.intent = {lines:[], directives:[], kept_reviews:this.draft.author_intent.kept_reviews};
        }
        const scenes = [...new Map(events.filter(e=>e.location).map(e=>[e.location.name,e.location])).values()];
        if (scenes.length && scenes.every(s=>s.blocking)) outline.scenes = scenes;
        this.synopsis = events.map(e => e.actor + "：" + e.text).join("\n");
        this.turns = [{role:"user",content:"沿用已保存的剧本《"+board.name+"》。"},
                      {role:"assistant",content:this.synopsis,outline,namedRoles:true}];
      }
      this.synopsis ||= this.turns.at(-1)?.content || "";
      this.parked = {basis:this.storyKey, discussion, offset, message:this.message, target:this.target,
                     draft:this.draft, proposal:this.proposal, previous:this.previous};
      this.discussionStart = this.draftAt = 0;
      this.target = this.chatError = "";
      this.message = request;
      this.draft = this.proposal = this.previous = this.reviewPending = null;
      this.quickOpen = false;
      this.stashChat();
      this.showStage();
      if (request) this.$nextTick(() => this.$refs.composer.focus());
    },
    showStage() {
      this.$nextTick(() => this.$refs.steps.scrollIntoView({block:"nearest"}));
    },
    resumeBoard() {
      const saved = this.parked;
      this.discussionStart = this.turns.length;
      this.draftAt = this.discussionStart + saved.offset;
      this.turns = [...this.turns, ...saved.discussion];
      this.draft = saved.draft;
      this.proposal = saved.proposal;
      this.previous = saved.previous;
      this.target = saved.target;
      this.message = saved.message;
      this.parked = null;
      this.stashChat();
      if (!this.reviewItem.authorReview) this.reviewStoryOrBoard();
      this.showStage();
    },
    seedDraft() {
      const saved = this.isDirty || !this.editorOrigin ? null : this.editorAuthoring;
      return {json:this.chatSeed, notes:[], author_intent:saved?.intent, slow_events:saved?.slow_events, shot_pairs:saved?.shot_pairs};
    },
    cameraRequest(item, target) {
      return {stage:"camera", json:this.styledBoard(item.json), target,
        author_intent:item.author_intent || this.outline?.intent, slow_events:item.slow_events};
    },
    authoringRecord(item) {
      const review = item.authorReview;
      const whole = review?.stage === "camera" && !review.target && Array.isArray(review.checks);
      return {intent:item.author_intent || this.outline?.intent, slow_events:item.slow_events, shot_pairs:item.shot_pairs,
        camera:{incomplete:!whole || !!review.incomplete || !!review.error,
          checks:whole ? review.checks.map(({shot,note,fix})=>({shot,note,fix})) : []}};
    },
    async saveForApplication(result) {
      const json = {...this.styledBoard(result.json), name:this.draftName.trim() || result.json.name};
      if (!this.draft && this.parked) {
        this.busy = "正在检查拍摄时长…";
        await this.checkDelivery(json, result);
        if (this.timingIssues.length) {
          this.resumeBoard();
          return;
        }
      }
      // Persist only an available whole-board review. Saving never waits for an advisory model.
      this.busy = "正在保存剧本…";
      const confirmed = (result.author_intent || this.activeVersion?.outline?.intent)?.directives || [];
      const note = ["从对话起草", ...confirmed.filter(d=>d.confirmation).map(d=>d.evidence)].join("\n");
      const response = await this.persistScript(json, note, true, this.chatOrigin || null, this.authoringRecord(result));
      if (response) {
        this.finishChat();
        window.location.assign("/apply?script=" + encodeURIComponent(response.name));
      }
    },
    async applyBoard() {
      if (this.busy || this.proposal || !this.draft || !this.draftName.trim()) return;
      this.busy = "正在保存剧本…";
      this.chatError = "";
      try { await this.saveForApplication(this.draft); }
      catch (error) { this.chatError = error.message; }
      finally { this.busy = ""; }
    },
    async generateChatDraft(apply = false) {
      if (this.busy || this.storyProposal) return;
      if (!this.draft && (!this.synopsis || this.message.trim() || this.attachment)) return;
      if (!this.draft && this.reviewIssues.some(i => i.marks)) {
        this.chatError = "请先在剧情核对中选择标点的演法。";
        this.$refs.dialogBody.scrollTop = 0;
        this.$refs.writerPanel.scrollIntoView({block:"nearest"});
        return;
      }
      // A corrected legacy synopsis needs the author's confirmation before a board is generated.
      if (!this.draft && !this.turns.at(-1)?.namedRoles && !await this.checkRoleNames()) return;
      if (this.attachment) {
        await this.sendChat();
        if (this.chatError) return;
      }
      const instruction = this.message.trim();
      if (!instruction && (this.pendingStoryRequest || this.turns.length <= (this.draft ? this.draftAt : 0))) return;
      this.chatError = "";
      if (!this.draft && this.canResume && !apply) {
        this.resumeBoard();
        return;
      }
      this.applying = apply;
      this.busy = "draft";
      const original = this.message;
      if (this.draft) {
        this.pendingTurn = instruction;
        this.message = "";
        this.scrollChat(true);
      }
      const recent = this.turns.slice(this.draft ? this.draftAt : 0);
      const conversation = recent.map((turn) =>
        (turn.role === "user" ? "用户" : "助手建议") + "：" + turn.content).join("\n\n");
      const concept = !this.draft ? "把以下已确认的梗概写成分镜：\n" + this.synopsis
        + "\n\n参考素材与作者要求（保留原话；情节及修改以确认稿为准）：\n"
        + recent.filter(t => t.role === "user" || t.legacyReading)
          .map(t => [t.content, t.image_text].filter(Boolean).join("\n")).join("\n\n")
        : "根据以下对话写一版分镜。以用户最后确认的内容为准，保留用户要求锁定的台词和事件。"
        + "使用已识读的图片原文。助手额外提出的改编建议只有用户采纳时才视为已确认。\n\n" + conversation + "\n" + instruction
        + (this.target ? "\n只修改镜号 " + this.target + "。保留其他镜头及镜号，保持源文本和执行描述一致。" : "");
      try {
        if (apply && this.canResume) {
          if (!this.parked.proposal) await this.saveForApplication(this.parked.draft);
          return;
        }
        const data = await api.post("/api/scripts/auto", {
          mode: this.draft ? "revise" : this.outline ? "outline" : "concept",
          discussion: this.draft ? {
            turns: recent.slice(-40).map(({role, content}) => ({role, content})),
            instruction, target: this.target,
            shot_pairs: this.reviewItem?.shot_pairs,
            author_intent: this.reviewItem?.author_intent || this.outline?.intent,
          } : undefined,
          outline: this.draft ? undefined : this.outline || undefined,
          concept, name: this.reviewBoard?.name || this.draftName.trim() || this.defaultTitle,
          shot_count: this.target ? this.reviewBoard?.shots.length : 0,
          base_asset: this.reviewBoard,
          language: this.reviewBoard?.language || "zh",
          target_duration_seconds: this.reviewBoard?.target_duration_seconds,
          audio_mode: this.reviewBoard?.audio_mode || "generated",
        });
        this.pendingTurn = "";
        if (instruction) this.turns.push({role: "user", content: instruction},
          {role: "assistant", content: this.draft ? "已生成待审核的修改建议。" : "已生成分镜草稿。"});
        this.message = "";
        this.quickOpen = false;
        data.slow_events ??= this.reviewItem?.slow_events || this.outline?.slow_events;
        if (this.draft) {
          data.author_intent ??= this.reviewItem.author_intent;
          if (this.reviewBoard.shots.length !== data.json.shots.length) this.target = "";
          this.proposal = data;
          this.draftAt = this.turns.length;
          this.scrollChat();
        }
        else {
          this.draftName = this.draftName.trim() || data.json.name;
          if (apply) {
            // Retain the generated plan on cancel, save failure and browser Back.
            this.parked = {basis:this.storyKey, draft:data, proposal:null, previous:null,
                           discussion:[], offset:0, message:"", target:""};
            this.stashChat();
            await this.saveForApplication(data);
            return;
          }
          this.parked = null;
          this.draft = data;
          this.discussionStart = this.turns.length;
          this.draftAt = this.turns.length;
        }
        this.stashChat();
        this.reviewStoryOrBoard();
        if (!this.proposal) this.showStage();
      } catch (error) {
        this.message = original;
        this.chatError = error.message + (error.traceId ? "（排查编号 " + error.traceId.slice(0,12) + "）" : "");
      } finally {
        this.pendingTurn = "";
        this.busy = "";
        this.applying = false;
      }
    },

    get changedFields() {
      if (!this.proposal) return [];
      return [...new Set([...Object.keys(this.draft.json), ...Object.keys(this.proposal.json)])]
        .filter(k => JSON.stringify(this.draft.json[k]) !== JSON.stringify(this.proposal.json[k]));
    },

    get changes() {
      if (!this.proposal) return [];
      const summarize = (item) => storyboardPreview(item.json, item.shot_pairs).shots.map(s => ({
        id: s.id, index: s.index,
        text: [s.seconds.toFixed(1) + " 秒 · " + s.cameraLabel, [s.transition,s.connectionReason].filter(Boolean).join(" · "),
          s.cast.map(r => r.name + "（" + r.status + "）").join("、"),
          ...s.scenes.map(block => ["第 " + block.act + " 幕",block.title,block.composition,
            Object.entries(block.positions || {}).map(([n,p]) => n+" "+p).join("、")].filter(Boolean).join(" · ")),
          ...s.events.flatMap(e => [
            ...s.cameraCuts.filter(c => c.before_event === e.eventId).map(c => "镜头调度 · " + c.label),
            (e.actors?.join("、") || e.actor) + " · " + e.label + "：" + e.text,
          ])].join("\n")
      }));
      const old = summarize(this.draft), next = summarize(this.proposal);
      const ids = [...new Set([...next, ...old].map(s => s.id))];
      return ids.flatMap(id => {
        const a = old.find(s => s.id === id), b = next.find(s => s.id === id);
        if (a?.text === b?.text && a?.index === b?.index) return [];
        return [{id, label: b ? "分镜 " + b.index + (a && a.index !== b.index ? "（原第 " + a.index + " 镜）" : "") : "移除分镜 " + a.index,
          before: a?.text || "新增镜头", after: b?.text || "已移除"}];
      });
    },

    get proposalChangesStory() {
      // Browsers can restore a pending rewrite from the old combined editor.
      if (!this.draft || !this.proposal) return false;
      const story = board => JSON.stringify([
        board.roles.map(r => [r.id, r.name, r.presence]),
        board.shots.flatMap(s => s.events.map(e => [e.character, e.type, e.text,
          e.delivery?.text, e.during?.text, board.action_participants?.[e.id]])),
      ]);
      return story(this.draft.json) !== story(this.proposal.json);
    },
    decideRevision(accept) {
      if (!this.proposal || this.busy || (accept && this.proposalChangesStory)) return;
      if (accept) { this.previous = this.draft; this.draft = this.proposal; }
      this.proposal = null;
      this.quickOpen = false;
      this.target = "";
      this.draftAt = this.turns.length;
      this.stashChat();
    },

    undoRevision() {
      if (!this.previous) return;
      this.draft = this.previous;
      this.previous = null;
      this.quickOpen = false;
      this.draftAt = this.turns.length;
      this.target = "";
      this.stashChat();
    },

    openChatDraft() {
      if (this.busy || this.proposal || !this.draft || !this.confirmDiscard("打开对话草稿")) return false;
      const json = {...this.styledBoard(this.draft.json), name: this.draftName.trim() || this.draft.json.name};
      const confirmed = (this.draft.author_intent || this.outline?.intent)?.directives?.filter(d=>d.confirmation) || [];
      const note = [this.chatSeed ? "按对话修订" : "从对话起草", ...confirmed.map(d=>d.evidence)].join("\n");
      this.applyDraftResult(json, this.draft.notes, note, this.chatOrigin || null);
      this.editorAuthoring = this.authoringRecord(this.draft);
      this.authoringBasis = this.saveSnapshot();
      this.chatOpen = false;
      return true;
    },

    async finishDraft() {
      if (!this.draftName.trim()) return;
      if (this.openChatDraft() && await this.save()) this.finishChat();
    },

    openLockedIntake() {
      if (this.busy) return;
      this.startDraft("concept");
      this.intakeChoosePath("keep");
    },
  };
}
