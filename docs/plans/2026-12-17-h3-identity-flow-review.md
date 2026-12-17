# 从小猫手链复核 H3 角色一致性流程

2026-12-17 · 代码及离线接口审查 · 关联 [上次五幕实机记录](2026-12-17-h3-portrait-accessories-p0.md)

## 结论与范围

用户已认可手链效果。此轮不改模型、采样器、正式资产、用户方案和历史视频。上轮实机对照沿用旧构图、其他演员的旧描述，仅重取小猫的完整造型。它验证了整行造型更新的效果，无法隔离“左侧”一词、衣裙或材料各自的贡献。

本轮复制 V9 三个正式角色、原测试剧本和柜台参考到临时目录。用 Flask 测试客户端从空方案选角、保存、确认、重新读取并编译，另对图像工作流检查提交前的实际提示词。没有调用大模型或重新生成媒体。此前二采结果仍是唯一一组这次改动的实机证据。

## 已验证的主路径

- 极简方案不用资产也能编译五幕。显式只用媒体时，手链文字出现在 0 幕。手填替代外貌时，替代文字出现在 5 幕。
- 正式选角后，小猫、帽子咩、猫爷爷的有效英文外貌分别为 417、384、414 字符。三人构图请求及全部五幕身份卡都含小猫自身左前爪腕部的白色珍珠描述。
- 对照验收版，第 2、4 幕完整提示词相同。第 1、3、5 幕仅小羊、猫爷爷的身份行更新。五幕角色图片和音色引用、对白、种子、连接和帧长相同。时长合计 518 帧。这不能保证刷新所有角色后成片逐帧相同。
- 二采读取一采存档中的已编译提示词、音轨和联合潜空间。素材或描述已变时，网页的独立二采校验会拒绝旧预览。新外貌需要让受影响的一采重新生成，旧片仍可保留。参见 [提交校验](../../webapp/services/application_render.py#L73) 和 [二采恢复](../../tela_production/segments.py#L287)。

## 优先处理的两个问题

### 1. 用户核对的内容与最终确认可能不同

在隔离库中更改同一角色的手链文字，重新读取时输入摘要变化、确认失效，方案版本号却没变。模拟停留在原页面，使用旧版本号直接提交确认，请求成功，五幕都采用了新文字。当前 [开始制作](../../webapp/static/js/script-application.js#L510) 会先确认，再使用刷新后的摘要发起渲染。[确认接口](../../webapp/services/script_application.py#L596) 只验证剧本与方案版本。后续渲染校验有效，但无法判断用户是否见过新文字。复现止于确认，未提交 GPU。

建议让检查、确认和开始制作针对同一份有效输入。当用户主动编辑选择时，先解析新的输入，不可直接用旧摘要拒绝正常编辑。检测到库中已选内容在审阅后变动时，标出受影响角色和幕次，允许重新核对。无需为普通极简流程增加额外页面。

### 2. 换图后文字可能失效，或误用旧文字

- 在隔离库将小猫的肖像改为小羊，保留原描述。旧构图被正确标过期，但角色本身仍为 ready，仍带小猫的手链文字，没有待核对提示。[资产编辑](../../webapp/static/js/assets.js#L180) 保留旧输入，自动起草只填空字段。[角色保存](../../webapp/services/library.py#L254) 也允许沿用原文字。
- 应用页从已手填描述的角色换成另一库内角色，旧文字被正确停用，但新角色自己的有效外貌也未加载，结果只有图。[改选逻辑](../../webapp/services/script_application.py#L493) 把旧描述继续保留在选择中，优先级高于新库描述。
- 建议把“保留用户输入的草稿”和“实际送给模型的描述”分开。换库内角色后优先加载新资产自己的已确认描述。库内换图时给作者选沿用、重新识图或仅用图片。只用媒体始终可选。

## 其他已复现的缺口

### 构图、首尾帧和视频取用外貌的规则不同

[图像工作流](../../webapp/services/application_media.py#L78) 只读取直接依赖。未绑定角色时，视频会采用三人的剧本默认外貌，构图只拿到角色名和站位。已选角色、未选构图的首帧能收到手链文字，选了构图后首帧只收到构图图和剧情描述。尾帧走相同分支，且[依赖清单](../../webapp/services/script_application.py#L208)从开场阵容建立，存在中途入场者的参考遗漏风险。尾帧为代码审查结论，未经该案例实测。

建议由应用层按实际出镜角色解析有效外貌。图像和视频共用解析结果，首尾帧分别看开场和结束阵容。选了构图仍传已确认的角色文字，按需补图。仅媒体不混回剧本默认造型。构图中临时指定的演员也应遵守相同规则。

### 旧库文字自动提取仍会漏细节

只读扫描 V9 的 59 份角色元数据，58 份有描述，45 份能得到非空英文身份卡。其余 13 份有描述的记录中，3 份含中文或为画外角色，10 份英文描述提取为空。非空也可能遗漏特征。这里统计的是提取结果，不能据此推断成片失败率。

[提取器](../../tela_production/reference_prompt.py#L87) 遇到首句带特殊符号可能放弃整张卡，例如绿裙小猫咪的引号和冒号、一元兔子的价格符号。后句把配饰和灯光混写，或改写为一串白珠而不用固定配饰名，也可能只剩物种。这些都在英文原文有信息的情况下发生。

建议建档时让作者确认一份可复用的简短外貌，明确款式、颜色、材质和佩戴位置，只写存在且已确认的事实。保持原文可追溯，旧资产按需补齐，不批量重写。遗漏、截断或不确定时在实际外貌预览中提示，保留现有标签、对白和指令过滤。

## 复核材料

71 项既有离线回归通过。上述新增复现来自单独探针，未计入 71 项。建议修复时转成自动回归。

- [隔离接口探针](file:///C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/flow-audit/../flow_audit.py) · [运行输出](file:///C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/flow-audit/results.log) · [重新编译的五幕](file:///C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/flow-audit/real-page.json)
- [构图和首帧的实际输入](file:///C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/flow-audit/image-prompts.json) · [无选角构图](file:///C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/flow-audit/simple.json)
- [本地库统计](file:///C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/flow-audit/library-scan.json) · [提取边界样例](file:///C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/flow-audit/extraction.json) · [已有测试结果](file:///C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/flow-audit/regression.log)
