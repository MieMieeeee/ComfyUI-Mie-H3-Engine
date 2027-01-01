# 短剧工作台（网页端）

短剧流水线的网页端，**随 H3 engine 插件一起发布**（`webapp/` 目录）。
纯 Python，没有 nodejs，没有构建步骤：Flask + Jinja + 一份 vendored 的 Alpine。

它跑在 **ComfyUI 自己的 embedded python** 上 —— 由引擎的
`MieH3StartWebUI` 节点启动。所以网页端与插件共用同一个解释器、同一套依赖、
**同一份资产库与 API Key**。

主题复刻自 `F:\ComfyUIWebToRunWorkflow`（`tokens.css` 的设计令牌 +
`themes.json` 的主题预设 + 同一套外壳），但页面与数据是本项目自己的。

---

## 主要页面

| 页面 | 做什么 |
|---|---|
| `/apply` | 应用已保存的剧本，可直接制作，也可按角色、场景或单幕准备素材，核对逐幕用料和预览一采。 |
| `/llm` | 大语言模型设置：23 个平台（SiliconFlow / Kimi / MiniMax / MiMo / 豆包 / 千帆 / 讯飞 / OpenAI / Grok / OpenRouter / Claude / Gemini / 百炼 / 智谱 / DeepSeek / Ollama …），每个平台的接口、模型、API Key、连通性测试 |
| `/assets` | 角色与场景资产：列表、预览、立绘与音色样本上传、描述与音色编辑、删除；「✨ AI 补全」按 auto 保存节点的语义起草空字段（有图看图写描述，角色补音色、场景补环境音，已填字段不动） |
| `/scripts` | 剧本资产：带元数据的列表（角色/分镜/时长，坏板标「损坏」并给原因）、时间轴+分镜卡预览、全字段结构化表单编辑（`source_script` 实时解析、事件分段成镜、execution 键自动增删）、JSON 源码标签、编辑时自动契约校验（契约错误与渲染风险分开报；渲染风险按严重度分级，红级标到具体事件行，弱代理降灰）；「✨ AI 起草」=「从图片或文字起草」：文字直接出稿，或放一张图先解读（可见/建议分开、图文冲突逐条裁决、平台看不了图可补人工图注），确认后的理解组织进概念生成（文字规则：允许改编）；起草过程在浏览器里暂存，刷新可续；素材图可「另存为参考资产」（角色/场景，独立于剧本保存，入库≠制作引用）；「✨ 修订」按改动意见出下一版（草稿先进编辑器，确认后才保存） |
| `/video` | 视频制作：选剧本 → 按角色接资产 → 出计划预览 → 提交渲染 → 进度与产物。片段名（run name）留空则按剧本名生成：引擎逐字接收这个名字（不合法就报错，不会偷偷改道），所以中文剧本名会转成 `sb_web_<摘要>`，页面上的「实际运行名」显示的就是真正提交的那个。任务列表有任务在跑时自己刷新，失败的显示真实报错而不是一直「running」；任务记录落盘，webapp 重启后仍在 |

## 环境检查

进入「工作流配置」，顶部按功能查看已保存的配置。点击任一功能可展开具体缺项、模型目录和安装说明。「查看全部检查项」还会列出工作台 Python 依赖和当前加载的 ComfyUI 节点。未连接时仅检查本地配置，仍可编辑和起草剧本。

打开页面时不启动 CUDA。工作台按 ComfyUI 地址保存并显示上次 Tela 运行时自检的结果和时间，刷新模型列表不会清除记录。更换运行时或驱动后，点击「重新检查」刷新节点和模型，并用本次自检结果替换旧记录。服务不支持该接口时，可在 ComfyUI 使用 Tela Check Runtime。「已配置」表示相应检查通过，实际生成效果、可用显存和大模型额度需要另行验证。检查不会安装插件、修改权重或提交渲染。

