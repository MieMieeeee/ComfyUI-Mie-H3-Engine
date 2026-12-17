# 可选素材、构图人物与剧本默认描述的联调记录

2026-12-16　H3 Engine 开发工作区。先改应用与编译，随后用 V9 真实推理三个旧稿，最后接入新稿规则。未改 Craft、Tela、V9 安装文件或资产库剧本。

[三案逐句回放](file:///C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/profiles-gpu.html) ｜ [输入及帧数核对](file:///C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/profiles_pair.json) ｜ [上次对照](2026-12-16-h3-three-film-review.md)

## 1　应用层和编译器

- 无绑定仍可直接确认。角色外貌、音色、环境可独立使用文字、媒体或两者。有效应用描述优先，纯媒体压住剧本的同类默认值。按幕计算实际缺口，应用页增加可选快速补填。跨幕发言缺少固定声样时提醒音色风险。
- 生成要求用于设计。新媒体返回后，旧描述不直接参与视频编译。需核对此次媒体再启用。构图更换也要重新核对位置和外貌。回归覆盖自动生成、替换、确认及网页补填。
- 用户确认构图中的位置后，可以再用英文短语定义该人的外貌。个人肖像优先于构图身份。没有个人图的角色可由已确认构图提供临时身份，标记 partially_preserved。保留混合人类与动物的能力。修复较长角色卡被整条丢弃的情况。
- 同拍画外发言和无声动作优先写画面，再写画外声。保持拍后停顿，不跨切点、出入场或其他发声。仅调整编译顺序。无参考段落恢复空行。
- 主要文件为 webapp/services/{script_application,application_media,production_review}.py、webapp/templates/apply.html、webapp/static/js/script-application.js 和 tela_production/{application,prompts,reference_prompt}.py。

## 2　GPU 复核

本地 ComfyUI 8188。Pika 6 一采，960 × 544，24 fps。此前完整通过的 rabbit2、pie、breakfast2 分别保留原剧本、逐段种子、帧数及历史帧。素材与提示词均有变化，不作为单变量归因。每片一份 Production JSON，一次整片提交。未做二采和多种子稳定性实验。

本次通过开发版直接编译计划传给节点 50。V9 既有节点 42 仅装载实际媒体，过滤仅文字条目，核对素材集合相同。纯文字片不接 42。这验证了当前编译器与实际渲染，未覆盖安装包升级或启动器全链路。

| 实验 | 任务 ID | 帧数 | 观察结果 |
|---|---|---:|---|
| 小兔子 voicesV1 | cc4d283e-99d6-445e-94a3-64bdb905415b | 615 | 仅绑定小兔子肖像与小猫妹妹声样。其余四角使用剧本外貌和本次文字声线。主角童声与四次回答可辨，狮子和灰狼较相似。猎豹段小兔子背对镜头，口型无法完整判定。母女蓝衣红围巾太接近。 |
| 红豆派 counterV1 | 2cafd04c-bf6f-4963-80f2-7792bfb2a9b8 | 535 | 现实三幕保持小羊左、小猫中、猫爷爷在右侧柜后，抽帧未见多余人物。幻想白底，第一段开头短暂黑点。第二段转折有睁眼，语气变化更明显。首句有儿化。 |
| 早餐摊 narratorV1 | e60299da-d5cf-4235-9619-63bcf402f91e | 401 | 无媒体。第一幕吃喝，第二幕高机位掌勺、打包，未见明显跟旁白说话。第二幕旁白听感更低沉，末字收尾紧，监控角标时间错误。需要精确时间可后期叠加，跨幕旁白推荐共用声样。 |

[三人构图](file:///C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/layoutV1/counter.png) 由 H3 Image 结合三张角色图生成，人工核对后给第 1、3、5 幕复用。视频只给小羊、小猫个人图。猫爷爷取 Picture 3 柜台后的位置和老年橘色长毛猫外貌，保留原三份声样。一次成功不能证明任何构图都能稳定定位。

人工试听、抽帧与 CAMPPlus 比对分开记录。主角四问与主角声样余弦相似度 0.732–0.788，配角 0.215–0.299。红豆派 8 句目标声样在三份候选里均排第一。声样分数不能判断开口人。早餐摊没有声样，不做排名。

## 3　生成、回退和审核

- 新建概念或确认事件后起草分镜时，Agent 一并返回按角色 ID 的 casting_defaults。H3 在 Craft 校验锁定的角色、事件后再合入中英文对，并重新校验 V2。临时字段不写入剧本。出镜角色才给外貌，发言者才补声线。生成和刷新英文镜像均要求动作引用 Character N，避免物种或衣着限定。默认描述留在角色字段，允许换角。
- 实际 MiniMax-M3.1-Flash-Preview 首次从店员与旁白短稿生成时只给了外貌，遗漏两条声线。增加一次只请求缺失字段的补填。重跑新稿通过，再用首次缺项稿验证补填通过。原事件及分镜保持一致。若仍缺失，保留草稿并提示可选补填。该短稿只验证到零媒体计划，不另渲染。修复仅填写 scene 时单场景英文地点丢失。
- 导演核对对幻想结束时已经释然、切回却重新显得为难的相邻同角色事件给出提示。实际命中红豆派第 4、5 幕 event_012 与 event_013。首版用明确语言线索识别，不能覆盖所有情绪变化。不会自动重写。相关代码在 webapp/services/autodraft.py 和 script_delivery.py。
- [首次缺项稿](file:///C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/profiles_story_first.json) ｜ [补填结果](file:///C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/profiles_recovered.json) ｜ [新稿计划](file:///C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/profiles_story.plan.json) ｜ [红豆派审核](file:///C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/profiles_delivery.json)

## 4　复查

审核目录内 layout_test.py、profile_setup.py、profile_run.py 记录素材和工作流准备。profiles_pair.py 对照 21 句、原剧本、计划、提交历史和 MP4 帧数。checkprofiles.py 按 grade.json 时间窗评分。profiles_review.py 生成回放页，profiles_browser.py 用 Edge 检查全部链接、21 个回放点和三片末句跳转。profiles_live.py 与 profiles_retry.py 验证新稿及缺项稿，最终开发版重编三片提示词与实送计划相同。

网页离线回归 662 项、应用和交付相关浏览器用例 6 项、Tela 编译及协议单测 46 项，共 714 项通过。JS 语法与已跟踪改动空白检查通过。未运行整个浏览器套件、完整端到端和批量在线大模型测试。真实小样及三片单独记录。
