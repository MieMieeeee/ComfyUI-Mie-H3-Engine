# 角色音色建档与复用验收 · 2026-12-17

## 问题和判断

红豆派第一幕的第二句「给我两个红豆派！」曾听起来像成年男声。此前把原因归在 90 帧内安排三句对白，证据不足。此次保持时长、机位、构图、三人肖像、台词、动作与采样设置不动。结果支持优先核对声样与文字是否一致。三组样本不足以推出所有题材的规律，短句也不适合用作说话人身份鉴定。

[试听对照与实送计划](/C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/voice-check/index.html) · [提取区间与计算脚本](/C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/measure-voice.py) · [逐条声纹与实送参考摘要](/C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/voice-check/measure.json)

## 对照方法

- 本地 V9 8188，第一幕单独一采，960×544，24 fps，90 帧，3.75 秒。每个种子比较 A / B / C。A 组 192614 与之前的存档 PCM 一致，可复用，九个结果不等同于九次全新推理。
- A 组用帽子咩原声样，配 young female、soft and lightly sweet timbre、mid-high register、gentle unhurried pace。B 组仍用原声样，去掉具体音色描述，保留通用音色保持指令。C 组沿用 B 组的逐字提示词，只换成「带珍珠耳环的咩」的声样。小羊形象不换。
- 逐条从 V9 take 清单复核实送计划、声样波形和图片摘要。四张图及第 1、3 个声样全部相同。A、B 的第二声样相同，C 的第二声样不同。未改正式资产库。
- 用 ffmpeg 静音检测确认第二句两侧间隔，统一截取 1.55 至 2.95 秒，单声道 16 kHz，CAMPPlus 计算余弦相似度。下表每格依次为对原声样和备选声样的相似度。没有设置通过阈值。

| 种子 | A 原声样加描述 | B 原声样 | C 备选声样 | A 与 B 生成句互比 |
|---|---|---|---|---|
| 192614 | 0.585 / 0.296 | 0.659 / 0.308 | 0.157 / 0.719 | 0.912 |
| 192615 | 0.571 / 0.245 | 0.632 / 0.290 | 0.175 / 0.698 | 0.900 |
| 192616 | 0.266 / 0.420 | 0.596 / 0.263 | 0.189 / 0.683 | 0.488 |

三条 C 都能听出更明显的童声。前两组 A 和 B 很接近，第三组有差别。原声样配文字无法保证得到预期声线。该试验没改变时长，无法衡量时长的独立影响，也没有评定全片口型或尾音。现阶段保留既有时长策略，先试听，必要时只换声样。

## 流程修正

1. AI 从形象建议的声音明确标出来源。选了声样且沿用 AI 初稿时，作者可试听并确认，也能跳过确认直接保存。未确认时只取声音，不附加推测的声线。新建时作者手填或主动改写的描述视为自己的选择。
2. Craft 0.2.5 记录当前音色文字对应的首段音频内容摘要 described_audio。换音、清单首项变化、直接替换文件且旧文字不变时，已追踪的描述进入待核对状态。保留原文字，改肖像不顺带确认声音。旧库没有摘要的记录保持兼容，不能追溯旧图旧音是否匹配。通过保存接口换音时会先检查原声样。
3. 试听、应用摘要及渲染统一按媒体清单顺序读取。多声样角色默认取第一段。兼容目录扫描与旧单文件，统一 Windows 短路径和完整路径。
4. 应用缓存按素材种类区分。同一角色的肖像和声音曾共用缓存项，导致单换声样后仍认可旧的方案文字。回归测试先复现同摘要，再验证换声只改变声音摘要，停用旧覆盖，拦截过期确认。已有方案如使用同一角色的图和声音，升级后可能需要重新确认。旧成片和存档保留。
5. 维持用户自由选角、纯文字、仅声样与本次方案单独覆盖。未增加识音服务，未自动改写任何旧角色。H3 Engine 依赖和本地 V9 同步到 Craft 0.2.5，其他环境需配套更新。

## 验收

- [隔离环境五幕验证](/C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/accept-voice.py) 使用 V9 内置 Python 及真实素材重建五幕，逐字段与旧计划相等。换小羊声样后旧确认返回 409，未核对时首幕提示词与 B 相同，确认后文字恢复。后两步仅核验编译，未重复渲染。
- [V9 实际声样与试听页验证](/C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/verify-voice.py) 确认两个真实样本落盘、换序、核对、Windows 路径。试听页 11 个音频可加载，19 个链接有效，390 和 1280 宽度检查通过。
- Craft 自测和 5 项测试通过。V9 启动器重新启动 8188 后核验一采、二采、剧本应用和 Tela 图像、单段采样节点。
- H3 Engine [离线回归](/C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/voice-check/webapp.log) 700 项通过，11 项跳过。[浏览器回归](/C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/voice-check/browser.log) 筛选角色、应用、声音等相关用例，20 项通过，80 项未选。两仓 git diff --check 通过。
