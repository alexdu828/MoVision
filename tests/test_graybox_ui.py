# -*- coding: utf-8 -*-
"""
Patrol v1.1.0 灰盒自动化测试 —— UI 层 (Playwright 无头浏览器)
=============================================================
真正驱动浏览器，验证前端路由行为（API 层无法覆盖的部分）：
  - 退出登录后立即跳回登录页（v1.1.0 修复点 TC-AUTH-04）
  - needs_setup=true 时登录后重定向到配置向导（TC-SETUP-02）

前置：
  pip install playwright && playwright install chromium
  （Linux 服务器需系统依赖：playwright install-deps 或自行安装 libnss3 等）
环境变量：
  BASE_URL          默认 http://localhost:8081
  ADMIN_USER        默认 admin
  ADMIN_PASSWORD    【必填】
  POSTGRES_PASSWORD 【向导用例需要】用于切换 setup_wizard_done
  DB_NAME / PG_CONTAINER 同 API 测试

说明：无头浏览器需能访问 BASE_URL 指向的前端（建议在部署机 120 本地运行）。
"""
import os
import subprocess
import requests
import pytest
from playwright.sync_api import sync_playwright

BASE = os.environ.get("BASE_URL", "http://localhost:8081").rstrip("/")
API = BASE + "/api/v1"
ADMIN = os.environ.get("ADMIN_USER", "admin")
ADPWD = os.environ.get("ADMIN_PASSWORD")
PGPWD = os.environ.get("POSTGRES_PASSWORD")
DBNAME = os.environ.get("DB_NAME", "zabbix")
PGCON = os.environ.get("PG_CONTAINER", "zabbix74-postgres")

pytestmark = pytest.mark.skipif(not ADPWD, reason="需设置环境变量 ADMIN_PASSWORD")


def _admin_token():
    r = requests.post(f"{API}/auth/login", json={"username": ADMIN, "password": ADPWD}, timeout=10)
    return r.json()["access_token"] if r.status_code == 200 else None


def _pg_exec(sql):
    if not PGPWD:
        return False
    try:
        subprocess.run(["docker", "exec", "-e", f"PGPASSWORD={PGPWD}", PGCON,
                        "psql", "-U", "zabbix", "-d", DBNAME, "-c", sql],
                       capture_output=True, text=True, timeout=20)
        return True
    except Exception:
        return False


def _ui_login(pg, username, password):
    pg.goto(f"{BASE}/login")
    pg.fill('input[placeholder="账号"]', username)
    pg.fill('input[placeholder="密码"]', password)
    pg.click('button:has-text("登 录")')
    pg.wait_for_url(lambda u: "/login" not in u, timeout=15000)


def test_logout_redirects_to_login():
    """退出登录后应立即回到登录页（v1.1.0 修复：await logout 后再跳转）。"""
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True, args=["--no-sandbox"])
        pg = b.new_page()
        _ui_login(pg, ADMIN, ADPWD)
        assert any(x in pg.url for x in ("/dashboard", "/setup-wizard", "/change-password")), pg.url
        # 打开用户下拉菜单并点击「退出登录」
        pg.click(".user-info", timeout=10000)
        pg.wait_for_selector("text=退出登录", timeout=5000)
        pg.click("text=退出登录", timeout=10000)
        # 关键断言：URL 回到登录页，且登录表单再次出现
        pg.wait_for_url(lambda u: "/login" in u, timeout=10000)
        assert "/login" in pg.url
        assert pg.is_visible('input[placeholder="账号"]')
        b.close()


def test_wizard_redirect_when_needs_setup():
    """needs_setup=true 时，登录后必须重定向到 /setup-wizard，不能直接进业务页。"""
    if not PGPWD:
        pytest.skip("未提供 POSTGRES_PASSWORD，无法切换向导状态")
    tok = _admin_token()
    if not tok:
        pytest.skip("admin 登录失败，无法准备向导状态")

    # 置 needs_setup=true
    _pg_exec("UPDATE patrol_settings SET value='false' WHERE key='setup_wizard_done';")
    _pg_exec("INSERT INTO patrol_settings(key,value) SELECT 'setup_wizard_done','false' "
             "WHERE NOT EXISTS(SELECT 1 FROM patrol_settings WHERE key='setup_wizard_done');")
    try:
        with sync_playwright() as p:
            b = p.chromium.launch(headless=True, args=["--no-sandbox"])
            pg = b.new_page()
            _ui_login(pg, ADMIN, ADPWD)
            pg.wait_for_url(lambda u: "/setup-wizard" in u, timeout=15000)
            assert "/setup-wizard" in pg.url
            b.close()
    finally:
        # 恢复 needs_setup=false
        _pg_exec("UPDATE patrol_settings SET value='true' WHERE key='setup_wizard_done';")


def test_pages_accessible_after_login():
    """登录后各业务页面均可访问并渲染（黑盒：只断言可见行为）。"""
    pages = ["/dashboard", "/templates", "/reports", "/schedules", "/users", "/settings"]
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True, args=["--no-sandbox"])
        pg = b.new_page()
        _ui_login(pg, ADMIN, ADPWD)
        for path in pages:
            pg.goto(f"{BASE}{path}", timeout=15000)
            pg.wait_for_load_state("networkidle", timeout=10000)
            assert pg.url.rstrip("/").endswith(path), f"{path} -> {pg.url}"
            # 页面已渲染出内容（非空白/未挂载）
            assert len(pg.locator("body").inner_text()) > 20, f"{path} 未渲染内容"
        b.close()
