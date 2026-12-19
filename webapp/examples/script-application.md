# 剧本生成 → Production JSON 的创作侧交接

首份输入见 [red_bean.application.json](red_bean.application.json)。这是 2026-12-12 三方联调使用的五幕版本，时长 25.125 秒。与旧的 28.67 秒历史成片分开。素材清单引用本机资产，不包含二进制文件、绝对路径或工作流节点。

## 读取顺序

1. 确认 `schema` 为 `mie.h3.script-application.v1`。`script` 单独取出就是现有 Craft V2 剧本，可用同级 Craft 当前源码的 `validate_v2` 校验。它保留旧的英文执行描述，编译方可直接从结构化字段取材。
2. `script.roles[].id` 是角色身份。逐镜读取 `script.shots[].events[]` 的类型、原文、语言和人物 ID。`character` 是单人执行者或唯一发言人。多人动作的全部参与者见 `script.action_participants[event.id]`。不能把同一动作拆成多人先后执行。仅 dialogue 是台词，保留重复发言和标点。旁白由 off_screen 角色的 dialogue 表达。
3. `scenes[]` 按逻辑场景声明一次，含稳定 ID、名称、类型、说明和按角色 ID 索引的站位。V2 的 `event_locations` 仍用人物名作键，kind 省略表示现实，fantasy 保留现实人物的位置。原有 `thought_staging` 中的 fantasy 在展示和交接时仍是幻想里的正常对白，voiceover 则为画外心声。
4. `acts[]` 按时间排列。id 标识本次访问，scene_id 可以重复。shot_ids 对应旧版镜头 ID（即使叫 scene_01 也不是地点 ID）。event_ids 是该幕有序事件引用。present 为在镜头里出现的人，blocking 为站位，silent 为该幕没有发言的出镜人物，offscreen_speakers 为画外发言者。幕内按事件确定实际发言顺序。transition 描述进入本幕的意图，start 开场，hard_cut 硬切。duration_seconds 为作者确认的秒数。
5. `bindings[]` 是创作侧的选择集合，数组顺序没有素材编号含义。slot_id 标识需求，kind 区分 portrait、voice、scene、composition、first_frame、last_frame，按 role_id、scene_id 或 shot_id 关联。素材主键使用媒体类型和 asset_id 的组合，图片与声音可以使用相同的逻辑 ID。source.kind 为 character 或 scene 时按资产库名称 name 和从零开始的 index 取文件，input_image 的 ref 相对于 ComfyUI input。preprocess.crop 是原图像素坐标 x、y、width、height，读取时只裁一次，空对象表示无需额外预处理。
6. mode 为 existing（选择已有）、interactive（现在生成）、auto（自动生成）、h3（交给 H3）。只有 ready 项携带已确认的素材，skipped 表示主动不使用，不能回填。pending、generating、review、failed、stale 都不能作为已确认结果提交。未声明的可选插槽无需补占位。asset_id 不代表素材文件在目标机器上已存在，提交前仍须检查实际文件。

示例将“绿裙小猫咪”“帽子咩”“小眼镜猫爷爷”分别绑定至三个角色。第 1、3、5 幕复用 bakery 场景的一张柜台 B 站位图。第 2、4 幕仅有点餐顾客。第一幕点餐顾客沉默，第四幕同一人先后两句。第二、四幕不继承柜台三人图。每幕取材、编号、帧数和渲染参数由 Production JSON 负责人处理。

## 应用剧本时生成构图

在「场景与构图」选择「现在生成」或「自动准备」时，默认 Tela H3 Image 按同一套顺序生成提示词。构图仍为可选项。开场阵容、站位和机位相同的幕可以复用一张图。

1. 先交代布景、景别和空间关系。场景图已能交代环境时，可选「仅用素材」。有意保留的场景英文描述仍会参与构图。整体生成要求写需要保留的物件和人物分组，例如「保留玻璃展柜和红豆派。柜台外两位顾客，柜台内一位店员。」
2. 每个开场角色用剧本里的角色名。系统将实际传入的肖像图逐张对应到角色，紧跟站位、朝向和相对大小。作者在「开场站位与大小」按观众方向补充位置，例如「画面左侧，站在顾客甲身后，面向店员」。用角色名指代同伴，避免自己写图片序号。
3. 有肖像时省去自动外貌描述，用户明确填写的补充要求仍原样使用。没有肖像的角色可以使用文字造型。旁白和中途入场者不占开场肖像编号。单人、多人和空景分别约束画面人数。
4. 用旧构图局部修改时，原图占第一张，后续图片顺延，修改指令放最后。逐幕确认时核对角色数量、道具归属、柜台内外和左右位置、服装配饰。人物出错时先查对应图片和角色名。

