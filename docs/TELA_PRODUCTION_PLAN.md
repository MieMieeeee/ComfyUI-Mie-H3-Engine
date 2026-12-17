# H3 Engine 导出 Tela Production Plan

H3 Engine 读取已确认的剧本和资产选择，编成一份按时间排列的 Production Plan。新工作流由 [H3 调度器](TELA_SEGMENT_V1.md) 按 `shots[]` 顺序调用 Tela 单段采样，保存每幕一采并组装成片。旧工作流继续使用 Tela Loop。两条路径共用同一份计划。

## 从应用剧本直接生成计划

输入为 [script-application.v1 说明](../webapp/examples/script-application.md) 和 [红豆派五幕样例](../webapp/examples/red_bean.application.json)。编译器直接读取事件、演员、站位以及已确认的资产选择。每次访问同一个地点都有独立的幕 ID。每幕生成一条渲染记录，沿用该幕第一个镜头 ID。幕内的多个镜头变成 `[Shot n]`，共用素材清单。镜头之间需要换素材时请在剧本中分幕。

离线生成 [红豆派 Production JSON](../examples/red_bean_compiled.production.json) 及逐句核对表，可在项目根目录执行

```powershell
python -m tela_production webapp/examples/red_bean.application.json --seed 192614 --plan red_bean.production.json --audit red_bean.audit.json
```

旧工作流在提交前读取目标 ComfyUI 的 `GET /object_info/MieTelaLoopFirstPass`，将响应交给下方函数。CLI 也支持 `--object-info 文件名` 检查保存的响应。单段路径改用 `--backend segment-v1` 和 `GET /object_info/MieTelaSegmentSamplerV1`。编译过程不访问素材文件。核对表保留幕 ID、角色 ID、事件 ID、对白原文、画外标记、素材编号和交付帧数。

```python
from tela_production import compile_application, validate_for_tela

result = compile_application(application, base_seed=192614)
validate_for_tela(result.plan, object_info)
# result.audit 给网页审核，result.assets 仅供加载器定位媒体。
```

## V1 工作流接线

使用 **Mie H3 Script Application to Tela**（`MieH3TelaScriptApplication`）。输入 `application_json` 是整份制作方案的 JSON 字符串，`base_seed` 为首幕种子，此后逐幕加一。可选的 `library_dir` 留空使用当前 H3 资产库。节点负责解析素材，按索引取文件、裁切一次、解码声样，并按内容更新缓存。

| H3 输出 | 类型 | Tela Loop First Pass 输入 |
| --- | --- | --- |
| 0 · plan_json | STRING | plan_json_input |
| 1 · asset_collection | MIE_TELA_ASSET_COLLECTION_V1 | asset_collection |

两根线接同一个一采节点，带素材选择 Ref2VA。图片、音频和视频张量放在集合里。制作方案、逻辑清单与实际张量分别使用不同的数据结构。仅粘贴 Production JSON 时，需另接与之匹配的 V1 集合。若实例未加载两个端口，请更新对应插件并重启该实例，保留原清单。显式清单不能同时使用同幕一采手动组。二采参数和条件保持独立。

- 图片按本幕 `present` 排列已选角色图，再加场景与构图。人物编号与图片编号独立。首尾帧属于额外的帧条件，当前 V1 清单不能表达，已选择时会明确报错。
- 音色只给实际发言者，按首次发言顺序排。画外旁白可有音色且不占图片。没选声样的发言保留原文，不生成虚构的 Audio 或 S 编号。无对白明确禁止说话与旁白，允许环境声和动作音。
- 未声明或主动交给 H3 的素材不占槽。自动生成中、待选择、生成失败和已失效的素材都会阻止提交。单镜显式跳过不会回填同一场景的默认图。每幕最多 9 图、3 声样、1 视觉视频。声样需搭配图片或视觉视频。
- 清单按类型与逻辑 ID 查询。三数组显式为空会清空默认参考。节点接受角色库、场景库和 ComfyUI input 下的文件。V1 支持像素裁切和已预处理好的声样，视频扩展仅接受 24 fps、至少 5 帧且不含音轨的视觉视频。无法处理的预处理选项会被拒绝。

| 红豆派 | 图片 | 音色 | 交付帧 |
| --- | --- | --- | ---: |
| 1 | 小猫、小羊、爷爷、柜台 B | 小羊、爷爷 | 175 |
| 2 | 小猫 | 小猫 | 90 |
| 3 | 小猫、小羊、爷爷、柜台 B | 小猫、爷爷 | 124 |
| 4 | 小猫 | 小猫，两句复用 S1 | 107 |
| 5 | 小猫、小羊、爷爷、柜台 B | 小猫 | 107 |

## 已有 Chain Plan 和手动组接线

1. 将 `Mie H3 Script to Plan` 的 `plan_json` 接到 `MiniMaxH3ChainPlanModern|MieH3` 的 `plan_json_input`，也可以在 Plan 节点直接填写 Production JSON。接入非空字符串时，连线内容优先。
2. 将 Generation Profile 接到 Plan 的 `chain_policy`。全片硬切选 `Independent scenes`，需要画面连续而声音独立时选 `Visual continuity` 和 `Generate fresh audio per scene`。混合剪点在接入幕逐条指定。只有画面历史设为 0 时，音频仍可能继承全局值。
3. 将 Plan 的 `plan` 接到 **Mie H3 Tela Production Plan**（`MieH3TelaProductionPlan`）。此节点输出一个 `STRING` 类型的 `plan_json`，可直接检查或交给支持该接口的 Tela Loop。已经填全字段的示例可直接作为 Tela 输入。
4. 仅在缺省 `references` 时按每幕 `id` 在工作流绑定手动参考组。已有清单会透传，另接集合。此旧入口只导出已解析的提示词和清单。需要从创作数据重新分配角色与音色时使用上面的双输出节点。

