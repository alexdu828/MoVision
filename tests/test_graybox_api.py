# -*- coding: utf-8 -*-
"""
Patrol v1.1.0 灰盒自动化测试 —— API 层 (pytest)
================================================
利用已知内部结构（REST 契约 / patrol_* 表 / 登录响应标志）做自动化断言。
生成 JUnit 报告： pytest tests/test_graybox_api.py --junitxml=report-api.xml -v

环境变量：
  BASE_URL          默认 http://localhost:8081
  ADMIN_USER        默认 admin
  ADMIN_PASSWORD    【必填】
  POSTGRES_PASSWORD 【可选】提供则做数据库层校验（docker exec zabbix74-postgres）
  DB_NAME           默认 zabbix
  PG_CONTAINER      默认 zabbix74-postgres

说明：登出是无状态 JWT，后端不失效 token；本文件验证 /auth/logout=200，
      前端「立即跳登录页」由 tests/test_graybox_ui.py 用无头浏览器验证。
"""
import os
import subprocess
import time
import requests
import pytest

BASE = os.environ.get("BASE_URL", "http://localhost:8081").rstrip("/")
API = BASE + "/api/v1"
ADMIN = os.environ.get("ADMIN_USER", "admin")
ADPWD = os.environ.get("ADMIN_PASSWORD")
PGPWD = os.environ.get("POSTGRES_PASSWORD")
DBNAME = os.environ.get("DB_NAME", "zabbix")
PGCON = os.environ.get("PG_CONTAINER", "zabbix74-postgres")

pytestmark = pytest.mark.skipif(not ADPWD, reason="请设置环境变量 ADMIN_PASSWORD")


def pg_value(sql):
    if not PGPWD:
        return None
    try:
        out = subprocess.run(
            ["docker", "exec", "-e", f"PGPASSWORD={PGPWD}", PGCON,
             "psql", "-U", "zabbix", "-d", DBNAME, "-tAc", sql],
            capture_output=True, text=True, timeout=20)
        return out.stdout.strip()
    except Exception as e:
        return f"__err__{e}"


def pg_exec(sql):
    if not PGPWD:
        return False
    try:
        subprocess.run(
            ["docker", "exec", "-e", f"PGPASSWORD={PGPWD}", PGCON,
             "psql", "-U", "zabbix", "-d", DBNAME, "-c", sql],
            capture_output=True, text=True, timeout=20)
        return True
    except Exception:
        return False


def get_real_group_id(token):
    """从真实 Zabbix 取一个可用主机组 id（模板 CRUD/巡检需要）。"""
    r = requests.get(f"{API}/templates/host-groups",
                     headers={"Authorization": f"Bearer {token}"}, timeout=15)
    if r.status_code != 200:
        return None
    data = r.json()
    if isinstance(data, dict):
        data = data.get("data") or data.get("items") or []
    if data:
        return int(data[0]["groupid"])
    return None


def _extract_id(r):
    """兼容 list[dict]、ResponseModel({data:{id}}) 与直出 {id} 三种返回形态。"""
    j = r.json()
    if isinstance(j, list):
        return j[0].get("id") if j and isinstance(j[0], dict) else None
    if isinstance(j.get("data"), dict) and "id" in j["data"]:
        return j["data"]["id"]
    return j.get("id")


def _as_list(r):
    """把列表型/分页型响应统一成 Python list。"""
    if r.status_code != 200:
        return []
    j = r.json()
    if isinstance(j, list):
        return j
    if isinstance(j, dict):
        if isinstance(j.get("data"), list):
            return j["data"]
        if isinstance(j.get("data"), dict) and isinstance(j["data"].get("items"), list):
            return j["data"]["items"]
        if isinstance(j.get("items"), list):
            return j["items"]
    return []


@pytest.fixture(scope="session")
def admin_token():
    r = requests.post(f"{API}/auth/login", json={"username": ADMIN, "password": ADPWD}, timeout=10)
    assert r.status_code == 200 and "access_token" in r.json(), r.text
    return r.json()["access_token"]


