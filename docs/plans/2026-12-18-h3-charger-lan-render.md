# 《扔了扔了》三幕硬切版生成记录与复核说明

2026-12-18 · H3 Engine · 局域网 V9 · RTX 4080

[双采成片](/C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/charger-1217/no-layout/lan-cut/review-1218/final.mp4) · [一采预览](/C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/charger-1217/no-layout/lan-cut/review-1218/preview.mp4) · [旧版对照](/C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/charger-1217/no-layout/lan-cut/review-1218/windowstandard.mp4) · [最终剧本](/C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/charger-1217/no-layout/lan-cut/review-1218/storyboard.json) · [实际计划](/C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/charger-1217/no-layout/lan-cut/review-1218/native-production.json) · [最终 API 工作流](/C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/charger-1217/no-layout/lan-cut/review-1218/final.json)

## 先看哪几秒

本次解决了“扔错物品”。第一幕结束时手机仍在小猫手里，第二幕开场她已经拿着白色充电线，随后线圈飞出左窗。第三幕爸爸说完停电，小猫空手望向窗外。四句对白听得清，父女声源能区分。爸爸从门口走入、女儿扔完线后拍手这两项表演没有完整呈现。

| 时间（24 fps，帧号从 0 起） | 可直接核对的画面 | 检查点 |
|---|---|---|
| 0–3.750 秒，0–89 帧 | [第一幕和全片抽帧](/C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/charger-1217/no-layout/lan-cut/review-1218/final.jpg) | 手机背面朝向观众，小猫双手持机。充不进电靠台词交代，画面没有演示充电图标或插拔。 |
| 3.750–9.625 秒，90–230 帧 | [7.37 秒起的扔线连帧](/C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/charger-1217/no-layout/lan-cut/review-1218/final-throw.jpg) | 硬切后先看到一卷白线和插头，再听到“这根线”。约 7.6 秒线圈离手，向画面左侧飞出窗外。没有明显拍手。 |
| 9.625–16.917 秒，231–405 帧 | [第三幕开场及父亲对白连帧](/C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/charger-1217/no-layout/lan-cut/review-1218/final-dialogue.jpg) | 爸爸开场已在床边，没有完整进门。说话时小猫没有明显跟读，随后愣住、扭向左窗。片尾另有一声短促猫叫。 |

**建议评审先看新旧成片，再看下文归因。** 旧版也用了两次硬切。两版还同时改变了台词分配、动作、前两幕帧数和发声时机。当前只验证了这组改法在这次采样中有效，不能由此断定硬切比续接更好，或某一句提示词单独解决了问题。

## 1. 从素材到本次改稿

原段子的反转是女儿把停电误判为线坏，父亲一句话才揭晓真相。前几轮尝试过剪线、扔进垃圾桶。按作者后来的选择，改成扔出窗外，保留第三幕停电的包袱。

[旧剧本](/C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/charger-1217/no-layout/lan-cut/review-1218/windowstoryboard.json)和[旧计划](/C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/charger-1217/no-layout/lan-cut/review-1218/windowproduction.json)中，第一幕先拿手机，随后放到一旁，又在充电线尚未出现时说“肯定是这根线坏了，扔了扔了！”。第二幕才拿线，整幕无对白。旧版画面中手机被扔走。台词指向的东西还没出现，手机又是唯一清楚可见的手持物，构成了可能的误导。模型内部如何选定物体没有直接证据。

这次复用已选好的父女角色和卧室图，手工改写已有 V2 剧本及应用方案，调用 Craft 的 `validate_v2` 和 H3 Engine 的 `compile_application`。没有重新走网页空白会话、真实大模型起草、图片编辑或配音生成。这是一次改稿到成片的验证，不能用它证明助手已经能自动写出相同分镜。

| 幕 | 旧版 | 本次安排 | 帧数变化 | 种子 |
|---|---|---|---:|---:|
| 1 | 拿手机、放手机，提前说扔线 | 始终双手拿手机，只说充不进去电 | 141 → 90 | 192638 |
| 2 | 拿线、扔线，无对白 | 开场即拿线，指认之后边说边扔 | 107 → 141 | 192639 |
| 3 | 爸爸揭晓停电，小猫看向窗外 | 保留相同剧情与父亲台词 | 175 → 175 | 192640 |

前两幕长度不同，不能按相同种子视为同一份初始噪声。三幕各对应一次一采，幕内各只有一个 `[Shot 1]`，中景、固定机位。两处切点均为 `hard_cut`，画面和声音历史为 0，无重叠混合。省略放手机、拿起线的过渡，让观众通过切点理解动作。

## 2. 确认过的时间线与实送内容

[剧本事件](/C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/charger-1217/no-layout/lan-cut/review-1218/storyboard.json)中 `event_001…011` 分别对应 `b1…b11`。下表列剧本意图，成片缺项见上表。

