# H3 Engine 应用预检与《充电线》对照验收

2026-12-18 · [原实施计划](2026-12-18-h3-charger-review-followup.md) · [原片记录](2026-12-18-h3-charger-lan-render.md)

## 哪些细节值得保留

本片观众需要看懂三件事。小猫误以为线坏了，亲手扔掉白线，听见爸爸抱怨停电才愣住。父亲说的是“怎么还不来电，不会晚上也不来了吧。”是否跨过门槛不影响这句反转。拍空手、落脚位置和是否走完整条入场路线均单列观察，除非作者明确指定或影响叙事，不作为本片验收门槛。

一采预览推荐保留 90 / 141 / 175 帧、第二幕明确站在左窗旁、第三幕使用原有表演。三幕硬切合计 406 帧，24 fps，16.917 秒。把拍摄时间留给扔线和听到真相后的反应。不要求作者填写精确秒数或给爸爸额外做首帧。

## P0a　检查实际制作计划

- 创作阶段保留剧本预检。应用阶段的检查、确认、提交和节点 42 使用同一套 `tela_production/preflight.py`。按实际分幕、事件、净交付帧、素材和首尾帧复核，展示目标时长与实际结果。网页统一基准种子 192614，专项实验沿用原种子 192638 起。改第三幕为 209 帧后应用预检显示 440 帧，单查原剧本仍是 406 帧。
- 应用页变更后刷新预检。确认时核对输入、版本与预检摘要。制作记录保存实际计划摘要、逐幕检查、接受的版本及本次图片核对结果。已确认的旧方案首次提交需重新确认。不能编译的草稿仍可保存，缺媒体、摘要变化或编译错误会阻止开跑。
- 时间估算 2.855 / 5.255 / 8.527 秒，实际 3.750 / 5.875 / 7.292 秒。第一幕短于推荐范围，按对白完整接受。第二幕同时扔线计入所在拍，余 0.62 秒不能解释某个动作是否演出。第三幕约差 1.24 秒是风险，单独检查关键对白和反应。入场建议折叠，节点按信息级记录，只有进门承载剧情时才建议额外首帧。保留实验当时预检原文，后来调整了提醒措辞与展示层级。

## P0b 与 P1　执行前对照

- 沿用 V1 素材集合。节点 42 附带版本化 `h3_origin`，节点 50 对解析后的完整计划使用 `takes.digest`。缩进和键序不影响结果。差异优先定位到幕、帧数、种子、重叠、素材、锁帧或提示词摘要。网页要求节点明确支持，旧手工集合缺少来源时注明未校验。
- 本机和局域网 8188 分别提交一次故意错配的任务，均在 50 拒绝，报首幕应为 90 实收 141。42 及上游加载节点运行过，未进入采样。离线用测试替身另证失败发生在采样调用前。独立二采另查来源任务、实际一采存档的分幕计划及文件，不冒用 42 和 50 的校验结论。
- 网页将确认时文件内容摘要与预处理设置一起绑定到每项已选媒体。执行端以实读字节重算核对，覆盖同 ID 换文件或更改裁切。未携带预期摘要的旧手工绑定无法证明字节一致。本轮不改变 Tela。

## P2　创作、站位和环境

- 起草、改稿和导演复核采用先见物再指认的规则。上拍已建立且仍可见即可。画外事物可纯叙述，同一人边说边处置用一次 during，低信息量过渡可省略。不会自动改写台词。
- 比较同一角色的中文源动作、英文执行方向、实际中英文开场站位。第二幕中文写站在窗旁，应用站位写坐在床沿，实送英文动作只写面向左窗，仍能提示。重复站位本身、明确过渡不据此报警。该检查只处理明确的姿势冲突。
- 可选核对空景、构图、首尾帧与关键动作。支持、明确冲突、看不清、未核对四态。本片人工核对，右侧敞门有走廊，左窗被纱帘遮住，无法确认开合。未将其判为缺窗。仅点击识图才向当前模型发送图片与动作，普通保存不调用。核对结果随版本保存，换图或更改相关表演后失效。识图接口使用模拟响应验收，没有调用真实视觉服务。

## P3　局域网实测

使用局域网 V9 8188 的真实模型，每条是一份三幕工作流，960 × 544 一采预览，24 fps。复用其他两幕原一采。原始对照取同分辨率预览，未重复二采。窗边版 stand.mp4 尚未通过 1920 × 1088 标准双采验收，不能据此判断放大后的表现。按样片抽帧、听受影响幕，复查出手时刻和原版收尾。[下载完整审核包](/C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/charger-1217/no-layout/lan-cut/experiments/charger-review.zip)。