此规则只用于默认构图生图与构图编辑。首尾帧、视频仍沿用各自的外貌与素材规则。自定义工作流继续使用自己的提示词前缀。

## 网页与接口

打开已保存的 V2 剧本后点击「应用剧本」，也可直接访问 `/apply?script=剧本名`。每套方案独立保存于当前工作台设置目录，按剧本内容版本和方案名区分。更换剧本版本需要重新确认。页面上传和生成的文件按内容存入 ComfyUI 的 input/mie_shot_visuals，不加入公共角色库。网页使用按来源和裁切参数计算的逻辑 ID，示例为了便于对照使用可读的 ID。请按绑定查找素材。

| 操作 | 接口 |
|---|---|
| 读取草稿、插槽建议、依赖、角色和场景选项 | GET `/api/script-applications/<name>?title=方案名` |
| 保存、处理素材、确认 | POST 同一地址，带回 board_hash 与 revision，以及 changes、times 和 action。旧版本冲突返回 409 |
| 获取已确认的剧本与绑定 | GET 同一地址追加 `&confirmed=1`，尚未确认或素材失效时返回 409 |
| 调用编译接口核对每幕 | GET 同一地址追加 `&confirmed=1&preview=1`，只取编译模块的 audit，不提交渲染 |

changes 以 slot_id 为键，每个值包含 mode，已有资产另填 name，上传的文件填 ref。应用角色时使用整图。旧方案的 region 不再参与裁切，恢复整图后需重新核对。上传音频产生 input_audio 来源。交互生成可填写 prompt。action 支持 save、generate、poll、approve、confirm。generate 不带 slot_id 时只提交依赖就绪的自动项，带 slot_id 时生成指定项。approve 用于确认指定候选。旧镜头横跨多个场景时，仅在方案副本中按幕拆开，必须通过 times 按幕 ID 补齐秒数。旧工作流仍从原制作页进入。

## 生成预设的接入条件

当前网页只读取本机管理员放在工作台 settings.json 同级 `asset_presets/` 下的预设。文件名为插槽 kind 加 .json。未配置时保留待准备状态并提示，不能当作已生成。此目录不随剧本交接。

每个预设包含 graph（本机已验证的 ComfyUI API 图）、prompt（文本输入位置）、可选的 seed（随机种子位置）、images（参考图输入位置数组）与 output（保存节点 ID）。每个输入位置用两元素数组表示节点 ID 和输入字段名。只在本机预设中指定节点。已选的依赖图按 depends_on 顺序传入，必须与预设的图片输入数一致，避免继承模板残留图片。输出应为本机 output 中的 images 或 audio。预设尚未选定时，可先选择已有、上传文件或交给 H3。实际首尾帧支持情况以编译接口返回为准。

## 全片画风和尺寸

创作剧情和查看分镜时都可以选全片画风。保存剧本会同时写入 look 和 execution.look。故事现场与主观幻想属于叙事层次，两者都遵循全片画风。应用阶段可对单个制作方案覆盖画风，不改动剧本库里的原件。

应用 API 可随 save、inspect、confirm 等请求传入 visual_style 和 video_size。省略时沿用本方案。visual_style 为空表示沿用剧本，其他值取自 webapp/services/visual_options.py。video_size 选择一采尺寸，例如 576x1024 对应竖屏 9∶16，标准成片为 1152 × 2048。旧方案默认 960 × 544，一采和二采宽高均为 32 的倍数。修改尺寸后应重新制作，不能直接用旧尺寸的一采单独放大。

画风进入逐幕视频提示词和新生成的视觉素材。内置场景、构图、首尾帧预置随非默认尺寸调整宽高。角色定妆图、已有参考图和自定义图像工作流的宽高保持原设置。若画风或构图与已有参考图冲突，请检查参考图并按需重画。
