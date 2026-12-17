# 页数核验提速与绿色版瘦身（2026-12-17）

## 1. 页数核验提速

原实现每次 flow 转换后都把 DOCX 整份交给 WPS/Office/LibreOffice 导出 PDF 再数页；
WPS 导出 100 页 DOCX 需要数十秒，直接拉高 PDF→Word 端到端耗时。

现在 `page_guard.rendered_docx_page_count` 优先调用
`OfficeComRunner.count_docx_pages`：通过常驻 PowerShell 宿主的 `count_pages` 动作
打开 Word/WPS，执行 `Repaginate()` 后读取 `ComputeStatistics(2)`（wdStatisticPages）。
COM 不可用、失败或返回值非法时才回退原来的「导出 PDF 再数页」路径；
无任何办公套件时仍跳过核验。

- 16 页专利样本（实际排版 23 页）：冷启动 3.6 s、热调用 1.6 s，可直接识别
  用户反馈的 16→23 页漂移。
- 单测：`tests/test_office_host.py`（请求/响应解析）、
  `tests/test_page_count_guard.py`（COM 快速路径不回退渲染）。

## 2. 新链路性能基线（并发 6，2026-12-17 21:37）

完整数据见 `perf_20261217_page_guard.json` / `perf_20261217_page_guard.md`。

| 样本 | 页 | 耗时 | 100 页折算 | 目标 ≤30 s |
|---|---:|---:|---:|---|
| 公开-云计算白皮书2024.pdf | 61 | 14.41 s | 23.62 s | ✅ |
| 公开-可信数据空间发展报告.pdf | 61 | 11.03 s | 18.08 s | ✅ |
| 公开-数字中国发展报告2024.pdf | 68 | 9.90 s | 14.56 s | ✅ |
| 公开-arxiv_cs_lg_02.pdf（图册/公式密集） | 54 | 74.22 s | 137.44 s（外推） | ❌ |
| AI系统：原理与架构--911页.pdf（前 100 页） | 100 | **23.79 s** | 23.79 s | ✅ |
| 公开-病历基础模板_黑龙江.pdf（前 77 页） | 77 | 19.05 s | 24.74 s | ✅ |

结论：指标 7「100 页文本层 PDF→Word ≤30 s」仍达标（23.79 s）。
与页数守护前的 15.83 s 相比增加约 8 s，主要由页数不一致时的固定版式回退与
页数核验带来；`arxiv_cs_lg_02` 这类图册/矢量密集样本仍超线，且由旧基线
35.36 s 增至 74.22 s（54 页流式输出 126 页，触发整份固定版式回退）。

## 3. 绿色版瘦身

| 措施 | 节省 |
|---|---:|
| 默认不打包 TableFormer 权重（运行期默认关闭、实验接入实测 cell CER 低于 SLANet+），改为 `CONVERT_INCLUDE_TABLEFORMER=1` 显式开启 | ~215 MB |
| 排除主链路未使用的 `scipy` / `pandas` | ~79 MB |
| 去掉 cv2 的视频 `opencv_videoio_ffmpeg500/510` DLL（已实测 import cv2、imdecode、resize 正常） | ~69 MB |

本机构建产物从 **710.7 MB** 降至 **332.9 MB**（−53%），仍保留 RapidOCR（约 16 MB）、
SLANet+（7.4 MB）、HEIF/rawpy 等默认能力；距 300 MB 目标还差约 33 MB，
进一步压缩需要替换 OpenCV 运行时（如旧版 headless 轮子）或把 OCR 拆成可选包，
本轮未做以免破坏默认离线能力。

## 3.1 精度影响审查（体积减少不得牺牲精度）

本轮裁剪逐项确认不动默认精度路径：

- **TableFormer 权重**：运行期 `tableformer.is_enabled()` 默认关闭（仅 `CONVERT_TABLEFORMER=1`），
  且 26 份公开样本实测其当前接入的 cell CER 劣于 SLANet+（clean-200 30.43%→38.46%、
  可信数据空间 28.87%→42.90%、病历模板 24.30%→82.24%）；默认精度路径始终是随包的
  SLANet+（7.4 MB），本次保留不动。仅实验开关失去包内权重，需要时用
  `CONVERT_INCLUDE_TABLEFORMER=1` 重新打包并设 `CONVERT_TABLEFORMER=1`。
- **scipy / pandas**：代码库与转换/OCR/表格主链路均无直接导入，排除后全量 1471 项
  测试通过，打包 OCR 冒烟与 PDF→Word 冒烟通过。
- **cv2 视频 ffmpeg DLL**：只服务视频读写；文档/图片/OCR 链路使用图像编解码与处理，实测
  `import cv2`、`imencode/imdecode`、`resize` 与打包 OCR 均正常；cv2 图像算法本身未变。

未改动任何转换器、版面/表格/OCR 算法、模型权重或质量阈值；质量基线（版面、字符召回、
OCR CER/表格 F1）口径与代码路径不变。后续若想继续压低体积，禁止删除默认启用的模型、
算法或质量相关依赖；宁可停在更大体积。

## 4. 打包冒烟验证

- 启动 `dist/文档转换服务/文档转换服务.exe`：`/api/health` 200，
  `/api/transformations` 返回 198 项。
- OCR：扫描 PDF 识别 `文档转换OCR 2026`，返回 1 页可检索 PDF。
- PDF→Word：2 页 PDF 以 flow 模式转换成功，输出 DOCX 2 页（页数守护生效）。
- 包内无 `tableformer/`，存在 `slanet-plus.onnx`；`使用说明.txt` 已包含页数核验
  快速路径与 TableFormer 打包开关说明。