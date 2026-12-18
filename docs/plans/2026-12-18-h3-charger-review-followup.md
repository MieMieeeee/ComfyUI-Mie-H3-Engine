# 《扔了扔了》两份评审的离线复核

2026-12-18 · [原始生成记录](2026-12-18-h3-charger-lan-render.md) · [离线预检结果](/C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/charger-1217/no-layout/lan-cut/review-followup/preflight.json) · [复核脚本](/C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/charger-1217/no-layout/lan-cut/review-followup/preflight.py)

这次用原始剧本、方案和存档回查。未重新采样，未改动原审核包和产品代码。**本片的反转和道具指代成立，进门与拍手两项没有完整演出。单次过片不等于整套生成规则已验收。**

## 1. 事后补跑的预检

上次手工改稿只调用了 Craft 校验与 Production 编译，漏了创作端的预算和交付检查。以下警告是本次补跑所得，不能回填成当时已知的审核结果。

- 原审核包 `verify.py` 已重跑通过。它仅需 Python 标准库，不能替代剧情和时长预检。
- 本机默认 Python 3.12 加载 Craft 0.2.0，实际拒收 `event_beats`、`timing_mode` 等六个字段。复核脚本优先加载 F 盘 H3 Engine、Craft 0.2.6 和 Prompt 0.2.2 源码。没有改系统安装。
- 用 `validate_v2` 校验原剧本，用 `production_review.review(board, include_delivery=True)` 回查。这里的 `review` 接收剧本，重新推导默认分幕。它不会检查原应用的每一项改动。另用实送应用、基准种子 192638 重新编译，确认与原计划全等，并对照实送净帧数计时。

| 幕 | 实际秒数 | 使用完整剧本估算 | 余量 | 本案处理 |
|---|---:|---:|---:|---|
| 1 | 3.750 | 2.855 | +0.895 | 90 帧低于建议范围。已回听且开口者正确，本次接受。 |
| 2 | 5.875 | 5.255 | +0.620 | 时长未告警，拍手仍不明显，需人工核对。 |
| 3 | 7.292 | 8.527 | −1.236 | 风险成立。保留原片作为展示样本，入场表演未通过。 |

