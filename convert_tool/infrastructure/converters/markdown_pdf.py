"""Markdown → PDF：复用零依赖 Markdown→HTML 子集，用 PyMuPDF Story 排版。

不引入 pandoc / LibreOffice：Story 直接吃 HTML+CSS，内置 `china-ss` 字体覆盖
中英文，输出保留文本层。排版能力上限与 `md → html` 一致（标题、列表、引用、
代码块、行内样式；表格尚未解析），所以标签是「尽力还原」而非像素级还原。
"""

from __future__ import annotations

from .contracts import ConversionContext

PAGE_WIDTH = 595.28  # A4
PAGE_HEIGHT = 841.89
MARGIN = 56.7  # 2cm

_CSS = """
body { font-family: china-ss; font-size: 11pt; line-height: 1.6; margin: 0; }
h1 { font-size: 22pt; margin: 18pt 0 10pt; }
h2 { font-size: 18pt; margin: 16pt 0 8pt; }
h3 { font-size: 15pt; margin: 14pt 0 8pt; }
h4, h5, h6 { font-size: 12pt; margin: 12pt 0 6pt; }
p { margin: 6pt 0; }
ul, ol { margin: 6pt 0 6pt 18pt; }
li { margin: 2pt 0; }
blockquote { margin: 8pt 0; padding-left: 10pt; color: #555; border-left: 2pt solid #999; }
pre { margin: 8pt 0; padding: 8pt; background-color: #f4f4f4; white-space: pre-wrap; }
code { font-family: china-ss; }
hr { border: none; border-top: 0.5pt solid #ccc; margin: 12pt 0; }
a { color: #0645ad; }
"""


class MarkdownToPdfConverter:
    def convert(self, context: ConversionContext) -> None:
        import pymupdf

        from .markup import markdown_to_html

        source = context.source_path.read_text(encoding="utf-8", errors="replace")
        context.abort_if_requested()
        html = markdown_to_html(source)
        story = pymupdf.Story(html=html, user_css=_CSS)
        mediabox = pymupdf.Rect(0, 0, PAGE_WIDTH, PAGE_HEIGHT)
        content = pymupdf.Rect(MARGIN, MARGIN, PAGE_WIDTH - MARGIN, PAGE_HEIGHT - MARGIN)

        def rectfn(index, filled):
            # Story 每次请求新矩形就是一页；页级边界检查取消，与项目约定一致。
            context.abort_if_requested()
            return (mediabox, content, pymupdf.Matrix(1, 1))

        document = story.write_with_links(rectfn)
        try:
            document.save(str(context.target_path), garbage=4, deflate=True)
        finally:
            document.close()
