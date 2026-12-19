# 拍照件透视（梯形）矫正：口径与首轮实测（2026-12-18）

## 1. 问题

手机斜拍一页纸时，纸张在照片里是四边形：上窄下宽、四角不齐。OCR 对这种几何
畸变很敏感——同一文字行被切成两段、行首缩进错乱、表格竖线在两侧歪斜，最终
体现为扫描件 TXT/Word 的行级错位。此前只有 ±3° 的**旋转**矫正
（`tables/ruling_grid.py::estimate_skew`、`operations/pages.py::_estimate_skew_correction`），
没有**透视**矫正。

## 2. 做法

新增 `convert_tool/infrastructure/ocr/perspective.py`：

| 步骤 | 规则 |
|---|---|
| 缩放 | 长边缩到 1000 px 检测，四角坐标按比例还原 |
| 纸张掩膜 | 灰度 ≥170 → 形态学闭运算 15×15 → 取最大外轮廓 |
| 四边形 | `approxPolyDP(0.02×周长)` 必须正好 4 点且凸 |
| 生效条件 | 面积占整图 ≥45%、四角平均偏离外接矩形 ≥8 px、内角与 90° 最大偏差 ≥2°、四角外侧背景均值 <205（排除白底扫描件） |
| 变换 | `getPerspectiveTransform` + `warpPerspective(INTER_CUBIC)`，目标尺寸取四边最长边 |
| 失败 | 未装 OpenCV、图像损坏、条件不满足 → 原样返回，不产生任何回归 |

接入三个 OCR 引擎（RapidOCR / Tesseract / Windows OCR）：矫正图先走原有红章
两遍择优链路，再与原图识别结果按 `choose_better` 综合分决胜；矫正生效时页级
`notices` 追加「检测到拍摄透视，已做梯形矫正并择优；如边缘仍歪斜建议重拍」，
只提示不删正文。

## 3. 验证

`tests/test_ocr_perspective.py`（5 项，全绿）：

1. 合成斜拍照片（白纸 + 8 行文字 + 深灰桌面）检测四角，与真值误差 ≤6 px，矫正后宽高比回到页面比例 ±6%，墨迹量不低于原页 80%；
2. 正立页面原样返回（字节完全一致）；
3. 白底扫描件（无深色桌面）不矫正；
4. 非图像字节原样返回；
5. 引擎级：矫正生效时页级提示含「梯形矫正」，正文取矫正结果。

定向回归：`test_ocr_perspective / test_ocr_digits / test_windows_ocr /
test_ocr_offline_pipeline / test_p1_ocr / test_ocr_precision_gate` 共 **30 passed**
（134 s）。

## 4. 边界（未完成部分）

- **弯曲/卷曲矫正**（书脊、装订成册、纸张卷边）：本轮当时未做；2026-12-19 已由
  `ocr/curvature.py` 以竖条投影追踪 + 去线性 + 保守门限 + `cv2.remap` 列向拉直补齐
  （纯 OpenCV/NumPy，不引入 DocUNet/DewarpNet 等模型权重），接入三引擎与图片表格链路并原图择优；
  合成弯页验证见 `20261219_curvature_correction.md`，真实书脊拍照样本仍待补测。
- 依赖：OpenCV 由 RapidOCR 引入（本机 `cv2 5.1.0`），未在 `pyproject.toml` 显式声明；
  代码对 OpenCV 是**可选依赖**（缺失即跳过矫正），因此不改变绿色版依赖口径。
- 单页多花一次识别（仅当矫正生效）属精度优先的有意取舍，符合「精度优先、效率可降」口径。