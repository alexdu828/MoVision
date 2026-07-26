# 改动方案：本地账号认证 + Zabbix 调用统一走系统凭据（方向 B）

> 目标：登录改为 patrol 自有本地账号（username + 本地密码哈希）；所有 Zabbix API 调用统一使用
> `SystemSetting` 中配置的系统凭据（`zabbix_api_token` 或 `zabbix_username`+`zabbix_password`），
> 彻底移除"用登录用户的 Zabbix token 调 API"这条路径。
> 配套：系统 Zabbix 凭据建议改为**专用最小权限 Zabbix 角色**（不要再是 Admin）。

---

## 1. 设计决策（默认选择，可调整）

- **D1 初始 admin 引导**：环境变量种子。启动时发现 `patrol_users` 为空且配置了
  `PATROL_ADMIN_USER` / `PATROL_ADMIN_PASSWORD`，则自动创建该 admin（仅建一次，已存在则跳过）。
  理由：可脚本化、最稳，优于临时 `/setup` 端点。
- **D2 登出/令牌作废**：客户端丢弃 token 即登出，**不加服务端黑名单**（小工具，JWT 24h 内有效可接受）。
  `jti` 字段保留（为将来扩展黑名单留口），但不再关联任何服务端存储。
- **D3 死字段清理**：删除 `TokenPayload.zabbix_token`，并清理 `issue_service` / `reports` 中对
  `user.zabbix_token` 的引用、`tests` 中的 `SimpleNamespace(zabbix_token=...)`。
- **D4 凭据最小权限（配套，非强制改代码）**：在「系统设置」页与部署文档中明确：系统 Zabbix 凭据应配成
  专用受限 Zabbix 角色（如只读 + 必要写权限），而非 `Admin` 超级账号。
- **D5 改密即失效（弥补 D2）**：`PatrolUser` 增加 `password_version`，JWT 载荷携带 `pv`，
  `get_current_user` 校验 `pv` 一致；任何改密/重置令 `password_version += 1`，使旧会话立即失效
  （零新增存储负担，解决 D2 不加服务端黑名单导致的旧令牌可用问题）。

## 2. 密码哈希方案

- **优先：标准库 `hashlib.scrypt`**（零新依赖，避免引入 passlib/bcrypt 的编译/版本风险）。
- 存储格式：`scrypt$<n>$<r>$<p>$<salt_b64>$<hash_b64>`；盐用 `secrets.token_bytes(16)`。
- 提供 `hash_password(raw) -> str` 与 `verify_password(raw, stored) -> bool`，集中放 `app/security.py`（新建）。
- （备选）若团队偏好 passlib，则 `requirements.txt` 加 `passlib[bcrypt]==1.7.4`，同样封装到 `app/security.py`。
- **绝不明文存储**。
- `password_version` 与 `must_change_password` 由 `PatrolUser` 直接存储（见 3.1），不与哈希耦合。

## 3. 后端改动明细

### 3.1 模型 `models.PatrolUser`（`models.py:328`）
```python
class PatrolUser(Base):
    """巡检系统本地用户（账号与密码由 patrol 自管，与 Zabbix 账号解耦）"""
    __tablename__ = "patrol_users"
    __table_args__ = {"schema": "public", "comment": "巡检系统用户"}

    username = Column(String(100), primary_key=True, comment="本地登录名")
    password_hash = Column(String(255), nullable=False, comment="scrypt 哈希")
    password_version = Column(Integer, default=0, comment="改密即踢：JWT 携带 pv，不一致则失效")
    must_change_password = Column(Boolean, default=False, comment="强制下次登录改密")
    is_active = Column(Boolean, default=True, comment="禁用开关，False 则拒绝登录")
    role = Column(String(20), default="viewer", comment="admin/operator/viewer")
    created_at = Column(DateTime, default=datetime.now)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)
```
- 新增 Alembic 迁移：加 `password_hash` / `password_version` / `must_change_password` / `is_active` / `updated_at` 列
  （不删 `username` 主键，向后兼容存量行）。

### 3.2 新建 `app/security.py`
- `hash_password(raw: str) -> str`
- `verify_password(raw: str, stored: str) -> bool`
- （可选）`gen_password()` 供初始化使用。