快速预览需要 H3 Engine、Mie-Tela、原生 H3 节点、一采模型与解码模型。标准成片还需要二采和放大组件。Z-Image Turbo 使用原生节点，音色设计使用可选的 ComfyUI-Qwen-TTS 插件。各项单独检查，自定义工作流不在本次检查范围。

## 用 Z-Image Turbo 生成角色图和场景图

在参考资产页新建或编辑角色、场景，填写描述，点击「生成角色图」或「生成场景图」。快捷生图只读取描述，生成竖版单角色全身像（832×1280）或横版空景（1344×768）。可重新生成、下载 PNG，或点击「采用此图」后保存。采用前不替换现有图片，保存前可撤销选择。

在「工作流配置 → 图像生成」可将应用剧本的文生图切换为 Z-Image Turbo，原有配置默认继续使用 Tela H3 Image。两个工作流按 ComfyUI 地址分别记住模型。应用剧本时，Z-Image Turbo 按画幅生成约 1 MP 的场景和帧图，带参考图的任务仍走「图像编辑」。已安装的自定义素材工作流保留原优先级。

内置流程使用 ComfyUI 的 UNETLoader、CLIPLoader（lumina2）和 VAELoader。默认匹配 `diffusion_models/Z-Image-Turbo/z_image_turbo_bf16.safetensors`、`text_encoders/Qwen/qwen_3_4b.safetensors`、`vae/Flux/ae.sft`。使用分体权重，不支持 GGUF 和一体化模型。模型文件需自行安装。

## 为角色设计音色

在参考资产页新建或编辑角色，选择「慵懒烟嗓御姐」等示例，可修改音区、音质、气息、语速和收尾。把要说的话写在「试音台词」里，切换示例时保留自填台词。点击「生成试音」后可试听、换个声音或下载 WAV。每次生成会使用新种子，同一个描述也可能得到不同的声音。

满意后点击「采用此声样」并保存角色。保存前可撤销选择。已有角色保存新声样时会替换原有声样。试音台词只供合成参考音频，不会写进剧本。

在「工作流配置 → 音色设计」检查 Qwen3 TTS。当前内置流程需要本机 ComfyUI 的 `FB_Qwen3TTSVoiceDesign` 和 `SaveAudio` 节点，以及 `ComfyUI/models/qwen-tts/Qwen3-TTS-12Hz-1.7B-VoiceDesign/` 下的完整模型。缺少这些组件时仍可直接上传声样。

## 应用剧本

从剧本页打开「应用剧本」后，默认进入极速制作。时长明确时可以不选素材，直接开始制作。已有选择在模式间保留，想从空白开始可以新建方案。推荐制作根据出场次数、台词和同场人数列出建议，点击「按建议选择」后仍需点「准备素材」才会运行工作流。精细制作会展开布景和逐幕预览，可单独设置角色形象、音色、本幕构图与首尾帧。逐幕预览按剧本时间展示参考画面与事件，成片需实际渲染。

同一场景回切时共用环境与构图。「沿用全片」恢复继承，「自由生成」明确取消该项引用。指定音色的幕还需要形象、环境或构图参考。更换上游素材后，依赖它的已选构图或首尾帧需要重新核对。「现在生成」会等待选用确认，「自动准备」直接采用成功的结果。未完成项可手动跳过。

「核对逐幕用料」预览当前改动，不写入方案。「确认制作方案」保存并允许下载绑定数据。「直接开始制作」会确认当前方案并通过一次 ComfyUI 提交生成整片一采，在当前页面显示视频。首尾帧需要加载支持 `use_frame_locks` 的 H3 节点。升级后若实例未加载新版，请重启 ComfyUI。此入口不会自动执行二采。

### 素材生成工作流

工作台优先使用设置文件同级 `asset_presets/` 下的自定义预设。默认图片流程来自 Tela 的 `example_workflows/Tela H3 Image.json`，已转换为[内置 API 模板](examples/tela_h3_image.api.json)。声音使用 Qwen3-TTS VoiceDesign 1.7B 生成供视频模型参考的短声样。没有相应模型也可以使用已有资产、上传文件或自由生成。

