/* 外壳：导航、ComfyUI 状态，和几个好几个页面都要用的小东西。
 *
 * 依赖的浏览器原生能力：fetch（网络）、Audio（声音试听）、
 * document.body.dataset（当前是哪一页）、localStorage（记住本机
 * 的选择）。
 *
 * 这里也放着剧本契约的固定词汇（事件名、说话动词）：剧本页和制作页
 * 都要说同一套话，放在一处才不会各说各的。
 */

/* ------------------------------------------------------------------ */
/* 统一的声音试听（U01）：同一时间只播一个样本，切角色/换文件即停。
 * 页面组件只调 preview.play(key, src) / preview.stop()，并读它的状态。 */
/* ------------------------------------------------------------------ */

const audioPreview = (() => {
  const element = new Audio();
  element.preload = "none";
  let currentKey = "";
  let listener = null;

  function notify() {
    if (listener) listener({
      key: currentKey,
      playing: !element.paused && !element.ended,
      position: element.currentTime || 0,
      duration: Number.isFinite(element.duration) ? element.duration : 0,
    });
  }
  const originalListener = () => notify();
  ["play", "pause", "ended", "timeupdate", "loadedmetadata"].forEach(
    (name) => element.addEventListener(name, originalListener));

  return {
    /* 谁在听（当前页面的组件）；换页面/换组件就换回来。 */
    listen(callback) { listener = callback; notify(); },

    /* 播一个（或点同一个暂停）；key 区分“哪个样本在放”。 */
    toggle(key, src) {
      if (currentKey === key && !element.paused) {
        element.pause();
        return;
      }
      if (currentKey !== key || element.src !== src) {
        element.src = src;
        currentKey = key;
      }
      element.play().catch(() => { currentKey = ""; notify(); });
    },

    replay() {
      element.currentTime = 0;
      if (element.paused) element.play().catch(() => {});
    },

    seek(seconds) {
      element.currentTime = seconds;
      notify();
    },

    stop() {
      element.pause();
      element.removeAttribute("src");
      element.load();
      currentKey = "";
      notify();
    },

    key() { return currentKey; },
  };
})();

/* ------------------------------------------------------------------ */
/* 外壳                                                                 */
/* ------------------------------------------------------------------ */

function appShell() {
  return {
    currentTab: document.body.dataset.tab || "video",
    comfyStatusUrl: "",
    comfyOnline: false,
    comfyText: "检查中…",
    themeSwitching: false,
    themeError: "",
    progressLine: "",      /* 顶栏的实时进度 */
    progressOffline: false,
    activeTimer: null,
    statusBusy: false,
    activityBusy: false,
    onVisible: null,
    stopProgress: null,

    init() {
      this.stopProgress = renderProgress.listen((state, one) => {
        this.progressOffline = !!state.disconnected;
        this.progressLine = this.progressOffline ? "" : progressText(one);
      });
      this.startActivityWatch();
    },

    destroy() {
      clearInterval(this.activeTimer);
      document.removeEventListener("visibilitychange", this.onVisible);
      this.stopProgress?.();
    },

    /* 有没有任务在跑：一次便宜的问话。别的标签页发起的任务也靠它
     * 发现——所以哪怕这一页什么都没做，也知道该不该开着进度流。 */
    startActivityWatch() {
      if (this.activeTimer) return;
      this.onVisible = () => {
        if (document.hidden) return;
        this.checkActivity();
        this.refreshStatus();
      };
      document.addEventListener("visibilitychange", this.onVisible);
      this.activeTimer = setInterval(this.onVisible, 5000);
      this.onVisible();
    },

    async checkActivity() {
      if (this.activityBusy) return;
      this.activityBusy = true;
      try {
        const data = await api.get("/api/render/active", {signal: AbortSignal.timeout(10000)});
        // 活动查询也带着上一次跑完的那一次：迟到的页面靠它知道
        // 渲染是怎么结束的，而不是什么都看不到。
        renderProgress.sync(data.active || 0, data.last || null);
      } catch (error) {
        /* 问不到就不动：已经开着的进度流保持原样 */
      } finally {
        this.activityBusy = false;
      }
    },

    async switchTheme(themeId) {
      this.themeSwitching = true;
      this.themeError = "";
      try {
        const saved = await api.post("/api/theme", { theme: themeId });
        const themes = await api.get("/api/themes");
        const selected = themes.find((theme) => theme.id === saved.theme);
        const declarations = Object.entries(selected?.tokens || {})
          .map(([name, value]) => name + ": " + value + ";")
          .join("\n");
        document.getElementById("theme-injector").textContent =
          declarations ? ":root{\n" + declarations + "\n}" : "";
        document.body.dataset.theme = saved.theme;
      } catch (error) {
        this.themeError = "切换主题失败：" + error.message;
      } finally {
        this.$refs.themeSelect.value = document.body.dataset.theme;
        this.themeSwitching = false;
      }
    },

    async refreshStatus() {
      if (this.statusBusy) return;
      this.statusBusy = true;
      try {
        const data = await api.get("/api/comfy_status", {signal: AbortSignal.timeout(10000)});
        this.comfyOnline = !!data.online;
        this.comfyStatusUrl = data.online ? data.url : "";
        if (data.online) {
          const device = (data.devices || [])[0];
          const vram = device && device.vram_total
            ? ` · 显存 ${Math.round(device.vram_free / 1e9)}/${Math.round(device.vram_total / 1e9)}G`
            : "";
          this.comfyText = `ComfyUI ${data.comfyui_version || ""}${vram}`;
        } else {
          this.comfyText = "ComfyUI 未连接";
        }
      } catch (error) {
        this.comfyOnline = false;
        this.comfyStatusUrl = "";
        this.comfyText = "ComfyUI 未连接";
      } finally {
        this.statusBusy = false;
      }
    },

    get comfyStatusShort() {
      return this.comfyOnline ? "已连接" : "未连接";
    },
    get comfyStatusClass() {
      return this.comfyOnline ? "ok" : "err";
    },
    get comfyStatusTitle() {
      return this.comfyText;
    },
  };
}

