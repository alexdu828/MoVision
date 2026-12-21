# 部署后黑盒 / 灰盒测试

本目录只存放针对**已部署实例**的外部测试；不需要启动实例的后端单元/集成测试统一放在 `backend/tests/`。

| 文件 | 层次 | 依赖 |
|------|------|------|
| `test_blackbox_smoke.py` | 纯 HTTP 探活、登录/登出、核心接口非 5xx | 可访问的部署实例、`ADMIN_PASSWORD` |
| `test_graybox_api.py` | 通过 HTTP + `docker exec psql` 校验落库与配置 | 部署实例、Docker 环境、`ADMIN_PASSWORD` |
| `test_graybox_ui.py` | Playwright 驱动真实页面登录与关键交互 | 部署实例、Playwright 浏览器、`ADMIN_PASSWORD` |

未设置 `ADMIN_PASSWORD` 时这些用例会整体 skip。

## 运行

```bash
pip install -r tests/requirements.txt

# 默认服务地址 http://localhost:8081
BASE_URL=http://10.0.0.10:8081 ADMIN_PASSWORD='<admin password>' \
  pytest tests/test_blackbox_smoke.py -v
```

- 黑盒层只读探活，可对公网/反代地址执行；设置 `BB_BROWSER=1` 可追加一次真实浏览器登录冒烟。
- 灰盒层会创建临时模板/计划、写库并清理，仅建议在测试环境执行。
- 本目录不受 `backend/pytest.ini` 的 `testpaths` 管理，不会被后端单测自动收集。

## 其它测试入口

- 后端单测/集成测试：`cd backend && python -m pytest -m "not e2e and not manual"`
- 前端组件/E2E（脱机 mock，不依赖后端）：`cd frontend && npm run test:e2e`
- 一键回归脚本：`bash scripts/regression.sh`