选择「现在生成」可输入文字或上传参考图。选择已有图片或生成一张图片后，点「用这张图修改」，写下想修改的部分，再点生成。修改演员形象会单独展开形象设置，保留演员音色。移除手动参考图后，若该项仍有自动引用，页面会列出来源。生成结果通过「确认使用」才进入交付方案。

文生图直接连接 `MieTelaImage` 和 `SaveImage`。参考生图按需加 `LoadImage`，连接到从 0 开始的 `reference_images.ref_image_N`，提示词中的 `<Picture 1>` 对应 0 号插口。手动参考图在前，后面按布景和角色顺序接自动引用。总数上限为 9，超出会提示用户减少图片。角色立绘使用 1536 × 2048，其余画面使用 2048 × 1152。保留原始工作流的自动步数、Euler 采样和 8 GB 预算。

**Tela 0.5.19 联调注意事项**　有参考图时，Tela CLI 还会查找视频 VAE 编码器。即使文生图成功，参考生图也可能报 `video VAE encoder not found`。请核对 `tela doctor` 显示的模型根目录下能否直接找到 `vae/minimax_h3_video_vae_fp16.safetensors`。仅在 ComfyUI 的嵌套目录中登记该文件可能无效。详见[联调说明](../docs/TELA_IMAGE_HANDOFF.md)。

预设按用途命名为 `portrait.json`、`voice.json`、`scene.json`、`composition.json`、`first_frame.json`、`last_frame.json`。每份文件是一个对象。只安装来源可信的本机工作流。

| 字段 | 用途 |
|---|---|
| `graph` | ComfyUI 导出的完整 API 格式工作流 |
| `prompt` | 提示词或音色描述的输入位置，如 `["4","prompt"]` |
| `images` | 有序的图片输入位置，如 `[["20","image"],["21","image"]]`。按环境、角色顺序传图，首尾帧优先使用现有构图。所需张数须与本次已选参考数相同 |
| `seed`、`prefix` | 可选的随机种子输入位置和固定提示词前缀 |
| `output` | 写入本机 ComfyUI 输出目录的 SaveImage 或 SaveAudio 节点 ID |

## 从素材创作可换角的剧本

网页剧本助手先识别人物并分配固定称呼，再用这张人物表编排行动、对白、内心话和出入场。梗概和可展开的逐条事件表来自同一份记录。角色与事件随每版改稿保存在浏览器中。确认后，分镜沿用已审核的人物顺序、事件归属和原话。

第三方客户端从空白会话向 `POST /api/scripts/chat` 发送 `mode: "synopsis"` 和第一条素材消息。收到的 `reply` 供阅读，`outline.roles` 和 `outline.events` 供审核。下一轮在助手消息中传回 `content: reply` 和完整 `outline`；图片返回的 `image_text` 放在对应的用户消息中。用户确认后，向 `POST /api/scripts/auto` 发送 `mode: "outline"`、`outline` 和剧本名称。姓名按表内次序映射为资产的 `character_1` 等角色槽位。

### 第三方 Agent 的表演约定

- 先确认角色和场景。正文用角色名定位，台词原文可用第一人称。给用户展示先后、同时与转折即可，采样帧数由应用和渲染负责。
- 对白和心声的 `text` 只写原话。可选的 `delivery` 写声音语气，`during` 写开口时的可见动作。两者都是含 `text` 和 `en` 的对象。把两项显示在本人台词旁，保留原始引号和嵌套引语。画外声音只用语气，画内人物的反应写成各自的动作。
- 先笑再说、说完再笑分别写成有先后的两条事件。边笑边说放在同一条发言中。不同人的并发可在请求里开启 `arrange_beats: true`。改稿传回完整结构，修改表现时不要改写原话。
- 例如 `{"actor":"助手","type":"dialogue","text":"知道了。","delivery":{"text":"放轻音量","en":"softly"},"during":{"text":"微笑","en":"smiling"}}`。确认分镜时原样保留这两个字段。先在作者界面核对说话人与动作，再到应用界面选择演员和声音。

