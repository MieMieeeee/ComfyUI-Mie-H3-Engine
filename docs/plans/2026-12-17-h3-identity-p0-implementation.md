# 角色外貌 P0 实施与验收

2026-12-17 · H3 Engine 与 Mie-Craft · [原问题及修复前复现](2026-12-17-h3-identity-flow-review.md)

## 已实现

| 问题 | 行为 | 自动回归 |
|---|---|---|
| 各阶段对实际外貌取值不同 | effective_identity 统一读取本方案、已核对资产、构图定位和剧本默认值。仅使用图片或已绑图缺字时，不回退到默认人物。 | test_default_identity_text_figure_and_media_suppression |
| 换角与原图换新 | 换库角色时释放旧方案覆盖。Craft 以首张肖像的内容标识记录 described_image。换图留字后标记待核对，只改声音不会自动确认旧字。 | test_replace_actor_uses_its_own_identity_and_tracks_changed_library_image |
| 构图与首尾帧遗漏服饰 | 无选角的构图读剧本设定。已选构图时，文字覆盖该帧全体出镜角色，已在构图中的肖像不重复传入。 | test_default_identity_text_figure_and_media_suppression、test_endpoint_cast_uses_only_needed_references |
| 中途入场缺参考 | 尾帧依赖补入新到场者肖像，移除离场者的独立肖像及外貌文字。有构图、无构图均覆盖。 | test_endpoint_cast_uses_only_needed_references 的两个参数 |
| 用户难以核对 | 应用页“本次角色外貌”按角色和幕次列出有效英文和中文来源，展开时可查看尚未保存的选择。 | test_application_text_without_assets_reopens |
| 确认时外部资产变化 | 客户端发送核对时的输入摘要。带修改时先用原选择重算基础摘要，再应用编辑。若已预览新选择，同时核对其结果。冲突返回 409，普通保存仍可用。 | test_confirm_guards_disk_input_before_unsaved_edits、test_preview_guards_newly_selected_library_asset |

入口见 [Craft 角色保存](file:///F:/ComfyUI-Mie-Craft/mie_craft/assets/library.py)、[应用方案](../../webapp/services/script_application.py)、[图像准备](../../webapp/services/application_media.py)、[外貌解析](../../tela_production/reference_prompt.py)、[应用界面](../../webapp/templates/apply.html)、[接口回归](../../webapp_tests/test_script_application.py)。

## 检查结果

- [网页离线套件](file:///C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/flow-audit/webapp-final.log) 692 通过、11 跳过。单独执行 [应用相关浏览器测试](file:///C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/flow-audit/browser-p0.log) 8 通过。Craft 自检及 [5 项单测](file:///C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/flow-audit/craft-tests.log) 通过。
- [开发环境 Production](file:///C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/flow-audit/production-after.log) 24 通过。[V9 分段](file:///C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/flow-audit/segments-after.log) 14 通过。额外用 V9 自带 Python 跑 [Production 套件](file:///C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/flow-audit/production-v9.log) 时 23 通过、1 个命令行入口失败。python313._pth 不包含项目目录，直接用 -m tela_production 无法定位模块。以[显式入口](file:///C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/flow-audit/../v9_cli_check.py)另测，plan 与 audit 均匹配。未修改全局 Python 搜索路径。
- [V9 隔离复现](file:///C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/flow-audit/after.log) 采用临时库和真实角色副本。小猫左腕白珍珠进入五幕、多人构图及首帧。换角、换图待核对、确认前外部更新均复核通过。[尾帧探针](file:///C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/flow-audit/after-tail.log) 两条路径均传入猫爷爷的肖像及说明。
- [修复后重新编译的五幕](file:///C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/flow-audit/after/real-page.json) 与 [修复前网页重新编译的五幕](file:///C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/flow-audit/real-page.json) 逐字段相同。用户认可的单变量实机版使用了另外两名演员的旧描述，见原复核报告。只验证了实际提交前的图像输入和方案，未重新生成视频。
- V9 的 H3 插件为工作区目录链接。Craft 与仓库比对后只需更新 assets/library.py，已备份旧模块。启动器首次 restart 遇到旧进程尚未释放端口，确认退出后通过 start 恢复，8188 就绪并核实 H3 一采、二采、应用导出、Tela 图像、单段采样节点。后续收短冲突提示、刷新网页预览缓存并明确仅用图的判断，额外停启命令被策略拒绝，服务仍在运行。最后几处调整通过新进程测试；H3 网页伴生服务未启动。

## 边界

本轮不批量改写旧角色。旧元数据没有描述对应图标识时延续原来行为，下一次经 Craft 保存时建立关联。直接绕过 Craft 手改文件不属于这套关联机制。历史英文长文提取、短卡建档优化留在 P1。未更改 Tela 采样、种子、二采设置或已确认历史成片。