| 幕 / 拍 | 角色 | 动作或逐字台词 |
|---|---|---|
| 1 / b1 | 女儿 | 双手捧一部手机，低头皱眉，手机底边被手挡住。 |
| 1 / b2 | 女儿 | 疑惑地说“怎么充不进去电啊？” |
| 2 / b3 | 女儿 | 在敞开的左窗旁举起一卷白色充电线，低头端详。 |
| 2 / b4 | 女儿 | 斩钉截铁地说“肯定是这根线坏了！” |
| 2 / b5 | 女儿 | “扔了扔了！”同时扬手把整卷白线抛出左侧敞开的窗户。 |
| 2 / b6 | 女儿 | 看着线圈消失，拍拍空手。 |
| 3 / b7–b8 | 女儿、父亲 | 女儿空手坐在床沿，得意地笑。父亲从右侧门口进来。 |
| 3 / b9 | 父亲 | “怎么还不来电，不会晚上也不来了吧。”女儿闭嘴。 |
| 3 / b10–b11 | 女儿 | 笑容消失，睁大眼睛，扭头望向左窗，呆住。 |

第一幕英文动作写明 `Both hands keep holding the phone steadily against the chest throughout the shot.`。第二幕 b3 建立道具，b4 沿用上一拍可见的线圈。b5 的抛线动作只写入这句对白的 `during`，不再另起一条相同动作。实送句节选如下。

```text
Next, <Subject 1> (S1) using <Audio 1> speaks aloud while tossing the entire coil of white charging cable out through the open window on the left with one sweep of the arm: <d>[Chinese] 扔了扔了！</d>
```

**仍有一处数据矛盾。** [改稿脚本](/C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/charger-1217/no-layout/lan-cut/review-1218/make.py)循环中给三幕都写入了“左侧床沿坐着”。因此第二幕中文动作写“站在敞开的窗前”，[应用数据](/C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/charger-1217/no-layout/lan-cut/review-1218/native-application.json)里的 `blocking_en` 和实际角色卡却写 `sitting on the left edge of the bed`。英文动作只明确面向左窗、拿线，没有明确站立。这次成片小猫站在窗边床面上。复核时请保留原始证据，下轮再把第二幕独立站位写清楚。

## 3. 应用剧本与逐幕参考

沿用花裙小猫演女儿、猫爷爷演父亲。参考图是两张角色肖像和一张卧室空景，声音取两人的现有声样。肖像附带角色外貌描述，声音槽选“仅用声样”。没有构图合成图、首尾帧或参考视频。卧室图只负责环境，白线、持物动作、敞开的左窗都由动作和镜头文字要求呈现。

| 幕 | Picture 顺序 | 画内角色 | 实际发声及声样 |
|---|---|---|---|
| 1、2 | 小猫、卧室 | Subject 1 女儿 | 女儿 S1 / Audio 1 |
| 3 | 小猫、猫爷爷、卧室 | Subject 1 女儿、Subject 2 父亲 | 只有父亲 S1 / Audio 1，女儿不绑定当幕音频 |

编号逐幕重排。第三幕有明确的 `Absent until entry: <Subject 2>.` 和从右侧门口进入的动作，但画面还是提前出现父亲。这里要区分“已写入”和“演出来”。仅凭这条片不能推断提前出现的原因。

[素材映射及 SHA-256](/C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/charger-1217/no-layout/lan-cut/review-1218/assets.json)按角色 ID 加媒体类型定位，肖像和声音可共用角色 ID。局域网使用 `input/h3_engine/charger_lan_cut/` 下的相对路径。审核包不附原始肖像、声样、模型权重和 latent 张量。换机复跑需自备对应文件并校验哈希。

## 4. 远端实际经过

所有模型采样、解码和 MP4 组装均在 192.168.31.150 的 V9 ComfyUI 8188 完成。本机负责改稿、编译、提交和检查。没有向本机 ComfyUI 提交任务。

1. **先出预览。** 远端旧版 H3 Engine 缺整片调度节点，Tela 0.22.0 已有单段采样能力。把编译好的三幕写入[一张预览图](/C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/charger-1217/no-layout/lan-cut/review-1218/preview.json)，依次对应节点 302、322、342。各幕独立 Ref2VA，图内用 ImageBatch、AudioConcat、CreateVideo、SaveVideo 输出一个 MP4。没有手工拼接分段视频。
2. **备份和升级。** 预览完成、队列空闲后，备份到远端 V9 根目录下的 `backup_custom_nodes/H3_20261218_8a1c4b9_lan/`。同步本机 H3 Engine 运行文件、Craft 0.2.6、Prompt 0.2.2，保留原 Tela。文件比对通过后用 Manager 重启远端 ComfyUI。H3 源码基于 `6c7767f`，包含当时工作区修改，不能仅用该提交号代表全部运行内容。
3. **中止一次错误提交。** 我复用的旧工作流让节点 50 的 `plan_json` 仍然是旧版字面量，只有素材接了节点 42。日志里第一幕跑了 141 帧，预期为 90 帧。中止该任务后检查旧计划为 141 / 107 / 175 帧。这次记录标为 `execution_interrupted`，不能作为成片证据。
4. **正式双采。** 在[最终工作流](/C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/charger-1217/no-layout/lan-cut/review-1218/final.json)里由 42 号节点直接编译 [application_json](/C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/charger-1217/no-layout/lan-cut/review-1218/native-application.json)。50 的 `plan_json` 接 `[42, 0]`，`asset_collection` 接 `[42, 1]`。50 → 53 完成一采与存档，60 读取 53 输出的版本做独立二采，63 保存二采版本，52 读 63 解码组装，90 → 91 写片。首轮预览和正式双采分别执行了一采。正式二采复用同一工作流中的一采存档。
5. **出片后复核。** 对照服务器执行历史、[重编译计划](/C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/charger-1217/no-layout/lan-cut/review-1218/native-production.json)、[一采清单](/C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/charger-1217/no-layout/lan-cut/review-1218/first.take.json)和[二采清单](/C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/charger-1217/no-layout/lan-cut/review-1218/refine.take.json)。三幕的实际提示词与预览逐字一致，帧数和种子一致。二采逐幕引用对应的一采，32 kHz PCM 哈希全相同。这里比较的是采样存档，未把 MP4 有损编码后的音轨当成无损 PCM 校验。

