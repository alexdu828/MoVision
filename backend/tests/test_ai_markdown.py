"""AIAnalyzer._markdown_to_html 渲染与 XSS 防护测试。

覆盖：
- LLM 直接输出的安全 HTML 标签（如 <strong>）正确保留，不再被转义成字面文本
  （这是修复「<strong> 显示为 &lt;strong&gt;」的回归用例）
- 行内 Markdown（**加粗** / *斜体* / `代码`）转换
- 标题统一映射为 <h3>，列表映射为 ul/ol class="ai-list"
- 危险标签（<script>、<img onerror>）被转义，允许标签的危险属性（onclick）被丢弃 —— 防 XSS

_markdown_to_html 不依赖 provider 网络，可直接构造 AIAnalyzer 调用。
"""

import asyncio

import pytest

from app.services.ai.provider import AIProvider
from app.services.ai_analyzer import AIAnalyzer


@pytest.fixture
def analyzer():
    # _markdown_to_html 不触网，仅构造即可
    return AIAnalyzer("https://example.com/api/", "k", "m")


# ── 回归：LLM 安全标签保留，不被转义 ──────────────────────────────────
def test_llm_strong_tag_preserved_not_escaped(analyzer):
    html = analyzer._markdown_to_html("<strong>数据总结</strong>")
    assert "<strong>数据总结</strong>" in html
    assert "&lt;strong&gt;" not in html


def test_analyze_pipeline_preserves_llm_html(analyzer):
    """端到端回归：analyze() 返回的 HTML 必须保留 <strong>，而非转义。"""

    class StrongProvider(AIProvider):
        async def chat_completion(self, messages, **opts):
            return "<strong>数据总结</strong>\n内存使用率持续超过 80%。"

    analyzer._provider = StrongProvider()

    async def run():
        out = await analyzer.analyze({}, [], [])
        assert "<strong>数据总结</strong>" in out
        assert "&lt;strong&gt;" not in out

    asyncio.run(run())


# ── 行内 Markdown 转换 ───────────────────────────────────────────────
def test_inline_bold_italic_code(analyzer):
    html = analyzer._markdown_to_html("这是 **加粗** 和 *斜体* 以及 `代码`")
    assert "<strong>加粗</strong>" in html
    assert "<em>斜体</em>" in html
    assert "<code>代码</code>" in html


# ── 块级结构映射 ─────────────────────────────────────────────────────
def test_headers_map_to_h3(analyzer):
    html = analyzer._markdown_to_html("# 标题\n## 二级\n### 三级\n#### 四级")
    assert html.count("<h3>") == 4
    assert "<h4>" not in html
    assert "标题" in html


def test_unordered_list_uses_ai_list_class(analyzer):
    html = analyzer._markdown_to_html("- 一项\n- 二项")
    assert '<ul class="ai-list">' in html
    assert "<li>一项</li>" in html
    assert "<li>二项</li>" in html


def test_ordered_list_uses_ai_list_class(analyzer):
    html = analyzer._markdown_to_html("1. 其一\n2. 其二")
    assert '<ol class="ai-list">' in html
    assert "<li>其一</li>" in html


def test_quote_block(analyzer):
    html = analyzer._markdown_to_html("> 这是引用")
    assert "<blockquote>这是引用</blockquote>" in html


def test_lists_close_before_following_sections(analyzer):
    """列表遇到空行后必须闭合，否则后续章节会被浏览器嵌套进上一节列表产生缩进。"""
    md = (
        "## 二、故障链分析\n\n"
        "1. 链一\n2. 链二\n\n"
        "## 三、影响范围与风险\n\n"
        "- 风险一\n- 风险二\n\n"
        "## 四、处置建议\n\n"
        "1. 动作一\n2. 动作二"
    )
    html = analyzer._markdown_to_html(md)
    assert (
        '<ol class="ai-list">\n<li>链一</li>\n<li>链二</li>\n</ol>\n'
        '<h3>三、影响范围与风险</h3>'
    ) in html
    assert (
        '<ul class="ai-list">\n<li>风险一</li>\n<li>风险二</li>\n</ul>\n'
        '<h3>四、处置建议</h3>'
    ) in html
    assert html.count('<ol class="ai-list">') == 2
    assert html.count("</ol>") == 2
    assert html.count('<ul class="ai-list">') == 1
    assert html.count("</ul>") == 1


def test_list_closed_before_paragraph_and_code_block(analyzer):
    html = analyzer._markdown_to_html("- 项一\n紧接着的段落\n\n- 项二\n```\ncode\n```")
    assert "</ul>\n<p>紧接着的段落</p>" in html
    assert (
        '<ul class="ai-list">\n<li>项二</li>\n</ul>\n'
        "<pre><code>code</code></pre>"
    ) in html