## 实时进度（渲染中看得见走到哪一步）

ComfyUI 自己会报进度：哪个节点在跑、采样器走到第几步、这一镜做完没有。
工作台读的是它自己的 `/ws` 事件流，**只读一条**——所有页面共用一份状态，
再通过 `GET /api/render/progress`（Server-Sent Events）转发出去。浏览器标签页
再多，也只是多一条 SSE，不会多一条到 ComfyUI 的连接。

- 页面显示：当前镜头 X/N、采样步数 X/Y、正在跑的节点、最后一条状态。
  读不出来的字段就空着，不编数字。
- 事件按 **prompt_id** 归属：别的渲染的消息不会被算到这次头上，上一次
  渲染迟到的消息也不会串到下一次。
- 顶栏每 5 秒检查一次 ComfyUI 连接，页面隐藏时暂停，切回后立即检查。也可点击刷新按钮手动检查。
- 仅在任务进行中且浏览器到工作台的进度流异常时提示「进度流断开」。空闲时正常关闭进度流，任务状态仍由历史页轮询确认。
- 任务是否成功仍然以 ComfyUI 的历史为准（事件流可能丢消息），
  停止渲染的按钮也还是原来那个。

## 模型 / 预设 / 种子（`/video`）

模型清单是向 ComfyUI 的 `/object_info` 问出来的，用的是工作流里那些节点
自己的输入枚举：**扩散模型、文本编码器、视频 VAE、音频 VAE、注意力后端**。
哪个节点是视频 VAE、哪个是音频 VAE，是从**图的连线**读出来的（接在采样器
`vae` 上的是视频 VAE，接在 `audio_vae` 上的是音频 VAE），不是写死的文件名，
所以换台机器不用改代码。

- 只发送 ComfyUI 真的有的值：不在清单里的选择会被当场拒绝（400），
  不会排进队列几分钟后才失败。
- 离线时清单为空，工作流自带的默认值原样保留。
- 预设：内置「快速 / 标准 / 高质」（只改采样步数），也可以把自己的
  组合存成命名预设，存在工作台自己的 settings.json 里。
- 基础种子用文本框传：引擎允许到 2^64-1，浏览器的一个数字装不下，
  写成字符串才不会被悄悄改掉；0 是合法的种子。
- 提交 → 历史 → 「用本次配置再做一版」都带着同一套设置；
  **续跑用原任务存下来的那套**，不会偷偷换成另一套模型。

## 审剧本与选分镜图

在「剧本资产」打开草稿或已保存的剧本，展开分镜，按节拍逐人核对在场、动作和台词。明确写出的沉默、画外发声与单纯未分配台词在表里有不同含义。若某位角色的反应影响剧情而表里显示「未单列动作」，可在对话修订中点名该镜、该角色和所需表演，再核对修订稿。

在「视频制作」选择剧本与演员后，展开「分镜图 · 构图参考、首帧与尾帧」。每一镜的三个位置均可留空或组合。可以导入 PNG、JPEG、WebP，也可以复用已经选过的图片。确认之后，选图保存在该剧本版本的制作设置中，提交与续跑使用任务绑定的图。剧本修订后重新核对。工作台和 ComfyUI 须能读取同一输入目录下的 `mie_shot_visuals`。

标准 Ref2VA Context Loop 把构图接入普通图像参考，把首尾接入相应时间位置的 H3 图像引导。首尾画面仍会经过模型生成和视频编码。多镜 Tela 实验与网页默认渲染是两条独立经过核对的路径。操作示例和抽帧见[红豆派制作实录](../docs/RED_BEAN_PIE_PRODUCTION_RECORD.md)与[Tela 验收](../docs/TELA_MULTISHOT_ACCEPTANCE.md)。

