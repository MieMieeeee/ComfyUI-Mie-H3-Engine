# 新建角色实测 · 多视图与单侧配饰

2026-12-17，接续 [P1 建档](2026-12-17-h3-identity-p1-implementation.md)。记录中本地证据链接需要原测试机。

## 验收设计

- 用「小猫妹妹」原始三视图重新建档「花裙小猫」。正面视图中珍珠在画面右侧，背面在画面左侧，均对应小猫自身的左前爪。两个耳侧各可见一个蝴蝶结。
- 八次请求均调用网页实际的 `/api/assets/auto` 和 MiniMax-M3.1-Flash-Preview，输入相同原图和名字，未提供原描述、声线文字、左右提示或上一轮结果。每次请求分别起草外貌与音色，短描述由本地提取，不追加识图请求。
- 第五份保存到隔离库。使用原始声样文件与模型返回的音色文字。对照组演员为帽子咩、猫爷爷，沿用已确认的柜台正面与转头构图。构图与首尾帧只检查工作流提示词，未重新绘制。本次不评估无参考角色、自动生成站位或 TTS。
- 八次试验期间修改过指令，不汇总为同条件准确率。

## 每次实际返回

| 编号 | 调整 | 结果 |
|---|---|---|
| [1](file:///C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/real-identity/vision1.json) | P1 原指令 | 手链在左腕。831 字符长文经旧提取器压缩后，首句残缺，颜色列表截断。 |
| [2](file:///C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/real-identity/vision2.json) | 缩短整体篇幅，强调首句毛色 | 左腕正确，写入 girl，手链颜色缺省。 |
| [3](file:///C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/real-identity/vision3.json) | 增加动物身份和配饰材质颜色提示 | 把同一件手链写成两件，分配到左右两侧。此结果不送渲染。 |
| [4](file:///C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/real-identity/vision4.json) | 进一步加入多视图左右映射与去重 | 单串象牙白珍珠，左前腿，未定位至腕部。 |
| [5](file:///C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/real-identity/vision5.json) | 同上 | 左腕白珍珠，部位明确。选作渲染输入，未手改。 |
| [6](file:///C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/real-identity/vision6.json) | 同上 | 只写一只腕部，未确认左右。触发方向核对提示。 |
| [7](file:///C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/real-identity/vision7.json) | 第三幕对照后增加单侧配饰独立成句 | 单独描述，定位到左前腿。 |
| [8](file:///C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/real-identity/vision8.json) | 同第 7 次 | 单独描述，仅写一只前爪。触发方向核对提示。 |

## 实现边界

- [识图指令](../../webapp/services/autodraft.py) 约束篇幅、按佩戴者自身视角统一正背面。无法确认时不猜测。第 4 至 6 次有两次提到左侧，只有一次明确到左腕。输入只有一张三视图，不能外推到其他角色。
- [Craft 提取器](file:///F:/ComfyUI-Mie-Craft/mie_craft/assets/identity.py) 尽量保全紧凑描述的首句和颜色列表，先保留有位置的配饰与主要衣物，再考虑小配件。长枚举仍有取舍。[八次返回回放](file:///C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/real-identity/replay.json) 中第五份和送采内容逐字一致。提取器不会主动纠正原文写错的左右或数量。
- [角色页](../../webapp/static/js/assets.js) 与另存参考入口提示核对疑似成对的配饰和未写左右的单侧配饰。[应用预检](../../webapp/services/production_review.py) 将“两个耳朵”的数量限定在耳饰短句内，避免吞掉另一只手腕的方向提示。提醒不阻断保存，也不替作者选择左右。
- 四份常用旧角色只读复核，三名柜台演员沿用原外貌，一元兔子保留白毛毡、绿裙及兜帽。未修改正式角色库。
- [网页离线](file:///C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/real-identity/offline.log) 697 通过、11 跳过。细化方向提醒后，[相关用例](file:///C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/real-identity/cards-tests.log) 83 通过、[浏览器](file:///C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/real-identity/browser-final.log) 16 通过。Production 编译 24 项通过，Craft 自检及 5 项测试通过。

## 从确认方案到 V9 成片

[审核页](file:///C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/real-identity/review.html) · [成片](file:///C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/real-identity/standard-retry/result.mp4) · [25 帧抽样](file:///C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/real-identity/inspection.jpg) · [建档到两次采样核验](file:///C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/real-identity/audit.json)

1. 从网页接口创建独立角色并绑定原图与原有声样，加载临时库的《红豆派》。检查 [构图与首尾帧工作流输入](file:///C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/real-identity/image-inputs.json)，再应用两张柜台参考。读取 [确认方案](file:///C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/real-identity/confirmed.json)，编译为 [Production JSON](file:///C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/real-identity/plan.json)。原图和声样来自原有角色，文字和短描述来自新角色。
2. 本机 8188 第一次尝试时另一套实例正在验收，显存不足，一采在预检阶段停止。未中断或卸载另一实例。等显存释放后提交同一份五幕计划。将本轮二采的显存预算从 12 GB 调到 8 GB，未改变项目默认值。重试开始时实际空闲约 13.5 GiB。
3. 任务 `60cd2304-7661-449c-8739-f423119928ad`。一份工作流完成一采、二采与组装。五幕分别为 90、107、73、107、141 帧，全部硬切。成片 1920×1088，24 fps，518 帧，约 21.58 秒。逐幕验证一采和二采存档的校验和，二采源指向对应一采，十条存档均含相同的完整角色短描述，五组 PCM 指纹与采样率分别相同。此项只验证音轨复用，不等同于声线与口型的主观验收。
4. [柜台近看](file:///C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/real-identity/wrists.png) 依次取第 28、249、422、508 帧（从 0 计）。第一幕珍珠可见但部分遮挡，第二和第四幕正面能看到左腕珍珠，第五幕转身后可见。第三幕 [四处抽帧](file:///C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/real-identity/scene3.png) 可见腰后多了珍珠样圆珠，左前爪腕部未见完整珠串。该幕未通过。对照 [构图图](file:///C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/real-identity/layout.jpg) 未清楚呈现珠串，[旧成片同帧](file:///C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/real-identity/old.png) 的第三幕则有腕部珠串。旧版另两名演员的文字和小猫声线文字也不同，仅作历史参照。
5. 另做 [第三幕独立对照](file:///C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/real-identity/left-wrist-control/result.mp4)，任务 `8de8256f-23a8-4f10-bb1d-ca27fc4dada9`。仅在隔离的确认方案副本中将与蝴蝶结合写的手链短句独立成句，并明确自身前爪腕部。两次预算均保持 8 GB。程序断言第三幕单条计划替换该段文字后完全相等，包括种子 192616、时长 73 帧、构图、角色参考和声样清单。单幕硬切不接历史，独立运行仅供对照，不拼入五幕原片。

## 对照结论

[原片](file:///C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/real-identity/scene3.png) 与 [复测](file:///C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/real-identity/control3.png) 对齐第三幕相对帧 2、23、39、71。一采存档的实际参考指纹一致，仅 shot 与 prompt 两项不同。将 `and a white pearl bracelet circles her left wrist` 改为单句 `She wears a white pearl bracelet on her own left forepaw at the wrist`。复测四处均看到腕上的白珍珠。腰后仍有圆珠样装饰，因此无法认定腰后细节来自手链移位，也不能区分句子拆开、措辞或部位精度各自的贡献。没有证据证明所有种子都能重复这次改善。

复测手工改的是隔离方案的短描述，用于验证。系统规则改为独立描述单侧配饰，注明佩戴者自身一侧和明确的身体部位，不内置角色或台词。随后第 7、8 次识图均独立成句，但第 8 次侧别仍不明确。两次均未再送 GPU。实际使用仍应保留作者核对入口。没有将复测替换进原片。

V9 的 Craft 模块已同步并备份，H3 使用目录链接。启动器 restart 遇到原进程未及时释放端口，确认无监听后执行 start，8188 恢复并检查五个关键节点。审核页已用浏览器核对八份返回、三个图片、全部链接、五个时间点和手机宽度。

## 第三方复核后的验收范围

角色建档、作者核对、保存与逐幕复用通过。短描述有 420 字符上限，压缩时可能舍弃次要细节。原文保留供比对。五幕原片第三幕仍按上文记录，独立复测不替代原片验收。

首幕的“给我两个红豆派”听感偏男声。核对真实任务，90 帧内小猫、帽子咩、猫爷爷分别绑定 S1、S2、S3 和 Audio 1、2、3。帽子咩的 [参考声音节选](file:///C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/real-identity/sheep-ref.wav) 听感偏中性，文字描述为年轻女声。[成片首幕](file:///C:/Users/administered/.codex/visualizations/2026/12/11/01a2656a-3213-7ec2-93e7-9c5a6950f77f/cases1215/sampling-1216/cast-ref-v1/p0-accessories/real-identity/first-act.wav) 的声线问题单独留项。不能仅凭听感判定借用了猫爷爷的声音。

[此前 90、107、124 帧对照](2026-12-16-h3-cast-layout-dialogue-review.md) 中，换人间隔随帧数增加而变长，催单声线与帽子咩参考样本的相似度未随之上升。时长是否为主因仍未确定。下一步优先在同帧数、同种子、同声样下比较“仅声样”和“声样加音色文字”，然后再独立比较更换声样的影响。本轮未改变渲染策略或正式角色库。
