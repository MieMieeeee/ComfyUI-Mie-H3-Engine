# H3 Engine 调用 Tela 单段采样

H3 Engine 负责逐幕选材、调度、版本存储与组装。Tela 的 `MieTelaSegmentSamplerV1` 每次处理一幕。五幕只需提交一次一采图，确认版本后可在另一次任务提交二采图。整条链路可以在没有 `loop_compat` 的环境中运行。

## 运行方式

使用已有的 [剧本应用 JSON](../webapp/examples/red_bean.application.json) 和实际角色、柜台素材。先查询运行实例的 `GET /object_info/MieTelaSegmentSamplerV1`。H3 的 `validate_for_segments(plan, object_info)` 负责核对端口和计划。旧图仍用 `validate_for_tela`。两条路径分别判断能力。

```powershell
python -m tela_production webapp/examples/red_bean.application.json --seed 192614 --plan red_bean.production.json --backend segment-v1 --object-info ports.json
```

以下是 ComfyUI API 格式。提交时以 `{"prompt": graph}` 包装。样例中的权重、LoRA、VAE、柜台构图路径和角色库需与目标环境匹配。角色库默认使用 H3 的素材目录，也可设置 42 的 `library_dir`。API 模板不携带用户历史、角色文件或模型。

1. [完整一采图](../examples/tela_segment_first.api.json)中，42 输出的计划和素材集合一起交给 50。50 逐幕运行 Ref2VA，53 发布版本。没有视频解码和保存成片节点。
2. 读取 `GET /history/{prompt_id}`。成功时从 `history[prompt_id].outputs["53"].text[0]` 取 64 位版本号。需要看一采时，单独使用 `MieH3DecodeTake` 连接此版本号和视频 VAE，再接 CreateVideo 与 SaveVideo。帧率设为 24。
3. [二采及成片图](../examples/tela_segment_second.api.json)中，50 的 `take_id` 填入上一步选定的版本号。放大器只处理视频，FL2VA 使用联合潜空间和原始 PCM。此图可以在同一输出目录的全新进程运行，无需加载剧本和角色库。53 返回二采版本号，52 读取该版本并组装，90 和 91 只输出一条视频。
4. 只交付已有成片时，删除二采图的 50、53 以及模型节点 120–123，把 52 的 `take_id` 改成已保存的一采或二采版本号。保留 115、52、90、91。

## 返工

默认音色绑定覆盖角色所有发言。局部修正可以向 `bindings` 增加下面这一项，保留原角色绑定。先将自己的参考音频放入 ComfyUI 的 input，使用独立的素材 ID。这里的 `shot_id` 是剧本镜头 ID。合并渲染一幕时，幕内同一角色的声样必须一致。

```json
{
  "slot_id": "voice:scene_05:character_1",
  "kind": "voice",
  "mode": "existing",
  "status": "ready",
  "role_id": "character_1",
  "shot_id": "scene_05",
  "asset_id": "kitten_line",
  "source": {"kind": "input_audio", "ref": "clean-phrase.wav"}
}
```

重新提交整份一采图。保留前四幕，重采第五幕，发布新版本。涉及续接时，缓存依赖沿选定来源传递，可跨过独立插入幕。替换全局声样会影响所有实际使用该声样的幕。参考语音按发言顺序分配，原始 PCM 在二采时逐样本复用，建议在一采阶段听检额外语气声。

## 网页制作和连接方式

在「应用剧本与制作」选择快速预览（Pika 6，960 × 544）或标准成片（Pika 6，TaoMate 3 步二采，1920 × 1088）。标准成片一次提交整图，存好一采再二采，只解码成片。预览成功后可直接复用该任务的一采存档，跳过一采图。只有剧本、方案版本和素材指纹全部一致时才开放这个入口。修改后使用标准成片，按幕匹配剩余缓存。

一采和续接统一使用主模型及 INT8 ConvRot 视频 VAE。H3 调度节点不接独立续接模型。最终解码仍用 FP16 VAE。更新 H3 后请重启 ComfyUI，再使用新连接方式。旧制作任务仍可通过旧版制作页访问。

| 应用方案 transition | 默认重叠 | 一采 | 二采与解码 |
|---|---:|---|---|
| start / hard_cut | 0 | 无历史 | 独立 |
| video_only | 22 | 继承画面 | 接来源幕二采画面 |
| audio_only | 39 | 继承声音 | 不传 previous，独立解码并裁掉引导帧 |
| audio_video | 39 | 继承画面和声音 | 接来源幕二采画面 |

旧方案的 continue_video 仍可读取。Production JSON 的 continuation_mode 对应后三种枚举。context_length 是时间轴裁掉的公共前缀，只扣一次。audio_context_length 是声音历史长度。audio_only 的画面历史为零，其余方式的画面历史等于 context_length。重叠可选 5、22、39 等，按 17 帧增加，最多 243 帧，不超过来源幕实际交付长度。所有二采均复用各自的一采原声。仅音频续接含多个声样时需使用已修复该问题的 Tela 版本。

制作方案 `cuts.act_03` 可写 `{"transition":"video_only","continue_from":"act_01","context_length":22}`。编译后 `continue_from` 指向来源幕的首个镜头 ID。省略时仍接上一幕。仅画面或音画续接允许显式选择更早的幕，禁止向前引用未生成的幕，禁止跨插入幕混帧。来源以实际产物校验，锚点沿来源链追溯。

