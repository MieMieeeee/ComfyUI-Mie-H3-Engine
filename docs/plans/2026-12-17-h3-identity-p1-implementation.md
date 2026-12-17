# 角色建档与英文外貌复用 · P1

2026-12-17，接续 [P0](2026-12-17-h3-identity-p0-implementation.md)。本轮关注新角色。只读抽查四个常用角色，未批量改写资产库。

## 作者怎样建角色

1. 资产库点「新建」，也可以在剧本素材上点「另存为参考资产」。多人物图先裁出目标，识图与入库使用同一裁图。新建角色需要名字、立绘、描述和音色文字，声音样本可选。应用剧本仍可跳过角色绑定。
2. AI 补全会起草空字段。英文肖像描述由 Craft 本地提取可复用外貌，展示为独立可编辑的 `identity_en`，不增加一次模型请求。已有中文描述时可主动点「从描述生成英文外貌」或手填。只写可见的款式、材质、颜色和位置，单侧按角色自身左右，无法确认时不猜。例子为“小猫自身的左前爪腕部戴一串白色珍珠”。
3. 保存前核对短描述，最多 420 个字符。英文原描述留在 `description`，短描述留空时可从英文原文提取。中文原文保留。无有效短描述时允许仅用肖像。通用提取有可能漏特征，作者可以直接修改短描述。外貌与音色独立。
4. 已保存的短描述优先用于构图、首尾帧和视频。应用页区分「角色库 · 英文短描述」与「角色库 · 从原描述提取」。本方案手填覆盖和仅用图片仍然生效。
5. 重选图片或更改裁区会清理未手改的自动草稿。旧图对应的长描述或短描述随换图保留时，在核对前不参与制作。更改音色不解除待核对状态。编辑长描述时注意核对单独保存的短描述。

## 实现和验收记录

- [Craft 提取与校验](file:///F:/ComfyUI-Mie-Craft/mie_craft/assets/identity.py) 和 [持久化](file:///F:/ComfyUI-Mie-Craft/mie_craft/assets/library.py) 负责可选字段、描述对应图片和内容摘要。两仓需要配套部署。H3 的 [补全](../../webapp/services/autodraft.py)、[资产页](../../webapp/static/js/assets.js)、[裁图建档](../../webapp/static/js/scripts-intake.js) 及 [编译](../../tela_production/reference_prompt.py) 共享该规则。
- [四人抽查](file:///C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/flow-audit/p1/sample.json) 中小猫妹妹、猫爷爷、帽子咩与 P0 五幕首幕的文字逐字匹配。一元兔子在价格符号前保留白色毛毡、绿裙和兜帽。未对其余旧库做通过率推断。
- [V9 临时角色与实际编译内容](file:///C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/flow-audit/p1/v9-created.json) 由 [隔离脚本](file:///C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/flow-audit/p1/../../p1_v9_verify.py) 生成。用本地肖像副本新建 P1_Kitten，使用中文长描述与手填英文短描述，未绑声样。改音色后经应用页接口选角、确认、再读取，构图、首尾帧和五幕提示词都包含同一条左腕白珍珠描述。测试初次使用含空格的名称、缺少音色文字时分别被校验拒绝，改用合法名称和文字后通过。
- [网页离线](file:///C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/flow-audit/p1/webapp.log) 694 通过、11 跳过。补上换图时长描述变化但短描述未变的保护后，[相关回归](file:///C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/flow-audit/p1/target.log) 72 通过。[浏览器](file:///C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/flow-audit/p1/browser.log) 16 通过，[追加浏览器检查](file:///C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/flow-audit/p1/browser-extra.log) 6 通过，两批有重叠。裁图初次测试误按 PNG 解析 JPEG，改为解码后尺寸及 RGB 像素一致性检查。识图、翻译使用模拟响应，未评估实际视觉模型的左右判断。
- [Production](file:///C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/flow-audit/p1/production.log) 24 通过，[V9 分段模拟](file:///C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/flow-audit/p1/segments.log) 14 通过，[Craft](file:///C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/flow-audit/p1/craft.log) 5 通过，[自检](file:///C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/flow-audit/p1/selftest.log) 通过。本轮未提交 GPU 任务。
- V9 的 H3 是仓库目录链接，Craft 新增 identity.py 并更新 library.py，后者已备份。空队列下[重启](file:///C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/flow-audit/p1/launcher-restart.log)遇到旧进程端口释放延迟，确认无监听后由[启动器启动](file:///C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/flow-audit/p1/launcher-start.log)。8188 已就绪，已检查 H3 一采、二采、应用导出、Tela 图像和单段采样节点。未额外启动独立网页服务。