| 远端任务 | ComfyUI prompt ID | 结果 |
|---|---|---|
| [预览](/C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/charger-1217/no-layout/lan-cut/review-1218/preview-execution.json) | `35c20c2c-3f0f-430e-bc22-ce698ba2dbc8` | 约 4 分 47 秒，960×544 |
| [旧计划误接](/C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/charger-1217/no-layout/lan-cut/review-1218/aborted-summary.json) | `7a101526-e9e3-4d1b-8b4b-8525873ba774` | 约 3 分 25 秒后主动中止 |
| [正式双采](/C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/charger-1217/no-layout/lan-cut/review-1218/final-execution.json) | `18407c07-4bd1-4265-b831-b268479629b0` | 约 19 分 08 秒，1920×1088 |

耗时按服务器开始和结束事件相减。正式成片相对远端 ComfyUI 目录的路径为 `output/h3_chains/charger_lan_1218/standard_00001_.mp4`。ffprobe 核对为 406 帧、24 fps、视频 16.916667 秒、音频 16.916656 秒。

## 5. 复跑参数和复核步骤

| 参数 | 一采 | 独立二采 |
|---|---|---|
| 模型 | Ref2VA INT8 ConvRot | FL2VA INT8 ConvRot |
| 画布 | 960×544 | 1920×1088 |
| LoRA | Pika Flex Ref2VA，强度 1 | TaoMate H3 3step，强度 0.75 |
| 采样 | pika_6，6 步，denoise 1 | euler，3 步，denoise 0.2 |
| 视频 VAE / 显存预算 | INT8 ConvRot / 8 GB | FP16 / 12 GB |

两阶段都是 default 调度器、video_shift 12、audio_shift 3、Qwen3VL 32B INT8 ConvRot 文本编码器、FP32 音频 VAE。放大使用远端现有 `minimax_h3_latent_upscaler_3d_conv_v1_bf16.safetensors`。精确文件名和接线以最终 API 工作流为准。

- **离线检查**　在解压目录运行 `python verify.py`（Python 3.10 以上，无需模型或网络）。它校验文件摘要、应用与剧本、工作流接线、两份 take ID、逐幕实际提示词、二采来源和 PCM 哈希。执行结果应显示三行匹配和 PASS。它不能判定口型、音色或表演质量。
- **人工检查**　对照 3.75 秒和 9.625 秒前后各半秒，再看 7–9 秒和父亲说话段。建议分别给出持物、扔线、入场、音色、口型、反转表情六项判断，留时间点。核对 b4 时请看上一拍建立的线圈能否持续看清，别只查 b4 文本里有没有独立动作。
- **需要 GPU 复跑时**　确认插件、模型、输入哈希和队列，使用 `final.json` 作为 ComfyUI API 的 `prompt` 对象。它不是可拖入画布的前端工作流。已有存档可能命中缓存，若要重新采样，用独立输出环境并保留原版本。`make.py` 是当时从已有应用改稿的原始脚本，依赖原目录与两仓源码，仅供追溯，独立审核无需运行。

## 6. 请第三方重点判断

1. 这次把“指认物体”和“处置物体”放进同一幕，让线圈从上一拍延续到台词当下，是否比规定每个对白拍都重复写拿线动作更适合沉淀成剧本规则？
2. 第二幕站位冲突和第三幕提前入画，应分别怎样在应用前检查和实机验收中记录？若要验证因果，下一轮可只改第二幕站位，固定其余参数。
3. 本次误接发生在复用的测试工作流。建议检查正式入口能否在提交前发现计划与素材不同源，或将执行前的帧数、种子、对白摘要与获批版本核对。没有证据表明网页默认工作流也有这一错误。

本记录保留原始版本及已知偏差。未修改产品规则，也未做多种子稳定性验收。
