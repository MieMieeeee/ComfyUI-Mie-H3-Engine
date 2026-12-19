/* 平台卡片由连接器区分。保存、测试和结果按后端配置 key 共享。 */
function llmPage() {
  const saves = new Map();
  return {
    platforms: [],
    selected: "",
    keysFile: "",
    filter: "",
    loading: false,
    loadError: "",
    results: {},
    testingKeys: new Set(),

    async init() {
      await this.load();
    },

    get visiblePlatforms() {
      const needle = this.filter.trim().toLowerCase();
      const rank = p => p.current ? 0 : p.has_key || p.host ? 1 : 2;
      return this.platforms.filter(p => [p.name, p.key, p.model, ...p.models]
        .some(value => value && value.toLowerCase().includes(needle)))
        .sort((a, b) => rank(a) - rank(b));
    },

    async load() {
      if (this.loading) return;
      this.loading = true;
      this.loadError = "";
      try {
        await Promise.all(saves.values());
        const data = await api.get("/api/llm/platforms");
        this.platforms = (data.platforms || []).map(p => ({
          ...p, id: p.key + "-" + p.connector,
          preset: p.models.includes(p.model) ? p.model : "",
          busy: this.testingKeys.has(p.key),
        }));
        if (!this.platforms.some(p => p.id === this.selected)) {
          this.selected = this.visiblePlatforms[0]?.id || "";
        }
        this.keysFile = data.keys_file || "";
      } catch (error) {
        this.loadError = "读取失败：" + error.message;
      } finally {
        this.loading = false;
      }
    },

    update(key, values) {
      this.platforms.filter(p => p.key === key).forEach(p => Object.assign(p, values));
    },

    // 失焦保存紧接着点击测试时，应使用刚保存的配置。
    save(p, write) {
      const pending = (saves.get(p.key) || Promise.resolve()).then(async () => {
        try {
          const message = await write();
          this.results[p.key] = {message};
          return true;
        } catch (error) {
          this.results[p.key] = {message: "保存失败：" + error.message, error: true};
          return false;
        }
      });
      saves.set(p.key, pending);
      pending.finally(() => {
        if (saves.get(p.key) === pending) saves.delete(p.key);
      });
      return pending;
    },

    saveKey(p, token) {
      return this.save(p, async () => {
        const {has_key, key_masked} = await api.post("/api/llm/key", {key: p.key, token});
        this.update(p.key, {has_key, key_masked});
        return p.name + " 的 Key 已保存";
      });
    },

    chooseModel(p, model) {
      p.preset = model;
      if (model) {
        p.model = model;
        this.saveModel(p);
      }
    },

    saveModel(p) {
      const model = p.model;
      return this.save(p, async () => {
        await api.post("/api/llm/model", {key: p.key, model});
        this.platforms.filter(row => row.key === p.key).forEach(row => {
          row.model = model || row.default_model;
          row.preset = row.models.includes(row.model) ? row.model : "";
        });
        return p.name + " 的模型已保存";
      });
    },

    saveHost(p, host) {
      return this.save(p, async () => {
        const result = await api.post("/api/llm/host", {key: p.key, host});
        this.update(p.key, {endpoint: result.host || host});
        return p.name + " 的地址已保存";
      });
    },

    async makeCurrent(p) {
      const pending = saves.get(p.key);
      if (pending && !await pending) return;
      try {
        await api.post("/api/llm/current", {key: p.key});
        this.platforms.forEach(row => { row.current = row.key === p.key; });
        this.results[p.key] = {message: "当前平台：" + p.name};
        this.$refs.list.scrollTop = 0;
      } catch (error) {
        this.results[p.key] = {message: "切换失败：" + error.message, error: true};
      }
    },

    async test(p) {
      if (this.testingKeys.has(p.key)) return;
      this.testingKeys.add(p.key);
      this.update(p.key, {busy: true});
      try {
        const pending = saves.get(p.key);
        if (pending && !await pending) return;
        this.results[p.key] = null;
        const result = await api.post("/api/llm/test", {key: p.key, model: p.model});
        this.results[p.key] = {
          message: result.ok ? p.name + " 通了：" + (result.answer || "(空回答)")
                             : p.name + " 失败：" + result.error,
          error: !result.ok,
        };
      } catch (error) {
        this.results[p.key] = {message: p.name + " 失败：" + error.message, error: true};
      } finally {
        this.testingKeys.delete(p.key);
        this.update(p.key, {busy: false});
      }
    },
  };
}
