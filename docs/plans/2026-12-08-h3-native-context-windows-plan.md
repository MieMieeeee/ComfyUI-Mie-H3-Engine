# H3 Engine 原生窗口长镜头接入计划

2026-12-08 · 待实现

## 目标

让 H3 Engine 能用 ComfyUI 官方窗口采样完成一条连续长镜头。新入口的推荐预设是 6 步 LCM，前 4 步顺序续写，后 2 步融合重叠区域。用户通过这个入口生成一条逻辑镜头，仍可用 H3 Engine 的分段保存、镜头审核和重跑流程管理成片。

现有 RGB Guide 和 Latent Guide 仍用于逐镜续写。原生长镜头模式由用户选用，已保存的工作流和 Plan 按原有配置继续运行。

## 本地验证

测试使用 RTX 5080 16 GB、576×320、24 fps、1127 帧（46.96 秒），同一条固定机位提示词、种子 18471、H3 FL2VA Pruned Int8 ConvRot、Pika H3 Flex FL2VA LoRA（强度 1）和 6 步 LCM。三组在同一个官方 ComfyUI 快照上运行，复用 V9 的 Python 和模型。

| 方式 | 工作流总耗时 | 整卡显存峰值 | 观察 |
|---|---:|---:|---|
| RGB Guide | 230.7 秒 | 15,600 MiB | 后段轻度偏暗、颜色变浓、纹理变硬 |
| Latent Guide | 225.1 秒 | 15,608 MiB | 直接继承 sampled latent，亮度和纹理较稳 |
| 官方 4+2 | 197.5 秒 | 15,729 MiB | 四个接点的画面跳变最低，整体成片观感最好，后段仍有轻微纹理软化 |

官方组比 RGB Guide 快约 14%。三组均已验证画面和音频输出。官方组的起始构图与另外两组不同，这个单样本支持优先接入，画质趋势以各组自己的首段为基准。`res_multistep` 已通过 124 帧双窗小样，长片质量和耗时待验证。官方组原型从 `SamplerCustomAdvanced` 接至解码与 `SaveVideo`，完整接入 H3 Engine 的审核和检查点还需验收。

直接复跑可以使用本机 `E:/CC/data/TELA/h3-engine-window-ab/` 里的 `official-4-plus-2.api.json`、`rgb-guide.api.json`、`latent-guide.api.json`。同目录有 `run-metrics.json`、`comparison-metrics.json`、`head-middle-tail.jpg` 和 `output/comparison/` 成片。上述文件是本机测试证据，交付工作流应使用 ComfyUI 模型列表里的相对文件名。

## 接入方案

1. **增加一个原生长镜头示例工作流和使用入口。** 以现有 T2V 流程的 `Plan (Modern) → Loop Start → Current Shot` 为起点，让 `Current Shot` 定义整条镜头的提示词、种子和帧数。生成覆盖整条镜头的 AV latent，模型经 LoRA 和 `MiniMaxH3SigmaShift` 后接官方 `MiniMaxH3ContextWindows`，输出接 `BasicGuider → SamplerCustomAdvanced`。官方节点负责窗口规划、顺序续写与融合。
2. **继续走 H3 Engine 的镜头交付链路。** 将整条 sampled AV latent 解码，接入 `Segment + Checkpoint → Review Gate → Loop End → Assemble`。首版示例使用独立的 T2V 长镜头和生成音频。关闭镜头间画面与声音续接，`Loop Trim` 的交接裁剪量为 0。窗口重叠由官方采样器合并，最终输出帧数等于 Plan 的有效镜头长度。审核、重跑与检查点以逻辑镜头为单位。后续可以评估窗口采样和跨镜头 Masked AV 的组合。
3. **优先直接接官方节点。** 公共工作流可以直接放置 `MiniMaxH3ContextWindows`。如果版本检测或预设复用需要额外接线，再实现薄适配层，调用官方节点并沿用现有 preflight、注册和指纹机制。`4+2` 属于镜头内采样设置，避免把它混入跨镜头的 `continuation_mode`。
4. **检查实际内核能力。** 已验证官方 PR #17993 的合并提交 `4fecde519897d435ae97b83412f9af67bf811747`。`v0.47.0` 虽有同名节点，节点签名没有 `sequential_steps` 和 `carry_frames`。在 preflight 或进入采样前检查这两个输入，缺失时明确说明需要包含顺序窗口支持的 ComfyUI 内核版本。能力检测仅影响原生长镜头入口。