### 3.3 Schemas（`schemas.py`）
- `LoginRequest`：描述改为"巡检系统账号/密码"（字段名不变）。
- `TokenPayload`：删除 `zabbix_token` 字段；新增 `pv: int`（password_version，供 `get_current_user` 校验改密失效）。
- 新增用户管理 schema：
  - `UserCreate { username, password, role }`
  - `UserUpdateRole { role }`
  - `UserResetPassword { password }`
  - `UserOut { username, role, is_active, must_change_password, created_at, updated_at }`（**绝不返回 password_hash**）
  - `UserChangePassword { old_password, new_password }`（自助改密，校验旧密码）
  - `UserSelfInfo { username, role, must_change_password }`（登录后前端据此决定是否强制改密）

### 3.4 `auth.py` 改造（核心）
1. **`login`**：不再调 `ZabbixClient.login()`。
   - 查 `PatrolUser`；不存在 → 401「账号不存在」。
   - `is_active == False` → 401「账号已禁用，请联系管理员」。
   - `password_hash` 为空（存量未重置）→ 401「请联系管理员在用户管理中重置密码」。
   - `verify_password` 失败 → 记 `LoginLog(failed)` + 401。
   - 成功 → 记 `LoginLog(success)`；JWT 携带 `pv=user.password_version`；若 `must_change_password` 为 True，
     在登录响应中返回 `must_change_password=True`，前端强制跳改密页。
   - **登录不再依赖 Zabbix 可达**（韧性提升）。
2. **`create_jwt` / `_store_session` / `_SESSION_STORE`**：删除 zabbix_token 入参与会话存储；
   JWT = `{sub, jti, role, pv, exp}`，纯无状态。
3. **`decode_token`**：不再读 `_SESSION_STORE`；仅解码 JWT。
4. **`get_current_user`**：解码后查 `PatrolUser`，校验 `user.password_version == pv`（不一致 → 401，
   实现"改密即踢"）；`is_active == False` → 401。仍做鉴权门禁。
5. **`get_zabbix_client`**（`:89`）：删除 `session_token = user.zabbix_token` 分支
   （含 `_token_valid(session_token)` 判断）。仅保留 `SystemSetting` 解析
   （api_token > username/password）。`Depends(get_current_user)` 保留仅作登录门禁。
   - 影响：`inspections.py:41`、`reports._build_zabbix_alerts`、`settings` 等全部自动统一走系统凭据。
6. **新增用户管理路由**（admin only，建议放 `auth.py` 或新建 `users.py`）：
   - `GET  /users` 列表
   - `POST /users` 创建（admin/operator/viewer）；创建后 `must_change_password=True`（强制首改），写 `AuditLog`(create)。
   - `POST /users/{username}/role` 改角色（**禁止改自己角色**，写 `AuditLog`）
   - `POST /users/{username}/password` 重置密码（admin 无需旧密码，重置后 `must_change_password=True`、`password_version += 1`，写 `AuditLog`）
   - `POST /users/{username}/disable` 与 `/enable` 禁用/启用（`is_active` 开关；禁止禁用自己 / 最后一个 admin；写 `AuditLog`）
   - `DELETE /users/{username}` 删除（禁止删自己 / 禁止删最后一个 admin，写 `AuditLog`）
   - `POST /users/me/password` **自助改密**：校验 `old_password` + `new_password`，成功令 `password_version += 1`、`must_change_password=False`（无需 admin，写 `AuditLog`）
   - 全部用户管理写操作 `Depends(require_role("admin"))`；`/me/password` 仅需登录态。

### 3.5 `issue_service._resolve_zabbix_token`（`issue_service.py:15,58`）
- 删除 `user.zabbix_token` 第一候选（`:58` 整段），仅从 `SystemSetting` 解析。函数签名可去掉 `user`。

### 3.6 `inspections.py:37-40` 注释
- 更新：会话态回退逻辑已不存在，Zabbix 凭据恒取自系统配置。

### 3.7 `main.py` 启动种子（`lifespan`）
- 启动时空 `patrol_users` 且配置了 `PATROL_ADMIN_USER`/`PATROL_ADMIN_PASSWORD` → 创建 admin，
  `must_change_password=True`（强制首登改密，避免种子密码长期可用）。
- 环境变量在 `config.py` 增加 `PATROL_ADMIN_USER`、`PATROL_ADMIN_PASSWORD`（可选，空则跳过）。