本机验证了两个各 73 帧的标准 Ref2VA 镜头，第二镜同时接构图、首帧和尾帧，递归执行并合片成功。另一次每镜只给 22 帧的检查在第一镜的音频裁边处失败，解码后的音频与帧时间线相差 0.910%。做有声短镜试片时应保留台词需要的长度，并回读音视频时长。

## 数据真源

页面上的每一个数字都来自那三个 PyPI 包，不是另写一份：

- **资产库与剧本契约**：`mie_craft`（`mie_craft.assets.library` /
  `mie_craft.assets.script_asset` / `mie_craft.script.contract`）——
  和 ComfyUI 节点用的是同一份实现，两边不会对「一个资产是什么」产生分歧。
- **平台与连接器**：`mie_llm`（`mie_llm.platforms` / `mie_llm.client`）。
- **API Key**：写进 ComfyUI 插件的 `mie_llm_keys.json` —— **插件的节点
  立刻就能用**，两边共用一份密钥。

## 渲染走的是新架构

`/video` 提交的工作流是引擎侧的那条路：

```
MieH3LoadScriptAsset  →  MieH3ScriptToPlan  →  MiniMaxH3ChainPlanModern|MieH3  →  …|MieH3
```

剧本由引擎读、计划由引擎组装（零 LLM，与 MieNodes 共用同一个 builder），
整条链路跑 `|MieH3` 节点 —— 引擎自己的实现，不是上游的。

**角色槽位按剧本的 `roles` 顺序接线。** 剧本说这个角色是画外音还是出镜，
决定了他给不给参考图；接错人等于换了张脸。

标准渲染会为符合条件的独立长镜头自动使用 ComfyUI 原生窗口。当前适用条件为
单镜超过 243 帧、生成音频、没有绑定参考素材、使用默认 Ref2VA 模型和标准质量，
且 ComfyUI 有匹配的 Pika Ref2VA LoRA 和顺序窗口能力。前四个去噪步顺序续写，
最后两个去噪步融合，整条镜头仍由同一个镜头审核和检查点管理。短镜头、已有
画面或声音续接的镜头、自选质量、绑定参考素材的剧本和旧内核使用现有采样。
续跑沿用原任务记录的采样配置。 [原生长镜头示例](<../docs/workflows/T2V Native Windows - MiniMax H3.json>)

## 跑起来

**从 ComfyUI 里**：加一个 `MieH3StartWebUI` 节点（分类 MieNodes/web），运行它。
它用 ComfyUI 的 embedded python 把网页端起在 8200，端口占用时不会重复起。

**不用 ComfyUI**：插件根目录的 `start_webui.bat`（GBK 编码，cmd 读的就是
系统 ANSI 码页）。

```powershell
<ComfyUI>\python_embeded\python.exe webapp\__main__.py
```

⚠️ 用**文件**跑，不要 `python -m webapp`：embedded python 是**隔离模式**
（`._pth` 固定了 sys.path），`-m` 找不到这个包。`__main__.py` 自己会把包
的父目录放回 sys.path。

**ComfyUI 由启动器管，本脚本不管它**（见 `F:\Mie-Skills\AGENTS.md`）：

```powershell
cmd /c "C:\PP\V9\V9-Large\ComfyUI_Mie_2026_V9.0_Large\ComfyUI启动器-CLI.cmd" start --timeout 600
```

## 前端的文件怎么分的

**没有构建步骤。** 浏览器按 `base.html` 里列的顺序依次执行这些文件，
顺序就是依赖的顺序，Alpine 最后加载（它启动时组件必须已经定义好）。