第一份评审的第二幕 4.98 秒在省略 `asset=board` 时可以复现。完整 `net_v1` 估算将 b5“扔了扔了！”的 4 / 5.5 + 0.2 ≈ 0.927 秒与同步动作的 1.2 秒取较大值，多约 0.273 秒。[Craft 计时逻辑](/F:/ComfyUI-Mie-Craft/mie_craft/script/contract.py#L632)和[网页预算入口](/F:/ComfyUI-Mie-H3-Engine/webapp/services/production_review.py#L67)据此一致。

`warnings` 原文

> scene_03 按制作计划约 7.29 秒，台词与独立动作预计需要 8.53 秒，本段预计容纳不下，请核对实际语速和动作。 · speech and action budget too tight for a slow delivery

`delivery.checks` 原文，第一幕 event_001、event_002

> 采样 90 帧，短于约 124 帧的训练范围下限。请回听整句并核对开口者。换场或明确指定切点时保留边界，发音完整无需为凑帧数加停顿。

2 秒是入退场估算参数。1.236 秒是整幕估算缺口，不能据此认定模型为节省时间删掉了进门。建议把两类检查和每条处置意见连同实际提交计划留档，允许有理由地接受风险。

## 2. 逐项核实

- **旧片。** [旧版第一幕](/C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/charger-1217/no-layout/lan-cut/review-followup/old.jpg)中手机向下离手并出画，观众看不到落点，无法从这些帧判定她是放下还是抛弃手机。[旧版第二幕](/C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/charger-1217/no-layout/lan-cut/review-followup/old-throw.jpg)确实另有扔线和拍手。原记录“手机被扔走”应理解为观众可能产生的判断。旧版提到线时画面里看不到线，实际扔线时却无对白。新版让 b3 建立线圈，b4 沿用，b5 用 `during` 边说边扔。两版都是硬切，且第二幕从没有声样变为绑定小猫声样，不能做单变量归因。
- **站位。** 第二幕中文动作站在窗前，应用站位为坐在床沿。实送角色卡写了 `Opening position: sitting on the left edge of the bed.`，镜头正文写 `faces left beside a wide open window`。坐姿约束确实进入了模型，英文正文没有明确写站立。应对照中文动作、英文动作与应用站位三者；重复站位本身很常见，不能凭相同就报错。优先提示同一角色在同一开场出现相反姿势、且无起身或坐下过渡的情况。
- **入场。** 取自远端输入的[卧室图](/C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/charger-1217/no-layout/lan-cut/review-followup/room.jpg)已对照 SHA-256，右侧有敞开房门，左侧有窗帘，未清楚显示窗户敞开。[第三幕首帧](/C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/charger-1217/no-layout/lan-cut/review-followup/entry.jpg)中父亲已经在床边。剧本先是女儿独自表演的 event_007，随后 event_008 父亲才入场。因此“开场已可见”和“没有演出从门口走入”同时成立。编译器已经写了 `Absent until entry`，有进出场时[有意省略全程固定阵容](/F:/ComfyUI-Mie-H3-Engine/tela_production/prompts.py#L169)。不能据单片认定肖像图导致提前出现；若入场关键，可单独测试无父亲的首帧。

## 3. 产品优先级与验收条件

1. **先保证审的是同一版。** [网页入口](/F:/ComfyUI-Mie-H3-Engine/webapp/services/application_render.py#L66)重新编译本地计划并写入 50，素材取自 42；本次错误出在手工复用旧图。建议 42 将规范化计划摘要附在 H3 输出的素材集合元数据中，50 比对实收计划，失败时提示具体差异。无需作者再接一根线。兼容旧手工集合但标明未校验；网页正式路径应检查远端支持该能力。用旧计划加新应用复现，断言没有调用采样器；同计划仅 JSON 排版和键序不同应通过。摘要需要覆盖整份计划，包括种子、参考顺序、剪点和提示词。
2. **明确摘要能证明什么。** [当前缓存指纹](/F:/ComfyUI-Mie-H3-Engine/tela_production/media.py#L80)用于判断是否重新执行，未把期望计划传到 50。计划摘要一致无法证明同 ID 图片或声样内容没变，后者需另比对素材内容哈希和预处理。节点运行时拦截可争取零采样调用，不承诺提交前拦截、零耗时或完全不加载模型。
3. **补创作与应用复核。** 把“关键道具在指认时可辨认，前拍已建立且仍可见即可，同步处置只写一次”放入起草、改稿和导演审核。允许纯叙述提到画外物体。应用确认时再对实际站位、帧数、绑定复查，报告带幕号和事件号。作者无需手填秒数。
4. **后续实验分开做。** 先只改第二幕站位，保留其余条件。入场另用第三幕，分别测试只增加时长、只加不含父亲的首帧。增加帧数会改变噪声张量，不能视作完全同噪声实验。先逐帧检查父亲首次可见、过门、开口及女儿反应，再决定是否扩到多种子。

## 4. 追加复核与实施边界

[CPU 复核脚本](/C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/charger-1217/no-layout/lan-cut/review-followup/compatibility.py) · [原始结果](/C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/charger-1217/no-layout/lan-cut/review-followup/compatibility.json) · [前次预检输出](/C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/charger-1217/no-layout/lan-cut/review-followup/preflight.json)

本节覆盖前文尚未定案的实施细节。复核只读取审核包，在内存里改应用时长，并用 CPU 上的占位张量检查 `group_for`。没有调用采样器或验证旧版 Tela Loop 的其他消费者。

### P0a　按最终方案预检

- 保留创作端的 `review(board, include_delivery=True)`。它从剧本重新推导默认分幕，不能单独承担应用确认和提交时的检查。复现时只把应用中第三幕从 175 改为 209 帧，实际计划为 440 帧，但剧本预检仍返回 406 帧。只改第一幕到 124 帧也有同样差异。
- 应用页检查、确认与提交共用同一套函数，输入为最终 handoff 和同一基准种子编译的 plan，按每幕实际事件集合、净交付帧、连接方式、素材和首尾帧复核。保留剧本目标与实际总长两个数值。警告以幕号、事件 ID、风险、建议和处置结果留档；复用确认只对同一应用版本、输入摘要与计划摘要有效。检查与提交使用一致的种子策略，避免当前检查默认 0、提交默认 192614 引发误判。
- 极简模式保留一次确认，允许用户接受短片、时长紧张、未做视觉核对等风险。缺文件、计划冲突等执行错误才阻断。直接使用节点 42 时应走同一套不依赖网页的核心检查并输出提示。节点 42 单独看不到 50 的实收计划，不能替代下项比对。
- 复用一采直接二采时不会经过 42 和一采节点。保留现有版本、输入与来源校验，并核对所选一采版本记录，避免把独立二采误记为已通过 42/50 校验。

### P0b　保持 V1 接口，单独标记计划校验能力

- 现有 [group_for](/F:/ComfyUI-Mie-H3-Engine/tela_production/segments.py#L85) 检查版本与所需媒体字典，未限制额外顶层字段。实测版本 1 增加可选 `h3_origin` 与原集合的三幕分组相同；直接改成版本 2 会被拒。老计划配新集合仍能完成旧版分组，证明当前缺少同源检查。
- 建议保留 V1 插口与集合版本，扩展字段独立标记版本。42 附带规范化整份计划的摘要，以及逐幕长度、种子、提示词摘要、素材顺序等诊断数据。50 解析 JSON 后复用 [takes.digest](/F:/ComfyUI-Mie-H3-Engine/tela_production/takes.py#L12)，在分组与 build 前比对；摘要不符直接报告首个不同字段。实测仅缩进和键序不同可得到同一摘要。整份比较还须涵盖全局前缀、历史帧、首尾帧与其他影响实际采样的字段。
- 旧手工集合无摘要时标为未校验。网页通过节点能力标识确认双方支持；新流程声明要求校验却缺字段应报错。老节点能读扩展字段不等于能执行比对。上线前要在本机与局域网实际加载的版本分别验证。验收为旧计划配新集合不触发采样，不承诺上游模型加载耗时为零。
- P1 再核对同 ID 的媒体字节与预处理。需将确认时记录的预期摘要与执行时实际加载结果对照。单独由执行端计算并回传自己刚读出的哈希，无法证明与确认时相同。

### P1 / P2　道具、站位与动作所需环境

- 指认或处置时让观众看清对象，允许上拍建立后保持可见。只提到画外事物不作强制要求。同步处置放进本人对白的 during。拍手未明显演出仍是观察结果，不能从 0.62 秒余量推断原因，拍手本身的 1.2 秒已计入估算。
- 对照中文源动作、英文 direction、实际中文 blocking 和英文 blocking_en。按同一幕开场、同一角色检查明确相反的姿势；识别起身、坐下和走位过渡。相同站位反复使用本身不提示。不能以英文缺少站立为由忽略本案中文的站坐冲突。
- [当前导演复核](/F:/ComfyUI-Mie-H3-Engine/webapp/services/author_review.py#L277)只收文字。创作端应列出重要动作需要的物体、位置、开合状态和可达性；应用端按实际绑定的空景、构图、首尾帧分别核对。能识图时可由视觉模型辅助，未配置识图时给出人工核对项。记录“已支持、明确冲突、看不清、未核对”。纱帘遮挡时窗户是否敞开属于看不清，不应自动判为没有窗。可修改参考图、改动作或接受风险。关键入场可选不含入场者的首帧，默认不强制。

### P3　实验帧数与总时长

| 条件 | 三幕帧数 | 总帧数 | 24 fps 总时长 |
|---|---|---:|---:|
| 原片 | 90 / 141 / 175 | 406 | 16.917 秒 |
| 只改第二幕站位 | 90 / 141 / 175 | 406 | 16.917 秒 |
| 只给第三幕加时 | 90 / 141 / 209 | 440 | 18.333 秒 |
| 只给第一幕加时 | 124 / 141 / 175 | 440 | 18.333 秒 |
| 只给第三幕增加独立首帧 | 90 / 141 / 175 | 406 | 16.917 秒 |

各实验从原片独立派生。加时组同步记录新的目标总长和实际总长，不从其他幕扣时间。若要求总时长锁定，另设重新分配组，不将其当成单变量。175 帧改为 209 帧后第三幕约 8.71 秒，可覆盖现有 8.53 秒估算，但并不保证进门表演会恢复。尚未运行这些成片实验。