### 3.8 `requirements.txt`
- 默认方案（scrypt）无需新增依赖；若选 passlib 备选则加 `passlib[bcrypt]==1.7.4`。

### 3.9 测试 `tests/test_issue_service.py:64`
- `SimpleNamespace(zabbix_token="tok")` → 改为 `SimpleNamespace()`（或对应 `TokenPayload` 构造）。

## 4. 前端改动

### 4.1 `Login.vue`
- 文案「使用 Zabbix 账号登录」「Zabbix 用户名」→「使用巡检系统账号登录」「用户名」。
- 登录逻辑不变（`authStore.login` 仍收 `{username,password}`，后端语义变了但接口形状一致）。

### 4.2 新增 `views/Users.vue`（用户管理，admin 可见）
- 列表（用户名/角色/创建时间）、新增、改角色、重置密码、删除。
- 调用新增的 `/api/v1/auth/users` 系列。

### 4.3 `router/index.ts`
- 新增 `/users` 路由，`meta: { title:'用户管理', icon:'User', roles:['admin'] }`，挂到 Layout children。

### 4.4 `Layout.vue` 侧边栏
- admin 角色显示「用户管理」入口（参考现有 Settings 入口的渲染逻辑）。

### 4.5 `api` 模块
- `authAPI` 增加 `listUsers/createUser/updateRole/resetPassword/deleteUser`。

## 5. 迁移与兼容性

- **存量 `PatrolUser`**：老库只有 `username`、无 `password_hash`。Alembic 加列后该列为 NOT NULL，
  需迁移时给存量行填一个**不可用**占位哈希（如 `scrypt$...$DISABLED`），使其登录时被拒并提示
  「请联系管理员在用户管理中重置密码」。admin 由 D1 环境变量种子创建，随后可重置他人密码。
- **部署文档**：补充「升级后首次登录用 `PATROL_ADMIN_*` 种子账号；存量账号需 admin 重置密码」。
- **JWT 旧令牌**：结构变化（去掉 zabbix_token），旧令牌解码仍兼容（缺字段有 default），但建议前端重新登录。

## 6. 验证（108 临时验证，不动镜像）

1. `py_compile` 三处后端文件 + `security.py` + `users.py`。
2. `docker cp` 进容器 + 重启后端，跑脚本验证：
   - 用种子 admin 登录 → 拿到 JWT；用错误密码 → 401。
   - 用种子 admin 创建 operator/viewer；viewer 调 `POST /users` → 403。
   - 任意已登录用户触发一次巡检/报告 → 确认 Zabbix 调用走系统凭据（不用个人 token），成功。
   - 关闭 Zabbix 可达性模拟（或改坏系统凭据）前确认登录仍成功（登录不再依赖 Zabbix）。
   - `get_zabbix_client` 解析顺序日志确认只取系统设置。
3. 前端 `npm run build` 通过；手动走查登录/用户管理页。
4. 验证通过后后台 `docker compose build patrol-backend` 持久化。

## 7. 风险与回滚

- **风险**：用户管理为净增面；密码哈希实现必须正确（集中封装 + 单测覆盖）。
- **回滚**：改动均集中在认证与凭据解析，未触及巡检/报告核心逻辑；回退至上一镜像即可。
- **建议**：先仅改后端并 108 验证，前端用户管理页可第二批合入。

## 8. 改动文件清单

后端：
- `app/models/models.py`（PatrolUser + 迁移）
- `app/security.py`（新建）
- `app/schemas/schemas.py`
- `app/routers/auth.py`（login / 去会话态 / 用户管理路由）
- `app/routers/users.py`（新建，可选并入 auth.py）
- `app/routers/inspections.py`（注释）
- `app/services/issue_service.py`（去 user.zabbix_token）
- `app/routers/reports.py`（去 user.zabbix_token 引用）
- `app/config.py`（PATROL_ADMIN_*）
- `app/main.py`（种子 admin）
- `app/database` 迁移文件（alembic）
- `backend/tests/test_issue_service.py`
- `requirements.txt`（视方案）

前端：
- `src/views/Login.vue`
- `src/views/Users.vue`（新建）
- `src/router/index.ts`
- `src/views/Layout.vue`
- `src/api/*`（users 调用）