@pytest.fixture(scope="session", autouse=True)
def wizard_backup_restore(admin_token):
    cur = pg_value("SELECT value FROM patrol_settings WHERE key='setup_wizard_done';")
    backup = "DELETE" if (cur in (None, "")) else cur
    yield
    if backup == "DELETE":
        pg_exec("DELETE FROM patrol_settings WHERE key='setup_wizard_done';")
    else:
        pg_exec(f"UPDATE patrol_settings SET value='{backup}' WHERE key='setup_wizard_done';")
        pg_exec(f"INSERT INTO patrol_settings(key,value) SELECT 'setup_wizard_done','{backup}' "
                "WHERE NOT EXISTS(SELECT 1 FROM patrol_settings WHERE key='setup_wizard_done');")


@pytest.fixture
def test_user(admin_token):
    uname, upwd, newpwd = "graybox_test", "Graybox@1234", "Graybox@5678"
    # 幂等：先清理可能残留的同名测试用户，避免 “用户名已存在”
    requests.delete(f"{API}/auth/users/{uname}", headers={"Authorization": f"Bearer {admin_token}"}, timeout=10)
    r = requests.post(f"{API}/auth/users", headers={"Authorization": f"Bearer {admin_token}"},
                      json={"username": uname, "password": upwd, "role": "viewer"}, timeout=10)
    assert r.status_code in (200, 201), r.text
    yield {"username": uname, "password": upwd, "new_password": newpwd}
    requests.delete(f"{API}/auth/users/{uname}", headers={"Authorization": f"Bearer {admin_token}"}, timeout=10)


def test_login_ok(admin_token):
    assert admin_token


def test_login_wrong():
    r = requests.post(f"{API}/auth/login", json={"username": ADMIN, "password": "__wrong__"}, timeout=10)
    assert r.status_code == 401


def test_logout(admin_token):
    r = requests.post(f"{API}/auth/logout", headers={"Authorization": f"Bearer {admin_token}"}, timeout=10)
    assert r.status_code == 200


def test_needs_setup_consistency(admin_token):
    dbv = pg_value("SELECT value FROM patrol_settings WHERE key='setup_wizard_done';")
    r = requests.post(f"{API}/auth/login", json={"username": ADMIN, "password": ADPWD}, timeout=10)
    ns = r.json().get("needs_setup")
    if dbv is None or str(dbv).startswith("__err"):
        pytest.skip("未提供 POSTGRES_PASSWORD，跳过 DB 比对")
    expect = (str(dbv).lower() != "true")
    assert ns == expect, f"DB='{dbv}' API={ns}"


def test_setup_wizard_flow(admin_token):
    cur = pg_value("SELECT value FROM patrol_settings WHERE key='setup_wizard_done';")
    if cur is None or str(cur).startswith("__err"):
        pytest.skip("未提供 POSTGRES_PASSWORD")
    pg_exec("UPDATE patrol_settings SET value='true' WHERE key='setup_wizard_done';")
    pg_exec("INSERT INTO patrol_settings(key,value) SELECT 'setup_wizard_done','true' "
            "WHERE NOT EXISTS(SELECT 1 FROM patrol_settings WHERE key='setup_wizard_done');")
    r = requests.post(f"{API}/auth/login", json={"username": ADMIN, "password": ADPWD}, timeout=10)
    assert r.json().get("needs_setup") is False
    r = requests.post(f"{API}/settings/setup-complete", headers={"Authorization": f"Bearer {admin_token}"}, timeout=10)
    assert r.status_code == 200


def test_user_lifecycle(test_user):
    uname, upwd, newpwd = test_user["username"], test_user["password"], test_user["new_password"]
    r = requests.post(f"{API}/auth/login", json={"username": uname, "password": upwd}, timeout=10)
    assert r.status_code == 200
    tok = r.json().get("access_token")
    r = requests.post(f"{API}/auth/users/me/password", headers={"Authorization": f"Bearer {tok}"},
                      json={"old_password": upwd, "new_password": newpwd}, timeout=10)
    assert r.status_code == 200
    r = requests.post(f"{API}/auth/login", json={"username": uname, "password": newpwd}, timeout=10)
    assert r.status_code == 200


