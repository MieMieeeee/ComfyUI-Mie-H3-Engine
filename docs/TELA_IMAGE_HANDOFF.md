# Tela H3 Image 参考生图联调说明

2026-12-12，Windows V9，Tela CLI 0.5.19，RTX 5080。

## H3 Engine 已接入的接口

- 以 Tela 仓库的 `example_workflows/Tela H3 Image.json` 为准。工作台内置了[对应的 API 模板](../webapp/examples/tela_h3_image.api.json)，不读取开发机器的绝对路径。
- 纯文字只提交 MieTelaImage 和 SaveImage。随参考图增加 LoadImage，按顺序连入 `reference_images.ref_image_0` 至 `reference_images.ref_image_8`。只传实际选用的图片。文案中的 Picture 从 1 编号。
- 模型沿用示例中的 H3 Image INT8 ConvRot、Qwen3-VL 32B INT8 ConvRot、H3 Image FP16 VAE。自动步数、Euler、8 GB 预算。剧本端覆盖提示词、种子、画幅和保存前缀。
- 未修改 Tela 仓库或 V9 的插件源码。以下路径处理仅用于这台开发机，没有写进插件或首次启动逻辑。

## 能复现的差别

1. 在无其他 GPU 任务时，文生图输出一张 2048 × 1152 的面包店空景。
2. 将这张图通过一个 LoadImage 接到 0 号参考输入，要求只在左侧窗边新增一盆红色郁金香。保持其他参数一致。
3. V9 已登记 `vae/MiniMax-H3/minimax_h3_video_vae_fp16.safetensors`，Tela 的图片节点只向 CLI 传入图像 VAE。未配置 Tela 模型根目录时，单图任务报 `video VAE encoder not found: minimax_h3_video_vae_fp16.safetensors`。仅保留同一嵌套子目录时，运行时仍按根目录下的 `vae/文件名` 查找。
4. 当前测试机已将 `%USERPROFILE%/.tela/models/vae` 通过 Windows 目录联接指向 `F:/ComfyUI_Models/models/vae/MiniMax-H3`。CLI 能直接找到对应权重后，单图任务成功输出，保留了原构图且增加了红花。该联接会掩盖原始问题，独立复现应使用隔离的模型根目录。不要删除联接目标目录内的原始模型。
5. 多图仅离线检查过顺序、数量上限与图连接。按用户要求，实机测试已暂停。

## 建议 Tela 侧核对

- 先确认该版本的 H3 Image 参考路径是否确实需要视频编码器。若需要，可从 ComfyUI 注册的 VAE 目录解析并显式传入对应的编码器路径，或在缺失时给出明确提示。若不需要，建议让 CLI 跳过视频 VAE 查找。
- 验收时分别覆盖无图、单图、布景加三位演员。建议使用嵌套的 VAE 模型目录和没有上述联接的用户环境，验证不依赖开发机的配置。
- 本次另遇到并行 GPU 作业造成显存预检失败。它与视频 VAE 路径错误独立，工作台已分别显示处理提示。