## 旁白与口型

沿用《Claude的千层套路001》的逐句写法。画外角色只绑定声音。每句画外音开始时，按该事件发生时的在场名单逐人写明闭口，再由画外声音说出唯一一份原文。紧接着重复这一句期间的闭口状态。角色尚未入场或已离场时，不给这个角色写画面动作。

例如画面里只有一人，画外声先说话，随后出镜角色回答。两人都有声样时，第一张图片对应第二个声样。

```text
<Subject 1> remains on-screen with lips completely closed while off-screen voice 1 using <Audio 1> as (S1) says in voiceover: <d>[Chinese] 真的吗？</d>
While this line is spoken, <Subject 1>'s lips remain completely closed.
<Subject 1> speaks aloud using <Audio 2> as (S2): <d>[Chinese] 真的。</d> <Subject 1>'s lips move naturally with this line.
```

在梗概阶段先区分发声者、画内表演者、听者。同一条事件有多人反应时，分别写清谁做什么。仅在作者要求无声口型时，为指定人物写出触发时机、可见的嘴部动作和收口时机。保持明确指定的词句、次数和同步关系。避免一整幕持续做说话动作。

新建、修订及重新生成英文动作时，保持一条多人动作对应一个事件，各人的不同反应用各自主语写成短句。旁白引语保留在旁白原文里。不要在动作中复制对白、追加发言人或写入系统规则。编译器按事件和在场名单绑定角色，不按英文措辞猜测或重写已确认的动作。旧稿仍保留原有英文动作，修改规则后需要重新生成并审核相应动作。

需要指定停顿位置时，创作阶段把旁白拆为前后两条事件，中间放动作。编译器保留台词顺序和原文，不从引号自动推断新的发言人。仅靠一整段旁白和一个动作，不能保证口型准确落在某几个字上。

验收时分别听声音、看嘴型。仅有一条旁白声轨也可能发生角色跟读。检查开口和闭口的时间、是否跟随整段旁白，以及下一句真实对白能否正常张口。

## 导出规则

| 项目 | 执行约定 |
| --- | --- |
| 提示词 | 导出已解析动态选项的 `scene_prompt` 作为 `shots[].prompt`，全片 `prompt_prefix` 单独保留。Tela 将行数组用换行连接，前缀和本幕正文之间空一行，只合并一次。保留对白和参考槽位。 |
| 种子 | 使用 H3 解析的每幕 `seed`。直接传递 JSON 字符串，避免前端用浮点数改写 64 位整数。 |
| 长度 | `length` 是 24 fps 下的原始采样帧数，满足 `17 × k + 5`，范围为 5 到 3592。续接时已包含历史。切勿把旧 Tela 的 `new_frames` 当作原始长度。 |
| 剪点 | 首幕三个值均为 0。每个接入幕明确写入 `context_length`、`audio_context_length`、`video_blend_frames`，含继承值和音频策略。硬切三项全为 0。 |
| 续接 | 只用紧邻前一幕、对应采样阶段的尾部。交付帧数为 `length - context_length`。画面混合为 0 时仍可使用画面历史。角色音色可复用，音频历史为 0 时独立生成声音。正数音频历史和跨幕连续对白需另行实测。 |
| 范围 | 首版仅导出线性 `head` 计划。跨幕跳取历史、多来源、偏移窗口、固定历史版本及 `before` 会报告场次和字段。导出不会修改原生计划或自动分拆长镜。 |

## 离线回归和待联测项

运行 `python tests/_mie_tela_plan_unit_test.py` 和 `python tests/_mie_tela_production_unit_test.py`。测试覆盖 V2 剧本、创作侧 v1、素材与事件顺序、改稿、旁白、无对白、时长、预检、缓存和旧版往返。

V9 原生执行器的离线检查可用 `python_embeded/python.exe -B tests/_mie_tela_v9_offline.py COMFY TELA ADAPTER`。三个参数依次为 ComfyUI 目录、Tela 插件目录、含 contract 和 auto-red 的 production-adapter 目录。可追加本地直连版 API 图文件，验证实际交付接线。

2026-12-12 离线记录：七份协议样例经 Chain Plan 再导出保持一致。双输出节点读取 V9 实际图片及声音，一采、开启二采分别核过五幕参考和单次组装，均为 603 帧、24 fps、32 kHz 下 804000 个音频采样。测试替代了模型推理、VAE、放大和保存。自动编译后的提示词与此前实测的手写稿不同，实际画质、声音和口型仍待 GPU 联调。AV 两种模式仅保留导出差异，运行预检拒绝正数音频历史。

旧格式的回归基线如下。

- [红豆派五幕](../examples/red_bean.production.json) 按柜台、幻想、柜台、幻想、柜台顺序硬切。第 1、3、5 幕的图片槽 1–4 依次为绿裙小猫咪、帽子咩、小眼镜猫爷爷、柜台 B 图，音色槽 1–3 对应前三位角色。第 2、4 幕只绑定小猫图和音色。期望一条 603 帧、25.125 秒的有声视频。核对四个硬切、八句对白归属和尾幕爷爷留在柜后。
- [混合剪点三幕](../examples/tela_mixed.production.json) 第一幕到第二幕硬切，第三幕只继承第二幕 22 帧画面，音频独立。期望交付 124 + 124 + 102 = 350 帧。二采使用同阶段的上一幕尾部，音轨沿用一采。每幕在每个已启用阶段只交付一份结果，日志按实际底层调用次数记录。