| 文件 | 是什么 | 依赖的浏览器原生能力 |
|---|---|---|
| `static/js/api.js` | 网络层（`fetch` 包装）与实时进度（SSE） | `fetch`、`EventSource` |
| `static/js/shell.js` | 外壳（导航、ComfyUI 状态）、声音试听、剧本契约的固定词汇 | `fetch`、`Audio`、`localStorage` |
| `static/js/llm.js` | 大模型页的组件 | `fetch` |
| `static/js/assets.js` | 角色与场景资产页的组件 | `fetch`、`FileReader` |
| `static/js/scripts-intake.js` | 剧本模型与「从图片或文字起草」那一半 | `fetch`、`IndexedDB`、`FileReader`、`localStorage` |
| `static/js/scripts-editor.js` | 剧本编辑那一半（与接入那一半合成同一个 Alpine 组件） | `fetch`、`localStorage`、DOM |
| `static/js/video.js` | 视频制作页的组件 | `fetch`、`localStorage` |
| `static/js/history.js` | 制作历史页的组件 | `fetch` |

剧本页是两个半页（接入 + 编辑），但**只有一个 Alpine 组件**：页面只有
一个 `x-data`，`scriptsPage()` 把两半挂进同一个对象。挂的时候用
`Object.defineProperties` —— getter 必须原样挂过去，`Object.assign` 会把
getter 取成一个静态值，「现在该按哪个按钮」就再也不动了。

`templates/scripts.html` 也是拆开的：主模板 + `templates/scripts/` 下的四个
面板（列表 / 接入 / 编辑 / 三个视图），拆在面板的边界上，标记与文案一字未改。

**渲染风险的分类在服务端**（`webapp/services/warnings.py`）：契约给的是一句
诊断，页面上显示的是一句短话、一个严重程度和一条能照着做的改法 —— 这份
对照表只有一份真源，浏览器端不再自己认契约的标记。

## 环境变量

| 变量 | 默认 | 作用 |
|---|---|---|
| `MIE_PLUGIN_ROOT` | 引擎旁边的 MieNodes 插件目录 | 资产库与 `mie_llm_keys.json` 的所在（默认自动找同级的 `comfyui_mienodes`） |
| `MIE_LLM_KEYS_FILE` | `<插件根>/mie_llm_keys.json` | 密钥文件 |
| `MIE_COMFYUI_URL` | `http://127.0.0.1:8188` | ComfyUI 地址 |
| `MIE_WEB_HOST` / `MIE_WEB_PORT` | `0.0.0.0` / `8200` | 本工作台监听 |
| `MIE_WEB_WORKFLOW` | `webapp/data/mie_h3_storyboard_movie.api.json` | 渲染用的工作流模板 |
| `MIE_COMFYUI_ROOT` | 本机 ComfyUI 根 | 产物目录（`/media` 从这里读） |

## 几个刻意的选择

- **单进程，不开 `--reload`。** 第二个进程会跟渲染队列抢活。任务表在内存里，
  所以工作台重启后任务列表是空的 —— 但渲染产物在磁盘上，不受影响。
- **上传的图片转成 PNG、音频转成 WAV。** 资产库只收这两种字节，而且音频
  一律存成 `NN.wav` —— 不转的话，磁盘上的文件名会撒谎。
- **密钥只显示头尾。** 页面不回显全文。
- **「测试连接」是真实调用，会烧额度。** 额度按天刷新，北京时间早晨 5:00
  之后可重试 —— 额度用完时该等，不该反复重试。
- **契约校验和渲染风险分开报。** 错误 = 契约不收；警告 = 收，但某处贴地
  （比如目标时长正好压在最小可行预算上，实际语速稍慢就会截掉收尾节拍）。

## 测试

```powershell
python -m pytest webapp_tests -q
```

41 个用例，不碰真实资产库：每个用例拿一个临时插件根。

## Licence

GPL-3.0。主题文件（`tokens.css` / `themes.json` / `alpine.min.js`）
来自 `F:\ComfyUIWebToRunWorkflow`，同作者、同许可。