def test_permission(test_user):
    uname, upwd = test_user["username"], test_user["password"]
    r = requests.post(f"{API}/auth/login", json={"username": uname, "password": upwd}, timeout=10)
    assert r.status_code == 200
    tok = r.json().get("access_token")
    r = requests.get(f"{API}/auth/users", headers={"Authorization": f"Bearer {tok}"}, timeout=10)
    assert r.status_code in (401, 403)


def test_business_smoke(admin_token):
    paths = ["/templates", "/inspections/tasks", "/scheduler",
             "/reports/health-score", "/ai/suggestions/status", "/settings"]
    for p in paths:
        r = requests.get(f"{API}{p}", headers={"Authorization": f"Bearer {admin_token}"}, timeout=10)
        assert r.status_code < 500, f"{p} -> {r.status_code}"


# ─── 模板 (templates) ─────────────────────────────────────────
@pytest.fixture
def test_template(admin_token):
    gid = get_real_group_id(admin_token)
    if gid is None:
        pytest.skip("无可用 Zabbix 主机组，跳过模板 CRUD")
    body = {
        "name": f"graybox_tpl_{int(time.time())}",
        "description": "灰盒测试模板",
        "host_group_ids": [gid],
        "host_ids": [],
        "checks": [{"type": "cpu_usage", "name": "CPU使用率",
                    "item_key": "system.cpu.util", "enabled": True}],
        "enabled": True,
    }
    r = requests.post(f"{API}/templates", headers={"Authorization": f"Bearer {admin_token}"},
                      json=body, timeout=15)
    assert r.status_code in (200, 201), r.text
    tid = _extract_id(r)
    assert tid, r.text
    yield tid
    requests.delete(f"{API}/templates/{tid}", headers={"Authorization": f"Bearer {admin_token}"}, timeout=15)


def test_templates_crud(admin_token, test_template):
    tid = test_template
    r = requests.get(f"{API}/templates/{tid}", headers={"Authorization": f"Bearer {admin_token}"}, timeout=10)
    assert r.status_code == 200
    r = requests.put(f"{API}/templates/{tid}", headers={"Authorization": f"Bearer {admin_token}"},
                     json={"name": f"graybox_tpl_upd_{int(time.time())}", "enabled": False}, timeout=10)
    assert r.status_code == 200
    r = requests.get(f"{API}/templates", headers={"Authorization": f"Bearer {admin_token}"}, timeout=10)
    assert r.status_code == 200


# ─── 巡检执行 (inspections) ──────────────────────────────────
def test_inspections_read(admin_token):
    for p in ["/inspections/tasks",
              "/inspections/by-range?start=2026-01-01&end=2026-12-31",
              "/inspections/summary"]:
        r = requests.get(f"{API}{p}", headers={"Authorization": f"Bearer {admin_token}"}, timeout=15)
        assert r.status_code != 500, f"{p} -> {r.status_code}"


def test_inspection_run(admin_token):
    if os.environ.get("RUN_INSPECTION") != "1":
        pytest.skip("默认不触发真实巡检（设 RUN_INSPECTION=1 开启，会触达 Zabbix 与可选通知）")
    r = requests.get(f"{API}/templates", headers={"Authorization": f"Bearer {admin_token}"}, timeout=10)
    items = _as_list(r)
    if not items:
        pytest.skip("无可用模板，跳过真实巡检")
    tid = items[0]["id"]
    r = requests.post(f"{API}/inspections/run/{tid}", headers={"Authorization": f"Bearer {admin_token}"}, timeout=60)
    assert r.status_code == 200
    task_id = (r.json().get("data") or {}).get("task_id") or r.json().get("task_id")
    if task_id:
        requests.delete(f"{API}/reports/task/{task_id}", headers={"Authorization": f"Bearer {admin_token}"}, timeout=10)