相关代码和示例见 [节点说明](../NODE_REFERENCE.md#main-loop)、[Plan 格式](../../H3_CHAIN_FORMAT_GUIDE.md)、[现有 T2V 工作流](<../../example_workflows/T2V Normal - MiniMax H3 0.6.json>)。官方实现见 [PR #17993](https://github.com/Comfy-Org/ComfyUI/pull/17993) 和 [已验证节点源码](https://github.com/Comfy-Org/ComfyUI/blob/4fecde519897d435ae97b83412f9af67bf811747/comfy_extras/nodes_context_windows.py#L140-L169)。

## 预设与校验

| 参数 | 首版参考值 |
|---|---|
| 采样器与总步数 | `lcm`，6 步，Pika 手动 sigma `1.0,0.972973,0.923077,0.8,0.571429,0.333333,0.0` |
| 视频和音频 shift | `12 / 3` |
| 窗长 / 重叠 / 画面继承量 | `243 / 22 / 5`，均为实际视频帧 |
| 顺序步数 / 融合方式 | `sequential_steps=4`，剩余 2 步融合，`fuse_method=pyramid` |
| 条件分窗 | `split_conds_to_windows=false`，首版示例整条镜头共用一套提示词 |

沿用 H3 的 `17*n+5` 帧网格。校验窗口和重叠关系，避免上游静默裁短重叠后，界面仍显示原请求值。实际去噪步数以传给采样器的 sigma 序列为准。对选中的 `4+2` 预设校验 6 个去噪区间，短于或等于一窗的镜头显示单窗。说明 `4+2` 里的 4 和 2 都指去噪步数。长镜头解码用现成的时间分块 VAE 路径，记录采样与解码两阶段各自的内存表现。

如果新参数进入 Plan 或作为检查点的生成设置，持久化实际采样方式、窗口参数和步数。加载旧计划时采用原有默认配置。启用新模式或变更窗口设置后，恢复路径应识别不同的生成指纹，按已有方式提示选择、另建运行或重新生成。

## 交付验收

- [ ] **能复现。** 提供可直接加载的 H3 Engine 长镜头示例和简短使用说明。从测试图证明 1127 帧、243 帧窗长、22 帧重叠产生 5 个窗口，实际走了 4 步顺序和 2 步融合。另跑 320×192、124 帧的两窗小样，窗长 73 帧、重叠 22 帧，验证短路径。
- [ ] **交付完整。** 对 1127 帧、24 fps 的样例用 `ffprobe` 核查输出帧数、视频约 46.96 秒和音轨时长。确认整条长镜头只得到一个可审核片段及对应检查点。测试一次同镜头重跑，以及从后续镜头恢复并装配已保存成片。
- [ ] **兼容旧工作流。** 旧版 ComfyUI 运行原 RGB/Latent Guide 流程，选择原生窗口时收到明确的能力提示。新版验证一个短镜头与已有多镜头流程，确认默认图、Plan 和旧检查点可照常使用。
- [ ] **验证收益。** 用用户已有的一条可稳定复现明显劣化的镜头做第二次对照，保持模型、LoRA、提示词、种子、分辨率和总步数一致。记录耗时、整卡峰值、各窗接点，以及人物、色调和纹理的首尾变化。需要宣传 `res_multistep` 可用于长镜头时，补同长度实跑。

本计划的首版范围是官方长镜头采样与 H3 Engine 镜头交付的接入。定期原始参考锚定、窗口级提示词编辑、工作台表单和窗口级断点恢复，依据第二轮实测再决定。
