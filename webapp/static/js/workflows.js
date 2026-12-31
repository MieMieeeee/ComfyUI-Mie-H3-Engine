function workflowPage() {
  const catalog = [
    {key:"video",title:"视频生成",engine:"Tela H3",detail:"快速预览使用一采和成片解码。标准成片还会执行二采。",
     groups:[["first","一采","生成画面与声音"],["second","二采","放大画面，保留一采音轨"],["decode","成片解码","预览与标准成片共用"]]},
    {key:"image",title:"图像生成",engine:"Tela H3 Image",detail:"仅输入文字时使用，适合生成角色形象和无人环境底图。"},
    {key:"edit",title:"图像编辑",engine:"Tela H3 Image",detail:"附带参考图时使用，包括角色与场景合成、修改已有构图和带图生成首尾帧。"},
    {key:"voice",title:"音色设计",engine:"Qwen3 TTS",detail:"在参考资产中新建或编辑角色，填写音色描述和试音台词，试听后采用声样。当前 VoiceDesign 仅支持 1.7B。"}
  ];
  return {
    catalog, selected:"video", registry:null, drafts:{}, busy:false, error:"", notice:"",
    init() {
      this.readTab();
      this.load();
    },
    readTab(){
      const requested=location.hash.slice(1);
      if(catalog.some(c=>c.key===requested))this.choose(requested);
    },
    get item(){return this.catalog.find(c=>c.key===this.selected)},
    imageEngine:"", imageDrafts:{},
    get flow(){
      return this.selected==="image" && this.registry?.image_variants
        ? this.registry.image_variants[this.imageEngine] : this.registry?.flows[this.selected];
    },
    switchImage(engine){
      if(!this.registry.image_variants[engine])return;
      this.imageDrafts[this.imageEngine]=this.drafts.image;
      this.imageEngine=engine;
      this.drafts.image={...(this.imageDrafts[engine]||this.flow.models)};
      this.notice=this.error="";
    },
    get groups(){
      return (this.item.groups||[["","模型选择",this.selected==="edit"?"图片 VAE 解码结果，视频 VAE 编码参考图":""]])
        .map(([id,title,detail])=>({id,title,detail,fields:this.flow.fields.filter(f=>!id||f.key.startsWith(id+"_"))}));
    },
    dirty(key){
      if(key==="image" && this.registry && this.imageEngine!==this.registry.flows.image.backend)return true;
      const current=this.drafts[key]||{}, saved=this.registry?.flows[key]?.models||{};
      return [...Object.keys(saved),...Object.keys(current)].some(k=>current[k]!==saved[k]);
    },
    choose(key){
      this.selected=key;
      window.history.replaceState(null,"","#"+key);
      this.notice=this.error="";
    },
    edit(key,value){
      const next={...this.drafts[this.selected]};
      if(value)next[key]=value;
      else delete next[key];
      this.drafts[this.selected]=next;
      this.notice=this.error="";
    },
    reset(){
      this.drafts[this.selected]={};
      this.notice=this.error="";
    },
    fieldIssue(field) {
      if(this.selected==="voice" && this.flow.issue)return "";
      const name=this.drafts[this.selected][field.key];
      if(name)return field.options.includes(name)?"":"已选模型不在当前列表中，请重新选择";
      if(field.automatic)return "";
      if(field.key==="image_vae")return "未匹配到 H3 图片 VAE。请选择 2D 权重，或将 "+field.preferred+" 放入 ComfyUI/models/vae 后刷新。";
      return (field.options.length?"请手动选择。":"未找到模型。")+"默认文件为 "+field.preferred;
    },
    autoLabel(field){
      if(field.automatic==="auto")return "自动 · 由 Tela 查找";
      return field.automatic?"自动 · "+field.automatic.split(/[\\/]/).pop():"自动 · 暂未匹配";
    },
    async load(refresh=false,save=false){
      if(this.busy)return;
      this.busy=true;
      this.error=this.notice="";
      try {
        const flow=this.selected;
        const data=save?await api.post("/api/workflows",{flow,backend:this.flow.backend,models:this.drafts[flow]})
          :await api.get("/api/workflows"+(refresh?"?refresh=1":""));
        for(const [key,f] of Object.entries(data.flows)){
          if(!this.registry || (save && key===flow) || !this.dirty(key)){
            if(key==="image"){this.imageEngine=f.backend;this.imageDrafts={}}
            this.drafts[key]={...f.models};
          }
        }
        this.registry=data;
        if(save)this.notice=data.flows[flow].issue?"设置已保存，仍有缺项。":"已保存，新提交的任务将使用此配置。";
        else if(refresh)this.notice="模型列表已刷新。";
      } catch(e){this.error=e.message}
      finally {this.busy=false}
    }
  };
}
