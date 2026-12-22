# -*- coding: utf-8 -*-
"""
Patrol v1.1.0 黑盒冒烟测试 —— L4 纯黑盒层 (pytest + requests)
=============================================================
最外层「纯黑盒」冒烟：只断言对外 URL 的可见行为，**绝不直接访问数据库**，
也不依赖任何内部实现细节（不读 patrol_* 表、不改写任何配置）。
适合从公网 / 反向代理 / 外部监控节点直接探活。

与 L2/L3 的区别：
  - L2 接口层：会做 DB 落库校验（docker exec psql）
  - L3 前端层：会驱动无头浏览器、并切换 needs_setup 状态
  - L4 本文件：纯 HTTP 探活，只读 + 登录/登出（无状态 JWT，无副作用）

环境变量：
  BASE_URL        默认 http://localhost:8081  （可设为公网/反代地址）
  ADMIN_USER      默认 admin
  ADMIN_PASSWORD  【必填】仅用于登录拿 token 做探活
  BB_BROWSER      设 1 则额外用 Playwright 做一次真实用户登录冒烟（可选）

生成 JUnit 报告：
  pytest tests/test_blackbox_smoke.py --junitxml=blackbox-report.xml -v
"""
import os
import requests
import pytest

BASE = os.environ.get("BASE_URL", "http://localhost:8081").rstrip("/")
API = BASE + "/api/v1"
ADMIN = os.environ.get("ADMIN_USER", "admin")
ADPWD = os.environ.get("ADMIN_PASSWORD")
BB_BROWSER = os.environ.get("BB_BROWSER") == "1"

pytestmark = pytest.mark.skipif(not ADPWD, reason="请设置环境变量 ADMIN_PASSWORD")


def _login(username=ADMIN, password=ADPWD):
    r = requests.post(f"{API}/auth/login", json={"username": username, "password": password}, timeout=10)
    return r


def _token():
    r = _login()
    if r.status_code != 200:
        return None
    return r.json().get("access_token")


# ─── 前端（对外页面）可达性 ─────────────────────────────────
def test_frontend_root_reachable():
    """根路径应可访问，并重定向到登录页或自身返回 200（不 5xx）。"""
    r = requests.get(BASE + "/", allow_redirects=True, timeout=10)
    assert r.status_code < 500, f"GET / -> {r.status_code}"


def test_login_page_served():
    """登录页必须正常返回 200，且返回的是前端 SPA 外壳（黑盒：只查静态 HTML）。

    注意：本项目前端是 Vue SPA，/login 的静态 HTML 仅是挂载点
    （<div id="app">），表单由 JS 渲染，故不能断言「账号」等运行时文本。
    """
    r = requests.get(BASE + "/login", timeout=10)
    assert r.status_code == 200, f"GET /login -> {r.status_code}"
    assert '<div id="app">' in r.text, "登录页未返回前端 SPA 外壳"


# ─── 认证（对外接口，纯状态码） ─────────────────────────────
def test_api_login_ok():
    """正确凭证登录应返回 200 且携带 access_token。"""
    r = _login()
    assert r.status_code == 200, r.text
    assert "access_token" in r.json()


def test_api_login_wrong():
    """错误密码应被拒绝（401）。"""
    r = requests.post(f"{API}/auth/login", json={"username": ADMIN, "password": "__wrong__"}, timeout=10)
    assert r.status_code == 401


def test_protected_rejected_without_token():
    """未带 token 访问受保护接口应被拒（401/403），黑盒安全冒烟。"""
    r = requests.get(f"{API}/templates", timeout=10)
    assert r.status_code in (401, 403), f"无 token 访问 /templates -> {r.status_code}"


def test_logout_ok():
    """登出应返回 200（无状态 JWT，无需校验会话失效）。"""
    tok = _token()
    if not tok:
        pytest.skip("登录失败，无法探活登出")
    r = requests.post(f"{API}/auth/logout", headers={"Authorization": f"Bearer {tok}"}, timeout=10)
    assert r.status_code == 200


# ─── 核心接口冒烟（登录后非 5xx） ──────────────────────────
def test_core_endpoints_no_5xx():
    """登录后核心只读接口均不应 5xx（纯状态码，无 DB 比对）。"""
    tok = _token()
    if not tok:
        pytest.skip("登录失败，无法探活核心接口")
    paths = [
        "/templates", "/templates/host-groups",
        "/inspections/tasks", "/inspections/tasks/by-range?start=2026-01-01&end=2026-12-31",
        "/scheduler", "/settings", "/settings/ai-status",
        "/settings/zabbix-info", "/settings/login-logs",
        "/reports/health-score", "/reports/recent-issues",
        "/reports/zabbix-problems", "/reports/zabbix-problem-groups",
        "/digests",
    ]
    hdr = {"Authorization": f"Bearer {tok}"}
    for p in paths:
        r = requests.get(f"{API}{p}", headers=hdr, timeout=15)
        assert r.status_code < 500, f"{p} -> {r.status_code}"
    # 单任务汇总接口需要真实 task_id：取最新任务动态验证，避免硬编码失效。
    r_tasks = requests.get(f"{API}/inspections/tasks", headers=hdr, timeout=15)
    if r_tasks.status_code == 200:
        data = r_tasks.json()
        items = data if isinstance(data, list) else data.get("items", [])
        if items:
            task_id = items[0]["id"]
            r = requests.get(f"{API}/inspections/tasks/{task_id}/summary", headers=hdr, timeout=15)
            assert r.status_code < 500, f"/inspections/tasks/{task_id}/summary -> {r.status_code}"


def test_static_assets_reachable():
    """前端静态资源（favicon / 入口 JS）应可访问，非 5xx。

    入口 JS 路径从登录页 HTML 中提取（不硬编码构建哈希，避免随前端重建失效）。
    """
    import re
    r0 = requests.get(BASE + "/login", timeout=10)
    assert r0.status_code == 200
    js = re.search(r'src="(/assets/[^"]+\.js)"', r0.text)
    assets = ["/favicon.svg"]
    if js:
        assets.append(js.group(1))
    for p in assets:
        r = requests.get(BASE + p, allow_redirects=True, timeout=10)
        assert r.status_code < 500, f"GET {p} -> {r.status_code}"


# ─── 可选：真实用户视角的浏览器登录冒烟 ────────────────────
@pytest.mark.skipif(not BB_BROWSER, reason="设 BB_BROWSER=1 开启浏览器登录冒烟")
def test_browser_login_smoke():
    """用真实无头浏览器走一遍「打开登录页→输入→登录→进入业务页」。"""
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True, args=["--no-sandbox"])
        pg = b.new_page()
        pg.goto(f"{BASE}/login", timeout=15000)
        assert pg.is_visible('input[placeholder="账号"]')
        pg.fill('input[placeholder="账号"]', ADMIN)
        pg.fill('input[placeholder="密码"]', ADPWD)
        pg.click('button:has-text("登 录")')
        pg.wait_for_url(lambda u: "/login" not in u, timeout=15000)
        assert "/login" not in pg.url
        b.close()