# ─── 调度任务 (scheduler) ────────────────────────────────────
@pytest.fixture
def test_schedule(admin_token, test_template):
    body = {"name": f"graybox_sch_{int(time.time())}", "template_id": test_template,
            "schedule_type": "cron", "cron_expression": "0 8 * * *", "enabled": True}
    r = requests.post(f"{API}/scheduler", headers={"Authorization": f"Bearer {admin_token}"},
                      json=body, timeout=15)
    assert r.status_code in (200, 201), r.text
    sid = _extract_id(r)
    assert sid, r.text
    yield sid
    requests.delete(f"{API}/scheduler/{sid}", headers={"Authorization": f"Bearer {admin_token}"}, timeout=15)


def test_scheduler_crud(admin_token, test_schedule):
    sid = test_schedule
    r = requests.get(f"{API}/scheduler", headers={"Authorization": f"Bearer {admin_token}"}, timeout=10)
    assert r.status_code == 200
    r = requests.get(f"{API}/scheduler/{sid}", headers={"Authorization": f"Bearer {admin_token}"}, timeout=10)
    assert r.status_code == 200
    r = requests.put(f"{API}/scheduler/{sid}", headers={"Authorization": f"Bearer {admin_token}"},
                     json={"cron_expression": "0 9 * * *", "enabled": False}, timeout=10)
    assert r.status_code == 200


# ─── 设置 (settings) ────────────────────────────────────────
def test_settings_flow(admin_token):
    for p in ["/settings", "/settings/ai-status", "/settings/zabbix-info", "/settings/login-logs"]:
        r = requests.get(f"{API}{p}", headers={"Authorization": f"Bearer {admin_token}"}, timeout=10)
        assert r.status_code == 200, f"{p} -> {r.status_code}"


def test_noise_rules(admin_token):
    KEY = "zabbix_noise_rules"
    cur = pg_value(f"SELECT value FROM patrol_settings WHERE key='{KEY}';")
    backup = "DELETE" if (cur in (None, "")) else cur
    try:
        r = requests.put(f"{API}/settings/noise-rules", headers={"Authorization": f"Bearer {admin_token}"},
                         json={"rules": ["灰度测试忽略项"]}, timeout=10)
        assert r.status_code == 200
        db = pg_value(f"SELECT value FROM patrol_settings WHERE key='{KEY}';")
        assert db and "灰度测试忽略项" in db
    finally:
        if backup == "DELETE":
            pg_exec(f"DELETE FROM patrol_settings WHERE key='{KEY}';")
        else:
            pg_exec(f"UPDATE patrol_settings SET value='{backup}' WHERE key='{KEY}';")
            pg_exec(f"INSERT INTO patrol_settings(key,value) SELECT '{KEY}','{backup}' "
                    f"WHERE NOT EXISTS(SELECT 1 FROM patrol_settings WHERE key='{KEY}');")


def test_update_settings(admin_token):
    cur = pg_value("SELECT value FROM patrol_settings WHERE key='dashboard_title';")
    backup = "DELETE" if (cur in (None, "")) else cur
    try:
        r = requests.put(f"{API}/settings", headers={"Authorization": f"Bearer {admin_token}"},
                         json={"dashboard_title": "灰盒测试标题"}, timeout=10)
        assert r.status_code == 200
        db = pg_value("SELECT value FROM patrol_settings WHERE key='dashboard_title';")
        assert db == "灰盒测试标题"
    finally:
        if backup == "DELETE":
            pg_exec("DELETE FROM patrol_settings WHERE key='dashboard_title';")
        else:
            pg_exec(f"UPDATE patrol_settings SET value='{backup}' WHERE key='dashboard_title';")
            pg_exec(f"INSERT INTO patrol_settings(key,value) SELECT 'dashboard_title','{backup}' "
                    "WHERE NOT EXISTS(SELECT 1 FROM patrol_settings WHERE key='dashboard_title');")


def test_connectivity_tests(admin_token):
    cases = [
        ("/settings/test-zabbix", {"zabbix_server": "", "zabbix_user": "", "zabbix_password": "",
                                   "zabbix_port": 10051, "zabbix_api_url": ""}),
        ("/settings/test-smtp", {"smtp_host": "", "smtp_port": 25, "smtp_user": "", "smtp_password": "", "smtp_tls": False}),
        ("/settings/test-ai", {"ai_provider": "", "ai_api_key": "", "ai_base_url": "", "ai_model": ""}),
    ]
    for ep, body in cases:
        r = requests.post(f"{API}{ep}", headers={"Authorization": f"Bearer {admin_token}"}, json=body, timeout=15)
        assert r.status_code != 500, f"{ep} -> {r.status_code}"


