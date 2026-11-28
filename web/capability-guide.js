/* 能力说明导览：结构参考《文档格式转换全景清单》，内容对应本工具现状。
 * 下方动态能力表由 app.js / desktop.js 从 /api/transformations 渲染，是运行时状态的唯一依据。
 * 网页版与桌面版共用本片段，避免两端说明不一致。
 */
window.CAPABILITY_GUIDE_HTML = `
<div class="capability-guide">
  <section style="margin-bottom:16px;padding:14px 16px;border:1px solid var(--border,#e5e7eb);border-radius:8px">
    <h2 style="margin:0 0 8px;font-size:16px">先记住一条规律</h2>
    <p style="margin:4px 0;line-height:1.7"><b>可编辑 → 展示</b>（Word→PDF、图片→PDF）源文件信息完整，免费且高精度；<b>展示 → 可编辑</b>（PDF→Word、图片→Excel）语义已丢失，只能重建，收费软件卖的就是这个能力，且未必准。</p>
    <p style="margin:4px 0;color:var(--muted,#6b7280)">精度标记：★★★★★ 近乎无损 ｜ ★★★★☆ 高，偶有瑕疵 ｜ ★★★☆☆ 可用，需人工核对 ｜ ★★☆☆☆ 勉强 ｜ ★☆☆☆☆ 基本不可用。</p>
    <p style="margin:4px 0;color:var(--muted,#6b7280)">表内精度指本工具当前实现的保真度；具体某条能力今天是否可用，以下方动态表为准。</p>
  </section>

  <section style="margin-bottom:16px">
    <h2 style="font-size:15px;margin:0 0 6px">一、高精度 + 免费（正向导出类）</h2>
    <table style="width:100%;border-collapse:collapse;font-size:12px">
      <thead><tr><th style="text-align:left;padding:6px;border-bottom:1px solid var(--border-strong,#d1d5db)">转换方向</th><th style="padding:6px;border-bottom:1px solid var(--border-strong,#d1d5db)">精度</th><th style="text-align:left;padding:6px;border-bottom:1px solid var(--border-strong,#d1d5db)">本工具实现</th><th style="text-align:left;padding:6px;border-bottom:1px solid var(--border-strong,#d1d5db)">备注</th></tr></thead>
      <tbody>
        <tr><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">Word → PDF</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb);text-align:center">★★★★☆</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">有 LibreOffice 走它，没有则内置渲染</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">像素级效果请用 WPS/Office 导出</td></tr>
        <tr><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">PPT / Excel → PDF</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb);text-align:center">★★★★☆</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">LibreOffice 导出（需外部程序）</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">分页截断先在源文件调打印区域</td></tr>
        <tr><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">图片 → PDF</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb);text-align:center">★★★★★</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">原图位流直嵌，多帧逐页；HEIC 先解码 PNG</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">不重编码，打印不发虚</td></tr>
        <tr><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">PDF → 图片</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb);text-align:center">★★★★★</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">按 DPI 渲染；单页 PNG / 多页 ZIP / 多页 TIFF</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">打印场景设 <code>CONVERT_RENDER_ZOOM=4.2</code></td></tr>
        <tr><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">Markdown → HTML / PDF / Word</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb);text-align:center">★★★☆☆</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">md→html/pdf/docx/txt；PDF 用 PyMuPDF Story</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">无需 pandoc；表格尚未解析</td></tr>
        <tr><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">HTML → PDF</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb);text-align:center">★★★★☆</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">LibreOffice 导出（需外部程序）</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">复杂 CSS 分页偶有瑕疵</td></tr>
        <tr><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">Word → HTML / Markdown</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb);text-align:center">★★★★☆</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">保留标题、列表、粗斜体、表格</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">不导出图片与视觉样式</td></tr>
        <tr><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">Excel ↔ CSV</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb);text-align:center">★★★★★</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">xlsx↔csv，另支持 csv/json/xlsx 三向</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">CSV 丢公式、格式、多 sheet 是格式特性</td></tr>
        <tr><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">Word / PPT / Excel → 图片</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb);text-align:center">★★★★☆</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">两步：先转 PDF，再转 PNG</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">没有一条龙入口</td></tr>
      </tbody>
    </table>
  </section>

  <section style="margin-bottom:16px">
    <h2 style="font-size:15px;margin:0 0 6px">二、图片格式互转（补充类，基本全免费）</h2>
    <table style="width:100%;border-collapse:collapse;font-size:12px">
      <thead><tr><th style="text-align:left;padding:6px;border-bottom:1px solid var(--border-strong,#d1d5db)">转换方向</th><th style="padding:6px;border-bottom:1px solid var(--border-strong,#d1d5db)">精度</th><th style="text-align:left;padding:6px;border-bottom:1px solid var(--border-strong,#d1d5db)">本工具实现</th><th style="text-align:left;padding:6px;border-bottom:1px solid var(--border-strong,#d1d5db)">备注</th></tr></thead>
      <tbody>
        <tr><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">HEIC / HEIF → JPG / PNG</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb);text-align:center">★★★★★</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">可选 pillow-heif 注册 Pillow opener</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">另支持 BMP/TIFF/WebP/PDF/XLSX</td></tr>
        <tr><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">WebP → JPG / PNG</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb);text-align:center">★★★★★</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">PillowImageConverter</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">AVIF 尚未支持</td></tr>
        <tr><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">PNG / JPG / BMP / TIFF / WebP 互转</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb);text-align:center">★★★★★</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">20 个方向；透明底合成白底、EXIF 摆正、DPI 传递</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">多帧输出 ZIP</td></tr>
        <tr><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">JPG → 压缩 PDF / 图片瘦身</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb);text-align:center">★★★★☆</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">图片→PDF 无损直嵌；PDF 瘦身用 pdf_optimize</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">图片自身瘦身未做</td></tr>
        <tr><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">位图 → 矢量 SVG</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb);text-align:center">★☆☆☆☆</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">未实现</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">描摹质量差，专业工具更合适</td></tr>
      </tbody>
    </table>
  </section>

  <section style="margin-bottom:16px">
    <h2 style="font-size:15px;margin:0 0 6px">三、免费，但精度取决于源文件质量</h2>
    <table style="width:100%;border-collapse:collapse;font-size:12px">
      <thead><tr><th style="text-align:left;padding:6px;border-bottom:1px solid var(--border-strong,#d1d5db)">转换方向</th><th style="padding:6px;border-bottom:1px solid var(--border-strong,#d1d5db)">精度</th><th style="text-align:left;padding:6px;border-bottom:1px solid var(--border-strong,#d1d5db)">本工具实现</th><th style="text-align:left;padding:6px;border-bottom:1px solid var(--border-strong,#d1d5db)">备注</th></tr></thead>
      <tbody>
        <tr><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">文字版 PDF → TXT / MD</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb);text-align:center">★★★★☆</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">PyMuPDF 提取，保留标题/列表/表格结构</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">双栏、页眉页脚需核对</td></tr>
        <tr><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">PDF → Markdown（表格公式）</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb);text-align:center">★★★☆☆</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">表格结构保留；公式四级识别链</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">未装重依赖时只剩启发式</td></tr>
        <tr><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">简单排版 PDF → Word</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb);text-align:center">★★★☆☆</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">pdf2docx + 扫描件 OCR 回退</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">复杂版式会简化</td></tr>
        <tr><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">有框线表格 PDF → Excel</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb);text-align:center">★★★★☆</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">线框/无框、跨页合并、多表分 sheet</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">复杂版面需人工核对</td></tr>
        <tr><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">截图 / 照片表格 → Excel</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb);text-align:center">★★★☆☆</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">OCR 行框 → 行聚类 + 列投影</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">倾斜、反光、小字会掉字</td></tr>
        <tr><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">扫描 PDF → 文字</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb);text-align:center">★★★★☆</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">RapidOCR → Tesseract → Windows OCR 三级回退</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">输出可搜索 PDF / TXT</td></tr>
        <tr><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">OFD → PDF（电子发票、公文）</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb);text-align:center">★☆☆☆☆</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">未实现，已评估只读方案（4–6 周）</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">前置条件是拿到真实样本</td></tr>
        <tr><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">PDF → PDF/A</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb);text-align:center">★★★★☆</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">pdf_optimize 的 mode=pdfa（Ghostscript）</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">未装时执行期明确报错</td></tr>
        <tr><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">PDF 压缩 / 合并 / 拆分 / 加水印</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb);text-align:center">★★★★★</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">页面级无损；重采样压缩属有损</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">压缩分档可控</td></tr>
      </tbody>
    </table>
  </section>

  <section style="margin-bottom:16px">
    <h2 style="font-size:15px;margin:0 0 6px">四、高精度有困难的（收费重灾区）</h2>
    <table style="width:100%;border-collapse:collapse;font-size:12px">
      <thead><tr><th style="text-align:left;padding:6px;border-bottom:1px solid var(--border-strong,#d1d5db)">转换方向</th><th style="padding:6px;border-bottom:1px solid var(--border-strong,#d1d5db)">精度</th><th style="text-align:left;padding:6px;border-bottom:1px solid var(--border-strong,#d1d5db)">本工具实现</th><th style="text-align:left;padding:6px;border-bottom:1px solid var(--border-strong,#d1d5db)">备注</th></tr></thead>
      <tbody>
        <tr><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">复杂 PDF → Word（还原版式）</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb);text-align:center">★★★☆☆</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">pdf2docx + 后处理，保内容不保版式</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">双栏、跨页表格需人工核对</td></tr>
        <tr><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">扫描件 / 图片 → Word（带排版）</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb);text-align:center">★★☆☆☆</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">OCR + 坐标重建为可编辑 DOCX</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">复杂表格会简化</td></tr>
        <tr><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">无框线 / 合并单元格 → Excel</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb);text-align:center">★★★☆☆</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">无框线启发式 + 合并单元格处理</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">复杂版面需核对</td></tr>
        <tr><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">PDF → PPT（可编辑）</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb);text-align:center">★★★★☆</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">文本按坐标还原为可编辑文本框</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">不是「截图塞进 PPT」</td></tr>
        <tr><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">数学公式 → LaTeX / Word 公式</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb);text-align:center">★★☆☆☆</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">仅服务 PDF→MD/DOCX 链路</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">无独立「图片公式→LaTeX」入口</td></tr>
        <tr><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">手写体 → 文字</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb);text-align:center">★☆☆☆☆</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">未实现</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">专用模型才有意义</td></tr>
        <tr><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">PDF 原文编辑（改字不改版）</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb);text-align:center">★☆☆☆☆</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">未实现</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">需排版引擎，已评估延后</td></tr>
        <tr><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">PDF → Excel 票据结构化</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb);text-align:center">★★★☆☆</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">extract_fields + invoice_ledger</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">扫描件需先 OCR</td></tr>
        <tr><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">CAJ / PDF→DWG / PDF→LaTeX / 思维导图</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb);text-align:center">★☆☆☆☆</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">未实现</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">私有格式、图层丢失或需语义提炼</td></tr>
        <tr><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">古籍竖排 / 繁体异体字 OCR</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb);text-align:center">★☆☆☆☆</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">未实现</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">通用引擎失效，需专业平台</td></tr>
      </tbody>
    </table>
  </section>

  <section style="margin-bottom:16px">
    <h2 style="font-size:15px;margin:0 0 6px">五、扩展：非文档类但常被问到</h2>
    <table style="width:100%;border-collapse:collapse;font-size:12px">
      <thead><tr><th style="text-align:left;padding:6px;border-bottom:1px solid var(--border-strong,#d1d5db)">转换方向</th><th style="padding:6px;border-bottom:1px solid var(--border-strong,#d1d5db)">精度</th><th style="text-align:left;padding:6px;border-bottom:1px solid var(--border-strong,#d1d5db)">本工具实现</th><th style="text-align:left;padding:6px;border-bottom:1px solid var(--border-strong,#d1d5db)">备注</th></tr></thead>
      <tbody>
        <tr><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">音频 / 视频 → 文字</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb);text-align:center">★☆☆☆☆</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">未实现</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">Whisper / 剪映更合适</td></tr>
        <tr><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">PPT → 视频</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb);text-align:center">★☆☆☆☆</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">未实现</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">PPT 自带导出</td></tr>
        <tr><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">视频 → GIF / 提取音频</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb);text-align:center">★☆☆☆☆</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">未实现</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">ffmpeg 本职</td></tr>
        <tr><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">Word 试卷 → 纯题目文本</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb);text-align:center">★☆☆☆☆</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">未实现</td><td style="padding:6px;border-bottom:1px solid var(--border,#e5e7eb)">属内容清洗，规则脚本更快</td></tr>
      </tbody>
    </table>
  </section>

  <section style="margin-bottom:16px;padding:12px 16px;border:1px solid var(--border,#e5e7eb);border-radius:8px">
    <h2 style="margin:0 0 8px;font-size:15px">六、三条判断规则</h2>
    <ol style="margin:0;padding-left:20px;line-height:1.8">
      <li><b>看信息流向，不用记表格</b>：可编辑 → 展示 = 免费高精度；展示 → 可编辑 = 警惕收费且未必准。</li>
      <li><b>收费 ≠ 高精度</b>：Acrobat 对复杂双栏 PDF 转 Word 也常翻车。验收只有一条：转出来的东西能不能正常编辑、表格是不是真表格。本工具 PDF→PPT 用坐标还原可编辑文本框，不是截图。</li>
      <li><b>免费开源栈已覆盖多数需求</b>：本工具把 PyMuPDF、pdf2docx、OCR、LibreOffice 组合在本地，文件不出本机；敏感材料不必传在线转换网站。</li>
    </ol>
  </section>

  <section style="padding:12px 16px;border:1px solid var(--border,#e5e7eb);border-radius:8px">
    <h2 style="margin:0 0 8px;font-size:15px">七、避坑提示</h2>
    <ul style="margin:0;padding-left:20px;line-height:1.8">
      <li><b>PDF 转 PPT</b>：先用一页验收元素是否可编辑，别被「页面截图塞进 PPT」蒙混。</li>
      <li><b>敏感文件</b>：合同、身份信息、内部资料不要传在线工具；本工具本地运行。</li>
      <li><b>DRM 电子书</b>：calibre 转不了带版权加密的 MOBI/AZW3，去除 DRM 有法律风险。</li>
      <li><b>PDF 转 Word 后必查三处</b>：跨页表格、双栏顺序、页眉页脚混入正文。</li>
      <li><b>打印场景</b>：PDF→图片设 300DPI（<code>CONVERT_RENDER_ZOOM=4.2</code>）；图片→PDF 用原图嵌入，不要二次压缩。</li>
    </ul>
  </section>
</div>
`;
