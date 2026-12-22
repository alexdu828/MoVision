"""纯 Python A4 PDF 兜底生成器。

WeasyPrint 依赖系统 Pango/Cairo；在缺少这些动态库的环境中仍应能导出
可用 PDF（A4、页眉、页脚页码）。仅输出文本内容，样式由 WeasyPrint 负责。
"""

from __future__ import annotations

import html as _html
import re
from datetime import datetime

A4_WIDTH = 595
A4_HEIGHT = 842
MARGIN_X = 40
MARGIN_TOP = 56
MARGIN_BOTTOM = 50
LINE_HEIGHT = 14
MAX_LINES_PER_PAGE = int((A4_HEIGHT - MARGIN_TOP - MARGIN_BOTTOM) / LINE_HEIGHT)


def _plain_lines(html_text: str) -> list[str]:
    text = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", html_text or "",
                  flags=re.IGNORECASE | re.DOTALL)
    text = re.sub(r"<br\s*/?>|</p>|</div>|</li>|</tr>|</h[1-6]>", "\n", text,
                  flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", " ", text)
    text = _html.unescape(text).replace("\u00a0", " ")
    lines: list[str] = []
    for raw in text.splitlines():
        line = re.sub(r"[ \t]+", " ", raw).strip()
        if not line:
            continue
        # 长行折行（按字符估算，适配 A4 宽度）
        while len(line) > 92:
            lines.append(line[:92])
            line = line[92:]
        lines.append(line)
    return lines or ["（报告内容为空）"]


def _pdf_escape(text: str) -> bytes:
    """PDF 文本字符串：仅保留 Latin-1 可编码字符，其余替换为 '?'。"""
    safe = text.encode("latin-1", errors="replace").decode("latin-1")
    return safe.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)").encode("latin-1")


def _content_stream(lines: list[str], page_no: int, page_count: int,
                    header: str, generated_at: str) -> bytes:
    out = bytearray()
    out += b"BT\n/F1 10 Tf\n"
    # 页眉
    out += f"1 0 0 1 {MARGIN_X} {A4_HEIGHT - 28} Tm\n".encode()
    out += b"(" + _pdf_escape(header) + b") Tj\n"
    out += b"0.85 g\n"
    out += f"1 0 0 1 {A4_WIDTH - 130} {A4_HEIGHT - 28} Tm\n".encode()
    out += b"(" + _pdf_escape(generated_at) + b") Tj\n"
    out += b"0 g\n"
    # 正文
    y = A4_HEIGHT - MARGIN_TOP
    out += f"1 0 0 1 {MARGIN_X} {y} Tm\n".encode()
    for line in lines:
        out += b"(" + _pdf_escape(line) + b") Tj\n"
        out += b"0 -14 Td\n"
    # 页脚页码
    out += f"1 0 0 1 {A4_WIDTH / 2 - 30} 24 Tm\n".encode()
    out += b"(" + _pdf_escape(f"Page {page_no} / {page_count}") + b") Tj\n"
    out += b"ET\n"
    return bytes(out)


def build_simple_pdf(html_text: str, *, header: str = "Zabbix Patrol Report") -> bytes:
    """生成最小合法 A4 PDF（多页、页眉、页脚页码）。"""
    all_lines = _plain_lines(html_text)
    pages = [all_lines[i:i + MAX_LINES_PER_PAGE]
             for i in range(0, len(all_lines), MAX_LINES_PER_PAGE)] or [[]]
    page_count = len(pages)
    generated_at = datetime.now().strftime("%Y-%m-%d %H:%M")

    objects: list[bytes] = []
    # 1: Catalog, 2: Pages, 3: Font, then page/content pairs
    objects.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    kids = " ".join(f"{5 + i * 2} 0 R" for i in range(page_count))
    objects.append(f"<< /Type /Pages /Kids [{kids}] /Count {page_count} >>".encode())
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    objects.append(b"<< >>")  # placeholder for object 4

    for i, lines in enumerate(pages):
        page_obj_num = 5 + i * 2
        content_obj_num = page_obj_num + 1
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {A4_WIDTH} {A4_HEIGHT}] "
            f"/Resources << /Font << /F1 3 0 R >> >> /Contents {content_obj_num} 0 R >>".encode()
        )
        stream = _content_stream(lines, i + 1, page_count, header, generated_at)
        objects.append(
            f"<< /Length {len(stream)} >>\nstream\n".encode() + stream + b"endstream"
        )

    # 序列化并计算 xref
    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = [0]
    for idx, obj in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{idx} 0 obj\n".encode() + obj + b"\nendobj\n"
    xref_pos = len(out)
    out += f"xref\n0 {len(objects) + 1}\n".encode()
    out += b"0000000000 65535 f \n"
    for off in offsets[1:]:
        out += f"{off:010d} 00000 n \n".encode()
    out += (f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
            f"startxref\n{xref_pos}\n%%EOF\n").encode()
    return bytes(out)