# ─── 报告 (reports) ──────────────────────────────────────────
def test_reports_read(admin_token):
    for p in ["/reports/health-score", "/reports/recent-issues",
              "/reports/zabbix-problems", "/reports/zabbix-problem-groups"]:
        r = requests.get(f"{API}{p}", headers={"Authorization": f"Bearer {admin_token}"}, timeout=15)
        assert r.status_code != 500, f"{p} -> {r.status_code}"


def test_generate_suggestions_contract(admin_token):
    r = requests.post(f"{API}/reports/generate-suggestions", headers={"Authorization": f"Bearer {admin_token}"},
                      json={"result_ids": []}, timeout=15)
    assert r.status_code == 400, r.text  # 空结果列表应被校验拒绝


def test_export_report(admin_token):
    r = requests.get(f"{API}/inspections/tasks?page=1&page_size=1",
                     headers={"Authorization": f"Bearer {admin_token}"}, timeout=10)
    items = _as_list(r)
    if not items:
        pytest.skip("无巡检任务记录，跳过导出测试")
    tid = items[0]["id"]
    for fmt in ("html", "json"):
        r = requests.get(f"{API}/reports/export/{tid}?format={fmt}",
                         headers={"Authorization": f"Bearer {admin_token}"}, timeout=15)
        assert r.status_code != 500, f"export {fmt} -> {r.status_code}"


def test_ai_analyze_contract(admin_token):
    # 真实 LLM 调用耗时可达 ai_timeout(60s)，客户端超时需放宽，避免误判 ReadTimeout
    r = requests.post(f"{API}/reports/zabbix-problems/ai-analyze", headers={"Authorization": f"Bearer {admin_token}"},
                      json={"eventid": "1", "name": "测试", "severity_label": "High"}, timeout=70)
    assert r.status_code in (200, 400, 502), r.text


# ─── 周期报告 (periodic_reports) ─────────────────────────────
@pytest.fixture
def test_periodic_config(admin_token):
    body = {"name": f"graybox_pr_{int(time.time())}", "period": "weekly",
            "cron_expression": "0 7 * * 1", "enabled": True, "notify_method": ""}
    r = requests.post(f"{API}/periodic-reports/configs", headers={"Authorization": f"Bearer {admin_token}"},
                      json=body, timeout=15)
    assert r.status_code in (200, 201), r.text
    cid = _extract_id(r)
    assert cid, r.text
    yield cid
    requests.delete(f"{API}/periodic-reports/configs/{cid}", headers={"Authorization": f"Bearer {admin_token}"}, timeout=15)


def test_periodic_reports(admin_token, test_periodic_config):
    cid = test_periodic_config
    r = requests.get(f"{API}/periodic-reports/configs", headers={"Authorization": f"Bearer {admin_token}"}, timeout=10)
    assert r.status_code == 200
    r = requests.put(f"{API}/periodic-reports/configs/{cid}", headers={"Authorization": f"Bearer {admin_token}"},
                     json={"enabled": False}, timeout=10)
    assert r.status_code == 200
    # 手动生成（聚合真实数据，只读，不发送；未配置通知目标则不外发）
    r = requests.post(f"{API}/periodic-reports/generate/{cid}", headers={"Authorization": f"Bearer {admin_token}"},
                     json={}, timeout=30)
    assert r.status_code != 500
    r = requests.get(f"{API}/periodic-reports/tasks", headers={"Authorization": f"Bearer {admin_token}"}, timeout=10)
    assert r.status_code == 200


# ─── AI 状态 ─────────────────────────────────────────────────
def test_ai_status(admin_token):
    r = requests.get(f"{API}/ai/suggestions/status", headers={"Authorization": f"Bearer {admin_token}"}, timeout=10)
    assert r.status_code == 200
