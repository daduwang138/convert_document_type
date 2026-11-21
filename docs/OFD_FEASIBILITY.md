# OFD 支持可行性验证报告

> 验证日期：2026-11-21 · 结论：**不引入现成库，B1 调整为「先自研只读解析」**

## 1. 验证目的

B1（OFD 全链路）预估 6–10 周，先用半天做可行性验证，避免把大投入押在不确定的方向上。

## 2. 验证环境

- 候选库：`easyofd 20260427`（纯 Python，73KB，依赖 PyMuPDF / reportlab / xmltodict / fontTools / loguru / pyasn1）
- 样本：无真实 OFD，用库自身的 `pdf2ofd()` 生成符合规范的样本（ZIP + XML 结构已核实：`OFD.xml`、`Doc_0/Document.xml`、`Doc_0/Pages/Page_0/Content.xml`、`Doc_0/Res/Image_*.jpg`）
- 验证方式：PDF → OFD → PDF 往返，检查结构合法性与文本保留

## 3. 实测发现（三个阻碍）

### 3.1 默认输出是图片型 OFD，文本不可编辑

`pdf2ofd(pdf_bytes)` 默认 `optional_text=False`：把 PDF 页面渲染成图片嵌入 OFD。往返后文本层完全丢失（`get_text()` 为空）——与本项目「可编辑文本」的产品底线冲突。

### 3.2 开启文本模式后，库自己都解析不了

`pdf2ofd(..., optional_text=True)` 确实生成了 `<ofd:TextObject>` / `<ofd:TextCode>`（可编辑文本对象），但用同一库的 `read() + to_pdf()` 解析时直接崩溃：

```
File "easyofd/parser_ofd/file_content_parser.py", line 41, in fetch_cell_info
    cell_d["size"] = float(row['@Size'])
KeyError: '@Size'
```

生成器与解析器不自洽——写出的 XML 缺少读取所需的属性。说明该库的文本路径没有经过往返测试。

### 3.3 工程缺陷：硬编码相对路径临时目录

`pdf2ofd` 内部执行 `os.mkdir('./test')` 且不清理：

- 第二次调用即 `FileExistsError`（WinError 183）
- 并发调用必然冲突
- 污染进程当前工作目录

对单进程常驻服务（本项目架构）是不可接受的。

## 4. 结论

| 方向 | 可行性 | 说明 |
|---|---|---|
| OFD → PDF / JPG（读） | ⚠️ 库可用但未验证真实样本 | 图片型 OFD 能转，但输出无文本层（不可搜索） |
| PDF → OFD（写） | ❌ 不可用 | 文本模式自产自销都崩溃；图片模式违背可编辑要求 |
| 引入 easyofd 到生产 | ❌ 不引入 | 临时目录缺陷 + 读写不自洽 |

**已卸载 easyofd，未进入项目依赖。**

## 5. 调整后的 B1 方案

**自研只读解析**（OFD → PDF / TXT），理由与路径：

1. OFD 容器是标准 ZIP，页面内容是带命名空间的 XML（`ofd:TextObject` / `ofd:ImageObject`），用标准库 `zipfile` + `xml.etree.ElementTree` 即可解析，无需第三方依赖
2. 渲染复用现有 PyMuPDF 能力（文本按 Boundary 坐标放置、图片按 Resource 映射）
3. 只做读方向——电子发票、政务公文的场景是「拿到 OFD 要转成 PDF/入库」，写方向（PDF→OFD）需求弱且规范实现成本高

**修正工作量**：只读方向 4–6 周（文本坐标映射与字体回退是主要难点）；写方向延后，待有真实需求再评估。

**前置条件**：需要收集真实 OFD 样本（至少含：电子发票 OFD、带图片的公文 OFD、多页 OFD）后再启动——没有真实样本，解析器的兼容性无法验证。这也是本次验证用合成样本的局限所在。

## 6. 对路线图的影响

- B1 从「直接实现」调整为「收集样本 → 自研只读解析 → 视情况扩展写方向」
- M4 阶段排期不变，但交付物改为「OFD → PDF/TXT 只读支持」
- 其余路线（M5 版式还原等）不受影响
