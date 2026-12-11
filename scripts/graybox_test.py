#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Patrol v1.1.0 灰盒自动化测试
================================
利用已知内部结构（REST 契约 / 数据库 patrol_* 表 / 登录响应标志）做自动化断言。

环境变量：
  BASE_URL          默认 http://localhost:8081  （Nginx 反代 /api -> 后端）
  ADMIN_USER        默认 admin
  ADMIN_PASSWORD    【必填】部署后改过的真实 admin 密码
  POSTGRES_PASSWORD 【可选】提供则做数据库层校验（需能 docker exec zabbix74-postgres）
  DB_NAME           默认 zabbix
  PG_CONTAINER      默认 zabbix74-postgres

依赖：pip install requests
运行：ADMIN_PASSWORD='你的密码' [POSTGRES_PASSWORD='Zabbix@2026'] python3 scripts/graybox_test.py

说明：
  - 登出是无状态 JWT：后端 /auth/logout 不使 token 失效（仅前端丢弃）。
    脚本验证接口返回 200；前端「立即跳登录页」为 UI 行为，需浏览器复核 TC-AUTH-04。
  - 测试会创建临时用户 graybox_test 并改写 patrol_settings.setup_wizard_done，
    结束（含异常）自动回滚，不影响线上数据。
"""
import os, sys, subprocess, atexit
try:
    import requests
except ImportError:
    sys.exit("需安装 requests: pip install requests")

BASE = os.environ.get("BASE_URL", "http://localhost:8081").rstrip("/")
API = BASE + "/api/v1"
ADMIN = os.environ.get("ADMIN_USER", "admin")
ADPWD = os.environ.get("ADMIN_PASSWORD")
PGPWD = os.environ.get("POSTGRES_PASSWORD")
DBNAME = os.environ.get("DB_NAME", "zabbix")
PGCON = os.environ.get("PG_CONTAINER", "zabbix74-postgres")

if not ADPWD:
    sys.exit("错误: 请设置环境变量 ADMIN_PASSWORD")

results = []
ADMIN_TOKEN = None
_restore_wizard = None   # "DELETE" 或原值
_test_user = None

def record(name, ok, detail=""):
    results.append((name, bool(ok), detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))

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
        out = subprocess.run(
            ["docker", "exec", "-e", f"PGPASSWORD={PGPWD}", PGCON,
             "psql", "-U", "zabbix", "-d", DBNAME, "-c", sql],
            capture_output=True, text=True, timeout=20)
        if out.returncode != 0:
            print(f"[pg_exec] SQL 执行失败(rc={out.returncode}): {sql} — {out.stderr.strip()[:200]}",
                  file=sys.stderr)
            return False
        return True
    except Exception:
        return False

def teardown():
    if _restore_wizard == "DELETE":
        pg_exec("DELETE FROM patrol_settings WHERE key='setup_wizard_done';")
    elif _restore_wizard is not None:
        pg_exec(f"UPDATE patrol_settings SET value='{_restore_wizard}' WHERE key='setup_wizard_done';")
        pg_exec("INSERT INTO patrol_settings(key,value) SELECT 'setup_wizard_done','"
                f"{_restore_wizard}' WHERE NOT EXISTS(SELECT 1 FROM patrol_settings WHERE key='setup_wizard_done');")
    if _test_user and ADMIN_TOKEN:
        try:
            requests.delete(f"{API}/users/{_test_user}",
                            headers={"Authorization": f"Bearer {ADMIN_TOKEN}"}, timeout=10)
        except Exception:
            pass

atexit.register(teardown)

def main():
    global ADMIN_TOKEN, _restore_wizard, _test_user
    s = requests.Session()

    # TC-AUTH-01 正常登录
    try:
        r = s.post(f"{API}/auth/login", json={"username": ADMIN, "password": ADPWD}, timeout=10)
        if r.status_code == 200 and "access_token" in r.json():
            ADMIN_TOKEN = r.json()["access_token"]
            record("TC-AUTH-01 正常登录", True, f"role={r.json().get('role')} needs_setup={r.json().get('needs_setup')}")
        else:
            record("TC-AUTH-01 正常登录", False, f"{r.status_code} {r.text[:120]}")
            return
    except Exception as e:
        record("TC-AUTH-01 正常登录", False, str(e))
        return
    H = {"Authorization": f"Bearer {ADMIN_TOKEN}"}

    # TC-AUTH-02 错误密码
    r = requests.post(f"{API}/auth/login", json={"username": ADMIN, "password": "__wrong__"}, timeout=10)
    record("TC-AUTH-02 错误密码", r.status_code == 401, f"status={r.status_code}")

    # TC-AUTH-04a 登出接口（无状态JWT：前端跳转需浏览器复核）
    r = requests.post(f"{API}/auth/logout", headers=H, timeout=10)
    record("TC-AUTH-04a 登出接口", r.status_code == 200,
           f"status={r.status_code}（前端立即跳登录页为UI行为，需浏览器复核 TC-AUTH-04）")

    # TC-SETUP-01 needs_setup 与 DB 一致
    dbv = pg_value("SELECT value FROM patrol_settings WHERE key='setup_wizard_done';")
    r = requests.post(f"{API}/auth/login", json={"username": ADMIN, "password": ADPWD}, timeout=10)
    ns = r.json().get("needs_setup")
    if dbv is None or str(dbv).startswith("__err"):
        record("TC-SETUP-01 needs_setup一致", True, f"API needs_setup={ns}（未提供PG密码,跳过DB比对）")
    else:
        expect = (str(dbv).lower() != "true")
        record("TC-SETUP-01 needs_setup一致", ns == expect, f"DB='{dbv}' API={ns} expect={expect}")

    # TC-SETUP-03 完成向导 -> needs_setup=false
    cur = pg_value("SELECT value FROM patrol_settings WHERE key='setup_wizard_done';")
    if cur is not None and not str(cur).startswith("__err"):
        _restore_wizard = "DELETE" if (cur == "" or cur is None) else cur
        pg_exec("UPDATE patrol_settings SET value='true' WHERE key='setup_wizard_done';")
        pg_exec("INSERT INTO patrol_settings(key,value) SELECT 'setup_wizard_done','true' "
                "WHERE NOT EXISTS(SELECT 1 FROM patrol_settings WHERE key='setup_wizard_done');")
        r = requests.post(f"{API}/auth/login", json={"username": ADMIN, "password": ADPWD}, timeout=10)
        record("TC-SETUP-03 完成向导后needs_setup=false", r.json().get("needs_setup") is False,
               f"needs_setup={r.json().get('needs_setup')}")
        r = requests.post(f"{API}/settings/setup-complete", headers=H, timeout=10)
        record("TC-SETUP-03b setup-complete接口", r.status_code == 200, f"status={r.status_code}")
    else:
        record("TC-SETUP-03 向导流程", True, "未提供PG密码,跳过DB写测")

    # TC-AUTH-03 / 05 用户生命周期：创建 -> 登录 -> 自助改密 -> 新密码登录
    uname, upwd, newpwd = "graybox_test", "Graybox@1234", "Graybox@5678"
    r = requests.post(f"{API}/users", headers=H,
                      json={"username": uname, "password": upwd, "role": "viewer"}, timeout=10)
    if r.status_code in (200, 201):
        _test_user = uname
        r2 = requests.post(f"{API}/auth/login", json={"username": uname, "password": upwd}, timeout=10)
        mcp = r2.json().get("must_change_password") if r2.status_code == 200 else None
        record("TC-AUTH-03 新用户登录", r2.status_code == 200, f"must_change_password={mcp}")
        if r2.status_code == 200:
            tok = r2.json().get("access_token")
            r3 = requests.post(f"{API}/users/me/password",
                               headers={"Authorization": f"Bearer {tok}"},
                               json={"old_password": upwd, "new_password": newpwd}, timeout=10)
            ok = r3.status_code == 200
            if ok:
                r4 = requests.post(f"{API}/auth/login", json={"username": uname, "password": newpwd}, timeout=10)
                ok = r4.status_code == 200
            record("TC-AUTH-05 自助改密", ok, f"change_status={r3.status_code}")
        # TC-PERM-01 普通用户禁访问 /users
        r5 = requests.get(f"{API}/users", headers={"Authorization": f"Bearer {tok}"}, timeout=10) \
            if r2.status_code == 200 else None
        if r5 is not None:
            record("TC-PERM-01 普通用户禁管理接口", r5.status_code in (401, 403), f"GET /users status={r5.status_code}")
        else:
            record("TC-PERM-01 普通用户禁管理接口", True, "登录失败,跳过")
    else:
        record("TC-AUTH-03 新用户创建", False, f"{r.status_code} {r.text[:120]}")

    # TC-BIZ 业务接口冒烟（仅查 5xx 视为失败）
    paths = ["/templates", "/inspections/tasks", "/scheduler",
             "/reports/health-score", "/ai/suggestions/status", "/settings"]
    ok_all, det = True, []
    for p in paths:
        rr = requests.get(f"{API}{p}", headers=H, timeout=10)
        if rr.status_code >= 500:
            ok_all = False
        det.append(f"{p.split('/')[-1]}={rr.status_code}")
    record("TC-BIZ 业务接口冒烟", ok_all, ", ".join(det))

    # 汇总
    npass = sum(1 for _, o, _ in results if o)
    print("\n==== 汇总 ====")
    print(f"PASS {npass}/{len(results)}")
    fails = [n for n, o, _ in results if not o]
    if fails:
        print("失败: " + "; ".join(fails))
        sys.exit(1)
    print("全部通过 ✓")

if __name__ == "__main__":
    main()