def test_markdown_table_renders_with_alignment_and_inline(analyzer):
    md = (
        "| 主机 | 指标 | 使用率 |\n"
        "| :--- | :---: | ---: |\n"
        "| db-master | **CPU** | 91.2% |\n"
        "| `cache-01` | 内存 | 88% |"
    )
    html = analyzer._markdown_to_html(md)
    assert '<div class="md-table-wrap">' in html
    assert '<table class="ai-table"><thead><tr>' in html
    assert "<th>主机</th>" in html
    assert '<th class="md-align-center">指标</th>' in html
    assert '<th class="md-align-right">使用率</th>' in html
    assert "<td>db-master</td>" in html
    assert '<td class="md-align-center"><strong>CPU</strong></td>' in html
    assert '<td class="md-align-right">91.2%</td>' in html
    assert "<td><code>cache-01</code></td>" in html
    assert html.count("<tr>") == 3


def test_markdown_table_without_outer_pipes_and_escaped_cell(analyzer):
    md = (
        "设备 | 状态\n"
        "--- | ---\n"
        "a\\|b | 正常"
    )
    html = analyzer._markdown_to_html(md)
    assert '<table class="ai-table">' in html
    assert "<td>a|b</td>" in html
    assert "<td>正常</td>" in html


def test_paragraph_before_table_and_list_before_table_close_properly(analyzer):
    md = (
        "先说明一下：\n"
        "| 项 | 值 |\n"
        "| --- | --- |\n"
        "| A | 1 |\n\n"
        "- 列表项\n"
        "| 项 | 值 |\n"
        "| --- | --- |\n"
        "| B | 2 |"
    )
    html = analyzer._markdown_to_html(md)
    assert "<p>先说明一下：</p>" in html
    assert "<p>先说明一下： | 项 | 值 |" not in html
    assert "</ul>\n<div class=\"md-table-wrap\">" in html
    assert html.count('<table class="ai-table">') == 2


def test_malformed_table_falls_back_to_paragraph(analyzer):
    md = "| 不是表格 | 缺分隔行 |\n| 普通文本 | x |"
    html = analyzer._markdown_to_html(md)
    assert "<table" not in html
    assert "<p>" in html


def test_table_cell_html_is_escaped_and_table_tags_whitelisted(analyzer):
    html = analyzer._markdown_to_html(
        "| 名称 |\n| --- |\n| <script>alert(1)</script> |\n"
        "<table class=\"evil\" onclick=\"x\"><tr><td>ok</td></tr></table>"
    )
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html
    assert "<script>" not in html
    # 白名单允许 table 标签但丢弃 onclick，仅保留 class
    assert '<table class="evil">' in html
    assert "onclick" not in html


def test_extra_markdown_features(analyzer):
    html = analyzer._markdown_to_html(
        "+ 项一\n+ 项二\n\n"
        "1) 步骤一\n2) 步骤二\n\n"
        "---\n\n"
        "~~删除~~ 与 `a*b*c`"
    )
    assert '<ul class="ai-list">' in html
    assert "<li>项一</li>" in html
    assert '<ol class="ai-list">' in html
    assert "<li>步骤一</li>" in html
    assert "<hr>" in html
    assert "<del>删除</del>" in html
    assert "<code>a*b*c</code>" in html
    assert "<em>" not in html


def test_code_block_escaped(analyzer):
    html = analyzer._markdown_to_html("```\nrm -rf <dir>\n```")
    assert "<pre><code>" in html
    assert "&lt;dir&gt;" in html


def test_empty_input_returns_empty(analyzer):
    assert analyzer._markdown_to_html("") == ""
    assert analyzer._markdown_to_html("   \n  ") == ""


# ── XSS 防护 ─────────────────────────────────────────────────────────
def test_xss_script_escaped(analyzer):
    html = analyzer._markdown_to_html("正常 <script>alert(1)</script> 文本")
    assert "&lt;script&gt;" in html
    assert "<script>" not in html


def test_xss_disallowed_tag_escaped(analyzer):
    html = analyzer._markdown_to_html('<img src=x onerror="alert(1)">')
    assert "<img" not in html
    assert "&lt;img" in html


def test_xss_onclick_attr_stripped_from_allowed_tag(analyzer):
    # 允许标签只保留 class 属性，onclick 等危险属性被丢弃
    html = analyzer._markdown_to_html('<strong onclick="evil()">x</strong>')
    assert "<strong>x</strong>" in html
    assert "onclick" not in html


def test_xss_class_attr_preserved(analyzer):
    # 允许的 class 属性保留，其余属性的标签整体仍安全
    html = analyzer._markdown_to_html('<strong class="hl">x</strong>')
    assert '<strong class="hl">x</strong>' in html


# ── 真实概览结构（贴近 DeepSeek 实际输出） ───────────────────────────
def test_real_world_overview_shape(analyzer):
    md = (
        "本次巡检覆盖 1 台主机（Zabbix server），检查 2 项指标。\n"
        "<strong>数据总结</strong>\n\n"
        "内存使用率持续超过 80%，存在 OOM 风险。\n\n"
        "1. <strong>排查内存占用量</strong>：使用 `top` 定位高内存进程。\n"
        "2. <strong>调整缓存参数</strong>：修改 zabbix_server.conf。\n"
    )
    html = analyzer._markdown_to_html(md)
    assert "<strong>数据总结</strong>" in html
    assert '<ol class="ai-list">' in html
    assert "<code>top</code>" in html
    assert "&lt;strong&gt;" not in html
