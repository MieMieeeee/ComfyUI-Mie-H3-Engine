# H3 Engine 社区项目与技术参考

2026-12-16 · 供剧本、应用和渲染维护者共同查阅。收录本轮评审提及的项目。源码链接固定到核对版本，目录和规范链接跟踪上游。未运行社区工作流或 GPU。社区个案不能证明模型能力上限。

## 官方规范和问题记录

- [MiniMax 集成目录](https://github.com/MiniMax-AI/awesome-minimax-h3-integration)用于发现项目。以 [Ref2VA 六段结构](https://github.com/MiniMax-AI/MiniMax-H3/blob/main/.agents/skills/h3-prompt-writing/references/ref-en.txt#L13-L22)、[主体与素材](https://github.com/MiniMax-AI/MiniMax-H3/blob/main/.agents/skills/h3-prompt-writing/references/ref-en.txt#L39-L68)、[音色绑定](https://github.com/MiniMax-AI/MiniMax-H3/blob/main/.agents/skills/h3-prompt-writing/references/ref-en.txt#L92-L105)、[发声编号](https://github.com/MiniMax-AI/MiniMax-H3/blob/main/.agents/skills/h3-prompt-writing/references/ref-en.txt#L260-L278)、[多人示例](https://github.com/MiniMax-AI/MiniMax-H3/blob/main/.agents/skills/h3-prompt-writing/references/ref-en.txt#L310-L338)和[基础对白与旁白规则](https://github.com/MiniMax-AI/MiniMax-H3/blob/main/.agents/skills/h3-prompt-writing/references/base-en.txt#L127-L142)为编译依据。
- [多轮串音 #100](https://github.com/MiniMax-AI/MiniMax-H3/issues/100)报告两句与四句轮答表现不同，样本小，且其口型正确。另见[多人音色污染 #17](https://github.com/MiniMax-AI/MiniMax-H3/issues/17)、[ComfyUI #15454](https://github.com/Comfy-Org/ComfyUI/issues/15454)。音色、台词、开口对象和旁人串嘴分别验收。
- [画外声音驱动出镜人口型](https://huggingface.co/Comfy-Org/MiniMax-H3/discussions/44)说明明确闭嘴仍可能失败。不得把提示词检查等同于成片验收。

## 已核对的源码和技术文档

| 项目与证据 | H3 Engine 的取舍 |
|---|---|
| [Alianess 检查器](https://github.com/Alianess/minimax-h3-director-prompts/blob/56204651bab14b66f67239d87db8ee97880dfd8a/%E6%8A%80%E8%83%BD/minimax-h3-director-prompts/scripts/check_clip_package.py#L172-L191)及[整片对账](https://github.com/Alianess/minimax-h3-director-prompts/blob/56204651bab14b66f67239d87db8ee97880dfd8a/%E6%8A%80%E8%83%BD/minimax-h3-director-prompts/scripts/check_clip_package.py#L241-L267) | P0 取已确认事件为基准，独立核对最终每句、角色、顺序和标点。逐条比对，避免拼接后掩盖句界改变。 |
| [imbutus 声样绑定](https://github.com/imbutus/ComfyUI-MiniMaxDirector/blob/dc38ef9c5ec9f905e81d548fa14ec7aff8f92bfd/src/minimax_director/compile.py#L382-L412)及[画外音](https://github.com/imbutus/ComfyUI-MiniMaxDirector/blob/dc38ef9c5ec9f905e81d548fa14ec7aff8f92bfd/src/minimax_director/timeline.py#L446-L494) | P0 定义段绑定发言人和音色。口型限定到实际在场主体，不自动添加视线或动作。 |
| [MiniMax Forge](https://github.com/KillMeINoobs/MiniMax-Forge/blob/d5683b5b1e2ab7fe5af6193ec93839a1944e4cc0/.agents/skills/minimax-h3-prompt-director/references/dialogue-audio.md#L54-L62) | P0 区分普通画外对白和旁白。内心声音复用人物身份，出镜本人保持闭嘴。 |
| [seesee75 段间对白](https://github.com/seesee75-commits/ComfyUI-MiniMaxH3-Director/blob/6664d75f459d06a9672ac8fbf28ffec59fbaf71a/ng/core/shot_share.py#L138-L150)、[续接运镜](https://github.com/seesee75-commits/ComfyUI-MiniMaxH3-Director/blob/6664d75f459d06a9672ac8fbf28ffec59fbaf71a/ng/core/part_prompt.py#L152-L161)、[人物兜底](https://github.com/seesee75-commits/ComfyUI-MiniMaxH3-Director/blob/6664d75f459d06a9672ac8fbf28ffec59fbaf71a/ng/core/builder.py#L329-L349) | P1 对跨段镜头起点距段尾不足两秒的情况提示风险，检查是否重复运镜。不要把未知说话人指派给唯一出镜者。 |
| [drama-skills](https://github.com/zenstory-ai/drama-skills/blob/ee32e7be411934297ccdae0c3f28d590b8f7881a/skills/short-drama-video-prompts/references/minimax-h3.md#L18-L29) | 依据用途区分角色图、构图、首尾帧。其工作流互斥条件不能覆盖 Tela 独立的 frame_locks 能力。 |
| [Kiwi](https://github.com/Kiwi-shijie/ComfyUI_MiniMaxH3_Smart_Director/blob/31a3b88f782dd108f6f944995d6d146e6db422d6/nodes.py#L1440-L1478) | P2 连续动作视频或原声按时间截取，角色音色参考可跨段完整复用。禁止优化器改对白。 |
| [AIMixer 时间轴](https://github.com/AIMixer/ComfyUI_MiniMaxH3_Director/blob/6aad6daaa8b80f4231ba624a5a85bcaf4df9fe26/director/gen_timeline.py#L545-L568)及[原声说明](https://github.com/AIMixer/ComfyUI_MiniMaxH3_Director/blob/main/docs/r2v-source-audio.md) | 公共提示词与本段一起检查。固定原声与音色参考分开，不能把已有音轨当成新发言人。 |
| [phileiny 实验记录](https://github.com/phileiny/h3-storyboard-skill/blob/main/skills/h3-storyboard/SOURCES.md) | P1 关注密集表情、似要开口、画外视线和对白挤占时长。对照实验修正了关于对白标签的早期归因。单例音色偏差不代表声样只能驱动嘴。 |

## 第三方补充的项目索引

以下仅登记定位和评审建议，未逐一复核行为。使用前核对对应版本和工作流。

| 项目 | 关注点 |
|---|---|
| [Hawk](https://github.com/Srioff-ashish/Hawk-Minimax-H3-Directory) | 分段导演台，比较时间轴操作。 |
| [Stubelius](https://github.com/stuubszzz/Stubelius-Ultimate-H3) | 导演台与原轨工作流。复用声音仍需检查画面口型。 |
| [M1cr0Bytes](https://github.com/M1cr0Bytes/MiniMax-H3-Director-Studio_V2) | 分段送采样及预览交互。 |
| [huangserva](https://github.com/huangserva/ComfyUI_MiniMaxH3_Director) | AIMixer 工作流生态，关注复用入口。 |
| [AICG3D](https://github.com/JGRFW/comfyui-AICG3D) | 参考台词估时和切段，不固定性别对应的发言人编号，不强制每句切镜。 |
| [shuohao](https://github.com/eternityspring/shuohao-skills) | 分阶段创作，保留上游审定原词。 |
| [ccisnice](https://github.com/ccisnice/minimax-h3-director-skill) | 按素材职责绑定，视频自带声音不自动用作声样。 |
| [unknowlei](https://github.com/unknowlei/minimax-h3-opencode-skills) | 按参考职责选择模式，互斥条件需结合后端能力。 |
| [Songssx](https://github.com/Songssx/ComfyUI-MiniMaxH3-TimelineDirector) | 按时间窗取连续参考，避免每段从头播放。 |
| [vizart](https://github.com/vizart-vj/ComfyUI-MiniMax-H3-LongMedia) | 研究锁原声、分段和避免双重混音。 |
| [sjh00](https://github.com/sjh00/minimax-h3-storyboard-prompt-skills) | 核对姿态、手部、道具归属、视线和轴线。交接必须有剧本依据，禁止自动补递物。 |
| [ChainDirector](https://github.com/luxu1999/ComfyUI-MiniMaxH3-ChainDirector) | 比较跨段续接，保留后续段仍需使用的身份参考。 |
| [Painter](https://github.com/princepainter/ComfyUI-PainterNodes) | 检查简写的标点与镜号转换，禁止改动已确认台词。 |
| [TFboy1](https://github.com/TFboy1/oh-my-minimaxh3-director) | 仅作创作表达参考，维持单一提示词输出格式。 |

## 本地评审和执行边界

- [R4.1 旧基线](2026-12-15-h3-r41-r5-validation.md)曾用抽帧和整段听感判断。撤回轮答四条声线通过的推断。九条兔妈妈抽帧均见字幕，B 版未达到边笑边说。
- [发言人绑定评审](2026-12-15-h3-speaker-binding-opinion.md)与第三方《H3 多人发言归属与提示词调查结论》均建议解除四处错误预检，只补必要口型。原始评审保存在发起人工作区。
- [应用编译](../../tela_production/application.py)决定引用和时间，[采样入口](../../tela_production/segments.py)分别传参考与边界锁图。只在 H3 Engine 内改编译、预检和审核。剧本端保留稳定人物 ID，Tela 不改词。
- 下一轮经授权再对照兔妈妈三种演法与轮答 4+2、2+2+2。后者仅画面续接 22 帧，音频历史 0。保持净帧数，另评字幕，不能断言拆段一定有效。P2 保留原轨与声纹辅助核验方案。