| 第二幕种子 | 原站位 | 只改第二幕站位 | 观察 |
|---|---|---|---|
| 192639 | [原预览](/C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/charger-1217/no-layout/lan-cut/experiments/baseline.mp4) | [推荐版](/C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/charger-1217/no-layout/lan-cut/experiments/stand.mp4) | 两版先见白线后指认，喊“扔了扔了”时白线离手。窗边版清楚显示开窗。 |
| 192649 | [原站位](/C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/charger-1217/no-layout/lan-cut/experiments/control2.mp4) | [窗边](/C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/charger-1217/no-layout/lan-cut/experiments/stand2.mp4) | 两版台词完整，均向左抛线。窗边版离窗口更近。 |
| 192659 | [原站位](/C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/charger-1217/no-layout/lan-cut/experiments/control3.mp4) | [窗边](/C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/charger-1217/no-layout/lan-cut/experiments/stand3.mp4) | 两版均可见白线飞向左窗，快速出手见 7.25 秒附近的密集抽帧。 |

同一种子的两版计划差异只有第二幕身份行的开场站位。三个种子下，原站位和窗边站位都能识别丢的是线。这个对照只支持核对图文一致性和出口可见性，无法说明成功率变化。主要收益是图文一致和出口更清楚。拍空手没有稳定、明确的视觉表现。六段都保留了两句童声，没有听到多余人声台词。并未对声音做声纹打分。

| 从原版独立派生 | 交付帧 | 结果 |
|---|---|---|
| [第一幕 124 帧](/C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/charger-1217/no-layout/lan-cut/experiments/phone.mp4) | 124 / 141 / 175 | 手机一直在手，原台词完整，前面多了喘息与等待。原 90 帧也听得清。 |
| [第三幕 209 帧](/C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/charger-1217/no-layout/lan-cut/experiments/entry.mp4) | 90 / 141 / 209 | 爸爸开场已在画面右侧，走向床边，约幕内 2 秒开口。小猫听完转向窗外，尾声有猫叫。这一种子下，未观察到加时带来的叙事收益。 |
| [第三幕加首帧](/C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/charger-1217/no-layout/lan-cut/experiments/start.mp4) | 90 / 141 / 175 | [首帧](/C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/charger-1217/no-layout/lan-cut/experiments/start.png)取旧样片空手小猫，姿态偏低头。第三幕第一帧无爸爸，下一帧右边缘已有爸爸，随后走近，爸爸台词和小猫转头保留。 |

第三幕从 9.625 秒开始。单幕加时组同步改目标时长为 440 帧即 18.333 秒，其他幕不扣帧。长度改变也改变初始噪声的形状。首帧组同时约束小猫姿态和布景，只能说明这一张首帧的效果。第一、三幕各只测一个种子，不能归因到时长或断言首帧能保证具体路线。

## 复验方法和边界

- 8 组各含提交图、预检输出、任务编号、执行历史、一采清单、视频。使用 Python 3.10 以上和 PATH 中的 ffprobe 在包内运行 `python verify.py`。检查实际 42/50 输入、预检摘要、存档摘要、实送提示词、帧数、种子、未变幕缓存键与 PCM 记录和 MP4 帧数。校验通过不代表表演通过。未打包原始角色媒体、模型和 latent，不能脱离资产库重渲染。
- 网页离线 723 通过、11 跳过。入场提示分级后另跑预检、应用及导演审核 77 通过，应用页浏览器 7 通过。计划、Production 和分段测试分别 14、24、15 通过。分组有重叠，不累计计数。测试使用 Craft 0.2.6 源码优先，未采用系统旧版。未执行整套网页直通 GPU 测试，实机走 ComfyUI API。
- 本机、局域网双端节点 42/50 反例见 [执行记录](/C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/charger-1217/no-layout/lan-cut/experiments/p0-dual-report.json)。见 [离线核对结果](/C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/charger-1217/no-layout/lan-cut/experiments/verification.log)。局域网插件改动前分阶段备份至 V9 根目录的 `backup_custom_nodes/H3_20261218_8a1c4b9_lan/`。本机插件使用源码目录链接。本次不修改 Craft、Tela 或历史作品。

[双端加载与文件核对](/C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/charger-1217/no-layout/lan-cut/experiments/deployment.json)

## 评审后追加回归

- 上一轮构图和端到端修复单列为 `8307542`，从暂存区单独导出后验证，网页和浏览器专项 68 项、分段 15 项通过。详见[构图记录](2026-12-18-h3-layout-prompt.md)。
- 本次将开场姿势比对扩展到该角色本幕第一个单人动作。前置对白本身不算移动，静止的多人表演也不会吃掉这次比对。若对白的同步动作、共同走位或进出场已改变开场条件，停止引用旧姿势。新增六个用例，修复前两处漏报、一处误报，修复后均通过。
- 带来源的旧绑定未携带确认摘要时，在使用该媒体的幕中列出“素材内容未校验”。仍允许手工制作。回归中仅第 1、3、5 幕使用柜台构图，仅这三幕出现提示。
- 最终源码复跑，网页离线 731 通过、11 跳过，其中最终预检专项 14 通过。应用页浏览器 7 通过。计划、Production、分段各 14、24、15 通过。以上追加变更只在源码与离线环境验证，未重新部署或渲染。
- 当前靠节点能力位和实收计划摘要检测差异。摘要不同也可能来自手工改图，不能直接归为版本不同。尚未加入两端编译器版本展示。真实视觉服务与窗边版标准二采仍待验证。原审核包保留当时的运行记录。