/* ------------------------------------------------------------------ */
/* 剧本契约的固定取值，与 mie_craft.script.contract 的常量保持一致。  */
/* ------------------------------------------------------------------ */

/* v2 契约的固定取值，与 mie_craft.script.contract 的常量保持一致。 */
const SCRIPT_SPEECH_VERBS = ["说道", "问道", "喊道", "答道", "回答", "笑道", "怒道",
                             "轻声说", "低声说", "说", "问", "喊", "叫", "道", "答",
                             "嘀咕", "吐槽", "开口"];
const SCRIPT_EVENT_NAMES = { dialogue: "对白", action: "动作", enter: "入场", exit: "离场" };

function unpronounceableDialogue(event) {
  return event.type === "dialogue" && !/[\p{L}\p{N}]/u.test(String(event.text));
}

// Visibility carries across shots within a storyboard, as it does in Craft.
function castSlotLabel(id) {
  const match = /^character_([1-8])$/.exec(id);
  return match ? "人物" + "ABCDEFGH"[Number(match[1]) - 1] : "";
}

function thoughtLabel(stage) {
  return stage.mode === "fantasy" ? SCRIPT_EVENT_NAMES.dialogue : "画外心声";
}

// Old browser drafts may still contain the spoken line inside their visual notes.
function displayThoughtStage(stage, text) {
  if (!stage || !text) return stage;
  const words = s => s.toLowerCase().replace(/[^\p{L}\p{N}]+/gu, "");
  const spoken = words(text);
  const display = {...stage};
  for (const field of ["scene", "resume"]) {
    const cue = stage[field] || "";
    const chinese = /[\u3400-\u9fff]/.test(cue);
    const reference = chinese ? "这句心声" : "the line";
    const replaceQuote = (match, content, offset) => {
      const line = words(content);
      const lead = cue.slice(0, offset);
      return (line && spoken.includes(line)) || /(?:说[道出]?|喊[道出]?|念[道出]?|心想|想着|\b(?:says?|thinks?|whispers?|shouts?|mouths?))\s*[：:,，]?\s*$/i.test(lead)
        ? reference : match;
    };
    let clean = cue.replace(/[“「『"‘]([^”」』"’\n]+)[”」』"’]/g, replaceQuote);
    const literal = text.trim().replace(/[。！？，、；,.!?; ]+$/, "");
    if (literal && (chinese ? spoken.length >= 4 : literal.includes(" "))) {
      clean = clean.split(literal).join(reference);
    }
    if (clean !== cue) display[field] = chinese ? clean.replace(/(?:说[道出]?|喊道|念道)\s*[：:]?\s*这句心声/g, "开口") : clean;
  }
  return display;
}

function thoughtBoundaries(rows) {
  let previous = null;
  return rows.map(row => {
    if (row.location && previous && row.location.name !== previous.row.location?.name) previous = null;
    const flags = { start: !!row.staging, end: !!row.staging };
    if (row.staging) {
      if (previous && previous.row.actor === row.actor &&
          ((row.staging.mode === "fantasy" && previous.row.staging.mode === "fantasy" &&
            row.staging.place && previous.row.staging.place === row.staging.place) ||
           ["mode","place","scene","resume","scene_en","resume_en"].every(k => previous.row.staging[k] === row.staging[k])) &&
          JSON.stringify(Object.entries(previous.row.staging.blocking || {}).sort()) ===
            JSON.stringify(Object.entries(row.staging.blocking || {}).sort())) {
        previous.flags.end = flags.start = false;
      }
      previous = {row, flags};
    } else if (row.type !== "action" || row.actor !== previous?.row.actor) previous = null;
    return flags;
  });
}

function sceneTimeline(rows, setting, scenes = [], roles = [], timing = {}) {
  if (!rows.length) return [];
  const visits = [], numbers = new Map();
  const offscreen = new Set(roles.filter(role => role.presence === "off_screen").map(role => role.name || role.id));
  const declared = new Map(scenes.map(scene => [scene.name, scene]));
  for (const row of rows) {
    if (row.location?.blocking) declared.set(row.location.name, row.location);
  }
  let realPlace = rows[0].location?.name || scenes[0]?.name || setting || "现实";
  const openingPlace = realPlace;
  let location = rows[0].location;
  const boundaries = thoughtBoundaries(rows.map(row => {
    location = row.location || location;
    return {...row, location};
  }));
  function visit(key, title, shotIndex, description = "", positions = null, kind = "现实") {
    const last = visits.at(-1);
    if (last?.key === key && last.shotIndex === shotIndex) return last;
    const seen = numbers.has(key);
    if (!seen) numbers.set(key, numbers.size + 1);
    const number = numbers.get(key);
    const transition = last && last.key !== key ? (seen ? "切回场景 " : "切换到场景 ") + number : "";
    const block = {key, number, title, shotIndex, transition, description, kind,
                   act: last?.key === key ? last.act : (last?.act || 0) + 1,
                   entryCount: last?.key === key ? last.entryCount : 0,
                   positions: seen ? null : positions, events: []};
    visits.push(block);
    return block;
  }
  const legacyOpening = Object.fromEntries(roles.filter(role => role.presence !== "off_screen" &&
    role.initially_visible !== false).map(role => [role.name || role.id,
      ({left:"画面左侧", center:"画面中央", right:"画面右侧"})[role.position] || ""]));
  const reality = (shotIndex, description) => {
    const scene = declared.get(realPlace);
    const fantasy = scene?.kind === "fantasy";
    const block = visit((fantasy ? "imagined/" : "real/") + realPlace, realPlace, shotIndex,
      description || "", scene?.blocking ?? (realPlace === openingPlace ? legacyOpening : null),
      fantasy ? "主观幻想" : "现实");
    block.split = !!scene?.split;
    block.composition = [scene?.transition === "dissolve" && "叠化进入",
      scene?.split && ("左右分屏 · 左侧 " + scene.split.left + " · 右侧 " + scene.split.right),
      SHOT_FRAMINGS[scene?.framing]].filter(Boolean).join(" · ");
    return block;
  };
  reality(rows[0].shotIndex);
  const ids = rows.map((e,i) => e.eventId || "event_" + String(i+1).padStart(3, "0"));
  const keys = ids.map(id => timing.event_beats?.[id]);
  const located = new Map();
  let beat = 0, act = 0;
  rows.forEach((row, i) => {
    if (row.location && realPlace !== row.location.name) {
      realPlace = row.location.name;
      reality(row.shotIndex);
    }
    const stage = displayThoughtStage(row.staging, row.text);
    const boundary = boundaries[i];
    const fantasy = stage?.mode === "fantasy";
    const last = visits.at(-1);
    let block;
    if (fantasy && boundary.start) {
      const title = row.actor + "的幻想";
      block = visit("fantasy/" + JSON.stringify([realPlace, row.actor, stage.place || row.staging.scene]),
                    stage.place || title, row.shotIndex, stage.scene, stage.blocking || null, "主观幻想");
    } else {
      block = visit(last.key, last.title, row.shotIndex, "", null, last.kind);
    }
    const key = keys[i];
    if (act !== block.act) { beat = 0; act = block.act; }
    if (!key || key !== keys[i-1]) beat++;
    const performanceNumber = stage?.performance && (boundary.start || key ||
      stage.performance !== rows[i-1]?.staging?.performance) ? ++block.entryCount : null;
    const label = row.label || (row.type === "dialogue" && offscreen.has(row.actor) ? "画外对白" : "");
    const item = {...row, staging: stage, boundary, label, performanceNumber, number: ++block.entryCount,
      beat: key ? beat : null, sourceIndex:i+1,
      simultaneous: !!key && (keys[i-1] === key || keys[i+1] === key || !!performanceNumber),
      pause: key && keys[i+1] !== key ? timing.beat_pauses?.[key] : null};
    block.events.push(item);
    located.set(ids[i], item);
    if (fantasy && boundary.end) {
      const next = rows[i+1];
      const nextFantasy = next?.staging?.mode === "fantasy";
      if (!nextFantasy && (!next?.location || next.location.name === realPlace)) {
        reality(next?.shotIndex ?? row.shotIndex, stage.resume);
      }
    }
  });
  for (const [start,end] of Object.entries(timing.sustained_actions || {})) {
    if (located.has(start) && located.has(end)) located.get(start).through = located.get(end).beat;
  }
  return visits;
}

function outlineReadingGroups(events) {
  const groups = [];
  for (const event of events) {
    const actor = event.actors?.join("、") || event.actor;
    if (groups.at(-1)?.actor !== actor) groups.push({actor, events: []});
    const group = groups.at(-1);
    const stage = event.staging;
    const voiceover = stage?.mode === "voiceover";
    const cue = voiceover && event.boundary.start ? stage.scene : "";
    if (stage?.performance && event.performanceNumber) {
      group.events.push({beat:event.beat, simultaneous:event.simultaneous, sourceIndex:event.sourceIndex,
                         readKind: "action", text: stage.performance, performance: true,
                         number: event.performanceNumber, cueBefore: cue});
    }
    group.events.push({...event, readKind: ["dialogue", "thought"].includes(event.type) ? "dialogue" : "action",
      acting: [event.during?.text, event.delivery?.text,
        stage?.scene_shift && "环境随台词变化 · " + stage.scene_shift].filter(Boolean).join("，"),
      delivery: voiceover ? "画外心声" : event.type === "thought" && !stage ? "心声" :
                event.label === "画外对白" ? event.label : "",
      cueBefore: stage?.performance ? "" : cue, cueAfter: voiceover && event.boundary.end ? stage.resume : ""});
  }
  return groups;
}

const SHOT_FRAMINGS = {
  two_shot: "双人景", medium_shot: "中景", medium_close_up: "中近景",
  close_up: "特写", wide_shot: "远景",
};

function shotPairLabel(roles, pair) {
  if (!pair) return "";
  const left = roles.find(r => r.id === pair.left), right = roles.find(r => r.id === pair.right);
  if (!left || !right) return "";
  return "左侧 " + left.name + (pair.behind === "left" ? "（稍靠后）" : "")
    + " · 右侧 " + right.name + (pair.behind === "right" ? "（稍靠后）" : "");
}

function storyboardPreview(board, pairs = {}) {
  const camera = board?.camera || {};
  const cameraLabel = [SHOT_FRAMINGS[camera.framing],
    {locked: "固定机位", gentle_follow: "轻跟随"}[camera.movement],
    {observer: "旁观视角", first_person: "主观视角"}[camera.perspective]].filter(Boolean).join(" · ");
  const roles = board?.roles || [];
  const names = new Map(roles.map((role) => [role.id, role.name || role.id]));
  const visible = new Set(roles.filter((role) =>
    role.presence !== "off_screen" && (role.initially_visible ?? true)
  ).map((role) => role.id));
  const shots = (board?.shots || []).map((shot, index) => {
    const opening = new Set(visible);
    const entering = new Set();
    const leaving = new Set();
    const voiceover = new Set();
    const events = (shot.events || []).map((event, key) => {
      const who = event.character;
      const inFrame = [...visible];
      if (event.type === "enter") {
        visible.add(who);
        entering.add(who);
      } else if (event.type === "exit") {
        visible.delete(who);
        leaving.add(who);
      }
      const offscreen = event.type === "dialogue" && !visible.has(who);
      if (offscreen) voiceover.add(who);
      const staging = board.thought_staging?.[event.id];
      return {
        key, eventId: event.id, inFrame,
        type: event.type,
        staging,
        location: board.event_locations?.[event.id], shotIndex: index,
        label: staging ? thoughtLabel(staging) : offscreen ? "画外对白" : SCRIPT_EVENT_NAMES[event.type] || event.type,
        actor: names.get(who) || who || "",
        actors: board.action_participants?.[event.id]?.map(id => names.get(id) || id),
        during: event.during, delivery: event.delivery,
        text: event.text || "",
        language: event.language === board.language ? "" : event.language,
        risky: unpronounceableDialogue(event),
      };
    });
    const cast = [];
    for (const [id, name] of names) {
      const status = [];
      if (opening.has(id)) status.push("开镜在场");
      if (entering.has(id)) status.push("本镜入场");
      if (leaving.has(id)) status.push("本镜离场");
      if (voiceover.has(id)) status.push("画外发言");
      if (status.length) cast.push({ id, name, status: status.join(" · "),
                                    offscreen: !opening.has(id) && !entering.has(id) });
    }
    return { id: shot.id, index: index + 1, seconds: Number(shot.duration_seconds) || 0,
             cast, events, cameraLabel, cameraCuts: shot.camera_cuts || [] };
  });
  const timeline = sceneTimeline(shots.flatMap(s => s.events), board?.setting || board?.scene, [], roles, board);
  const sceneCasts = new Map();
  const declaresCast = Object.values(board?.event_locations || {}).some(place => place.blocking) ||
    Object.values(board?.thought_staging || {}).some(stage => stage.blocking);
  function moveIntoScene(block, present, name) {
    if (block.kind === "现实") {
      for (const [other, occupants] of sceneCasts) {
        if (other !== block.key && other.startsWith("real/")) occupants.delete(name);
      }
    }
    present.add(name);
  }
  shots.forEach((shot, i) => {
    shot.scenes = timeline.filter(block => block.shotIndex === i);
    const link = board.shots[i].connection;
    const mode = {hard_cut:"硬切",video_only:"画面续接",audio_only:"声音续接",audio_video:"音画续接"}[link?.mode];
    shot.transition = !i ? "开场" : mode || (shot.scenes[0]?.transition ? "换场 · 默认硬切" : "同场分镜");
    shot.connectionReason = link?.reason || "";
    if (shot.scenes.filter(b=>b.events.length).length>1) shot.transition += " · 跨场景，应用时确认分段";
    const starts = new Map();
    for (const block of shot.scenes) {
      for (const event of block.events) {
        starts.set(event.eventId, "第 " + block.act + " 幕第 " + (event.performanceNumber || event.number) + " 条前");
      }
    }
    shot.cameraCuts = shot.cameraCuts.map(cut => {
      const pair = cut.framing === "two_shot" && pairs?.[cut.before_event];
      const sides = shotPairLabel(roles, pair);
      return {...cut, label: (starts.get(cut.before_event) || "本镜内") + "切至"
        + (SHOT_FRAMINGS[cut.framing] || "其他景别") + (sides ? " · " + sides : "")};
    });
    if (!declaresCast) return;
    const sourceEvents = new Map(shot.events.map(event => [event.eventId, event]));
    const cast = new Map();
    const mark = (name, status) => {
      if (!cast.has(name)) cast.set(name, new Set());
      cast.get(name).add(status);
    };
    let known = true;
    for (const [index, block] of shot.scenes.entries()) {
      if (block.positions !== null) {
        const initial = new Set();
        sceneCasts.set(block.key, initial);
        for (const name of Object.keys(block.positions)) moveIntoScene(block, initial, name);
      }
      const present = sceneCasts.get(block.key);
      if (!present) { known = false; continue; }
      for (const name of present) mark(name, index ? "场景在场" : "开镜在场");
      for (const event of block.events) {
        sourceEvents.get(event.eventId).inFrame = block.split ? []
          : roles.filter(r => present.has(r.name)).map(r => r.id);
        if (event.type === "enter") {
          moveIntoScene(block, present, event.actor);
          mark(event.actor, "本镜入场");
        }
        if (event.type === "exit") { present.delete(event.actor); mark(event.actor, "本镜离场"); }
        if (event.type === "dialogue" && !event.staging) {
          event.label = present.has(event.actor) ? "对白" : "画外对白";
          // The comparison panel reads the flat list, while cards use timeline copies.
          sourceEvents.get(event.eventId).label = event.label;
          if (!present.has(event.actor)) mark(event.actor, "画外发言");
        }
      }
    }
    if (known && shot.scenes.length) {
      shot.cast = roles.filter(r => cast.has(names.get(r.id))).map(r => {
        const name = names.get(r.id), flags = cast.get(name);
        return {id:r.id, name, status:[...flags].join(" · "), offscreen:flags.size === 1 && flags.has("画外发言")};
      });
    }
  });
  const rawSeconds = shots.reduce((sum, shot) => sum + shot.seconds, 0);
  // net_v1 shot durations already exclude the history at each cut.
  const overlap = board?.timing_mode === "net_v1" ? 0 : (board?.continuation_overlap_frames ?? 22) / 24;
  return { shots, total: Math.max(0, rawSeconds - overlap * Math.max(0, shots.length - 1)) };
}
