/* Stable shot IDs and confirmed image choices in the production workbench. */
function shotVisualControls() {
  return {
    visualSheet: null,
    visualDraft: {},
    visualDirty: false,
    visualBusy: false,
    visualMessage: "",
    visualTypes: [
      { key: "composition", label: "构图参考", help: "指导构图、人物站位与比例" },
      { key: "first_frame", label: "首帧", help: "约束这一镜的开头画面" },
      { key: "last_frame", label: "尾帧", help: "约束这一镜的结束画面" },
    ],

    restoreVisualSheet(sheet) {
      this.visualSheet = sheet || null;
      this.visualDraft = JSON.parse(JSON.stringify(sheet?.shot_visuals || {}));
      this.visualDirty = false;
      this.visualBusy = false;
      this.visualMessage = "";
    },

    visualShotId(shot, index) {
      return shot.id || "scene_" + String(index + 1).padStart(2, "0");
    },

    imagePreviewUrl(ref) {
      return "/api/shot-visuals/images/" + encodeURIComponent(ref.split("/").pop());
    },

    reusableVisuals() {
      const choices = new Map();
      for (const source of [this.visualDraft, this.visualSheet?.shot_visuals || {}]) {
        for (const [id, bindings] of Object.entries(source)) {
          for (const type of this.visualTypes) {
            const ref = bindings[type.key];
            if (ref && !choices.has(ref)) choices.set(ref, id + " · " + type.label);
          }
        }
      }
      return [...choices].map(([ref, label]) => ({ ref, label }));
    },

    chooseVisual(id, purpose, ref) {
      const draft = { ...this.visualDraft };
      const bindings = { ...(draft[id] || {}) };
      if (ref) bindings[purpose] = ref;
      else delete bindings[purpose];
      if (Object.keys(bindings).length) draft[id] = bindings;
      else delete draft[id];
      this.visualDraft = draft;
      this.visualDirty = true;
      this.visualMessage = "";
    },

    async importVisual(event, id, purpose) {
      const input = event.target;
      const file = input.files?.[0];
      input.value = "";
      if (!file || this.visualBusy) return;
      const pageRequest = this.scriptRequest;
      this.visualBusy = true;
      this.visualMessage = "正在导入图片…";
      try {
        const form = new FormData();
        form.append("image", file);
        const response = await fetch("/api/shot-visuals/images", { method: "POST", body: form });
        const result = await response.json();
        if (!response.ok) throw new Error(result.error || "图片导入失败");
        if (this.scriptRequest === pageRequest) this.chooseVisual(id, purpose, result.ref);
      } catch (error) {
        if (this.scriptRequest === pageRequest) this.visualMessage = error.message;
      } finally {
        if (this.scriptRequest === pageRequest) this.visualBusy = false;
      }
    },

    async confirmVisuals() {
      if (!this.visualSheet || this.visualBusy) return;
      const pageRequest = this.scriptRequest;
      this.visualBusy = true;
      try {
        const result = await api.post("/api/scripts/" + encodeURIComponent(this.script) + "/shot-visuals", {
          board_hash: this.visualSheet.board_hash,
          revision: this.visualSheet.revision,
          shot_visuals: this.visualDraft,
        });
        if (this.scriptRequest !== pageRequest) return;
        this.restoreVisualSheet(result);
        this.visualMessage = "已确认，制作计划将使用以上图片。";
        await this.preview();
      } catch (error) {
        if (this.scriptRequest === pageRequest) this.visualMessage = error.message;
      } finally {
        if (this.scriptRequest === pageRequest) this.visualBusy = false;
      }
    },

    visualPayload() {
      const saved = this.visualSheet?.shot_visuals;
      if (!saved) return {};
      return { shot_visuals: saved, shot_visuals_board_hash: this.visualSheet.board_hash };
    },
  };
}