一采和二采都按指定来源取历史画面。跨幕返回时从带历史前缀的片段独立解码，裁掉引导画面和等长音频，按原时间轴放回。普通相邻画面续接仍连续解码。制作页会检查 ComfyUI 是否已加载支持跨幕续接的节点。

漂移控制默认关闭。anchor 以本组连续画面的首幕为基准，默认强度 0.25。硬切或仅声音续接会重置基准。dynamic 和 dynamic_anchor 仅在相关幕的一采使用 Euler，耗时会增加。重新抽取一幕的种子会让该幕以及直接或间接依赖它的幕失效。按「换种子重做本幕」后需保存或提交才生效。

音画续接（`audio_video`）时，如果本幕实际发言者使用了独立声样，漂移控制只能选关闭（`off`）或首段约束（`anchor`）。预检按本幕最终的 `references.voices` 判断，沉默角色的全局音色绑定不会触发冲突。仅画面续接仍可同时使用动态遮罩和声样。

应用页从剧本各镜的 `connection` 读取建议和理由。只有连接方式进入渲染计划，理由供人审核。详见[分镜连接怎么选](STORYBOARD_PRODUCTION_PLAYBOOK.md#分镜连接怎么选)。重叠帧和色调与纹理校正放在「高级设置」。校正默认关闭，强度默认 0.25，只用于画面和音画续接。校正参考连续画面首幕的亮度和纹理统计量，人物身份仍靠角色参考、提示词和历史画面。实验性遮罩仅在导入或底层接口中支持。

普通画面续接在兼容环境中由 Tela 单次采样。H3 只使用常规的分幕存档和手动采样版本号，不根据插件元数据推断采样版本。

## 存储与恢复

- 音频 latent 的形状为 `[1, 32, 2, T]`。24 fps 视频对应 40 Hz 音频网格，Mie-Tela 0.18.2 起按最近一步取整，旧版向下取整。H3 在写入和恢复时只接受这两种长度。例如 124 帧可对应 206 或 207 步，56 帧只能对应 93 步。恢复旧档不补写 latent，不重编码 PCM。新任务使用兼容旧网格的 Tela 版本进行续接和二采。
- 输出目录为 `ComfyUI/output/mie_h3/segment-v1/`，跟随实例的输出目录配置。备份时保留这一目录的文件关系。
- 每个输入指纹对应一个 safetensors 和一个校验索引。保存未裁切的视频 latent、音频 latent、PCM 及其采样率。只在全部幕完成后发布 `<take_id>.take.json`。中断后用相同参数重提，已完成且校验通过的幕可复用。
- 每个版本记录逐幕提示词、种子、时长、重叠、尺寸、采样参数、实际所用媒体张量指纹、模型位置及文件大小和修改时间。二采还记录来源、原声和放大器权重指纹。模型权重若原位替换且保留大小和时间，或采样实现发生变化，可调整 `revision` 隔离新旧结果。
- 文件缺失、校验不符或输入不匹配时停止。恢复备份可以继续使用原版本。也可改 `revision` 重新生成新版本。旧版本默认保留，尚无自动清理策略。
- 连续镜头按 `5 + 17k` 历史长度去重。仅当使用画面历史时，才允许指定 `video_blend_frames` 做像素混合。PCM 根据累计 24 fps 边界裁切、补齐。
- 网页默认路径使用 Ref2VA 一采和可选的 FL2VA 二采。

## 回归

普通 Python 运行 `tests/_mie_tela_production_unit_test.py` 和 `tests/_mie_tela_plan_unit_test.py`。使用目标 ComfyUI 的 Python 运行下列两组测试。第二组需要本机模型列表、红豆派角色库和 input 中的构图图。运行时使用 CPU 模拟模型计算。

```powershell
python -B tests/_mie_h3_segments_test.py COMFY_ROOT
python -B tests/_mie_h3_segments_v9.py COMFY_ROOT TELA_ROOT ASSET_LIBRARY
```

真实 GPU 联调应分别记录进程 ID、各阶段实际采样日志、文件校验和及音频一致性。不要用缓存返回的 `render_calls` 累加本次调用数。检查五幕硬切共 603 帧，切点 175、265、389、496。恢复后二采新增一采 0 次、二采 5 次，封装前的 PCM 逐样本一致。

### 2026-12-15 音频存档兼容实测

Windows V9、RTX 5080、Mie-Tela 0.19.0、Tela v0.5.20。在独立端口加载本机安装的节点。旧版 73 帧、121 步一采档分别用作独立二采来源和 39 帧音画续接的上一段。二采保留原声，续接输出为 32 kHz 双声道、97,333 个采样点。

| 新一采段 | 帧数 | 继承帧数 | 音频步数 | 原始 PCM 采样点数 |
| --- | ---: | ---: | ---: | ---: |
| 开场 | 73 | 0 | 122 | 97,333 |
| 音画续接 | 124 | 39 | 207 | 165,333 |
| 画面续接 | 73 | 22 | 122 | 97,333 |
| 硬切 | 56 | 0 | 93 | 74,400 |

重启测试实例后只传入上述一采版本号，实际执行 4 次独立二采，新增一采 0 次。两版均交付 265 帧。逐段原始 PCM 哈希一致，两个 MP4 解码后的音轨哈希也一致。另以两幕旁白片测试仅声音续接，260 帧与 294 帧扣去 39 帧重叠后交付 515 帧。该片只做一采，旁白存在错读与额外发声，不能用存档一致性代替内容审核。
