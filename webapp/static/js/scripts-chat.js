const SCRIPT_CHAT_CACHE = "mie-script-chat:v1";

function scriptConversation() {
  return {
    turns: [],
    message: "",
    attachment: null,
    pendingTurn: "",
    busy: "",
    chatError: "",
    draft: null,
    draftAt: 0,

    init() {
      try {
        const saved = JSON.parse(localStorage.getItem(SCRIPT_CHAT_CACHE) || "{}");
        this.turns = saved.turns || [];
        this.message = saved.message || "";
        this.draft = saved.draft || null;
        this.draftAt = saved.draftAt || 0;
      } catch {
        this.chatError = "读不到上次的对话。";
      }
    },

    stashChat() {
      try {
        localStorage.setItem(SCRIPT_CHAT_CACHE, JSON.stringify({
          turns: this.turns, message: this.message, draft: this.draft, draftAt: this.draftAt,
        }));
      } catch {
        this.chatError = "浏览器暂存空间不足。当前对话仍可继续使用。";
      }
    },

    resetChat() {
      if (this.busy || !window.confirm("开始新对话？本次对话和对话中的草稿将清空。")) return;
      this.turns = [];
      this.message = "";
      this.attachment = null;
      this.draft = null;
      this.draftAt = 0;
      this.chatError = "";
      this.stashChat();
    },

    pickChatImage(event) {
      const file = event.target.files[0];
      event.target.value = "";
      if (!file) return;
      if (!file.type.startsWith("image/") || file.size > 8 * 1024 * 1024) {
        this.chatError = "请选择 8 MB 以内的图片。";
        return;
      }
      this.attachment = file;
      this.chatError = "";
    },

    async sendChat() {
      const text = this.message.trim();
      const attachment = this.attachment;
      if (this.busy || (!text && !attachment)) return;
      this.chatError = "";
      this.busy = "chat";
      const user = { role: "user", content: text || "请读这张故事素材图，摘录主要内容和对白。" };
      this.pendingTurn = user.content;
      try {
        const result = await api.post("/api/scripts/chat", {
          messages: [...this.turns, user],
          image: attachment ? await blobToDataUrl(attachment) : undefined,
        });
        if (!result.reply) throw new Error("没有收到助手回复。");
        this.turns = [...this.turns, user, { role: "assistant", content: result.reply }];
        this.message = "";
        this.attachment = null;
        this.stashChat();
        this.$nextTick(() => {
          if (this.$refs.chatLog) this.$refs.chatLog.scrollTop = this.$refs.chatLog.scrollHeight;
        });
      } catch (error) {
        this.chatError = error.message;
      } finally {
        this.pendingTurn = "";
        this.busy = "";
      }
    },

    async generateChatDraft() {
      if (this.busy || !this.turns.length || this.message.trim() || this.attachment) return;
      this.chatError = "";
      this.busy = "draft";
      const conversation = this.turns.map((turn) =>
        (turn.role === "user" ? "用户" : "助手建议") + "：" + turn.content).join("\n\n");
      const concept = "根据以下对话写一版分镜。以用户最后确认的内容为准，保留用户要求锁定的台词和事件。"
        + "助手的建议只有用户采纳时才视为已确认。\n\n" + conversation;
      try {
        const data = await api.post("/api/scripts/auto", {
          mode: this.draft ? "revise" : "concept",
          concept, name: this.draft?.json.name || "对话草稿",
          shot_count: this.draft?.json.shots.length || 0,
          base_asset: this.draft?.json,
          language: this.draft?.json.language || "zh",
          target_duration_seconds: this.draft?.json.target_duration_seconds || 20,
          audio_mode: this.draft?.json.audio_mode || "generated",
        });
        this.draft = data;
        this.draftAt = this.turns.length;
        this.stashChat();
        this.$nextTick(() => this.$refs.chatPreview?.scrollIntoView({ block: "nearest" }));
      } catch (error) {
        this.chatError = error.message;
      } finally {
        this.busy = "";
      }
    },

    openChatDraft() {
      if (this.busy || !this.draft || !this.confirmDiscard("打开对话草稿")) return;
      this.applyDraftResult(this.draft.json, this.draft.notes, "从对话起草");
      this.chatOpen = false;
    },

    openLockedIntake() {
      if (this.busy) return;
      this.startDraft("concept");
      this.intakeChoosePath("keep");
    },
  };
}
