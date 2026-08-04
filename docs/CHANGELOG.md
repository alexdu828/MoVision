# 变更记录 (Changelog)

本项目遵循 [语义化版本](https://semver.org/lang/zh-CN/) (SemVer)：`主版本.次版本.修订号`。
新增功能 → 次版本号 +1；仅修复 → 修订号 +1；不兼容变更 → 主版本号 +1。

## v1.2.1 (2026-08-04)

### 新增/增强
- **巡检任务列表**：`GET /api/v1/inspections/tasks` 支持分页与筛选（触发方式、模板名称模糊搜索、起止日期范围）。
- **周期报告实例列表**：支持分页与筛选（周期类型、配置名称模糊搜索、起止日期范围），并批量附带配置名称。
- **报告页（Reports）**：Zabbix 噪音告警抽屉布局优化（两行布局 `zbx-noise-head`），AI 分析交互与缓存逻辑完善。
- **定时任务页（Schedules）**：表单编辑/重置逻辑补全（含 `report_period` 重置）。

### 修复
- **AI 分析 prompt 断句**：面板态无当前值时省略「当前值」片段，避免出现「当前值 ，」的断句。
- **报告邮件兼容性**：使用 `premailer` 将 HTML 报告 CSS 内联，修复 163/Gmail 等 Webmail 删除 `<style>` 标签导致的样式丢失。
- **灰盒测试**：`test_ai_analyze_contract` 客户端超时由 15s 放宽至 70s，避免真实 LLM 调用（后端 `ai_timeout=60`）被误判为 ReadTimeout。

### 仓库维护
- 清理历史遗留文件：`patrol-deploy.tar.gz`、`zabbix-patrol-offline-install-2026-07-29/` 离线安装残留。
- 新增《用户操作手册》（docs/用户操作手册.md）。

---

## v1.1.0 (2026-07-27)

镜像包：`patrol-images-latest.tar`（前端含本版本全部变更）。

### 新增
- **首次登录配置向导**
  - 后端新增 `GET /api/v1/settings/setup-complete`，依据 `setup_wizard_done` 配置项与 Zabbix API 凭据是否已配置，计算 `needs_setup`。
  - 前端新增 `/setup-wizard` 路由与 `SetupWizard.vue` 页面。
  - 登录成功后若 `needs_setup=true`，先引导进入配置向导（配置 Zabbix API 凭据等），完成或跳过后返回原目标页；已配置完成则正常进入系统。

### 修复
- **退出登录后未跳转登录页**
  - 现象：点击用户菜单「退出登录」后仍停留在已登录界面。
  - 根因：`Layout.vue` 的 `handleCommand` 未 `await` 即调用 `authStore.logout()`（async 函数），导致 `router.push('/login')` 在 token 被清空**之前**执行；此时路由守卫判定 `isLoggedIn` 仍为真，将跳转重定向回 dashboard。
  - 修复：`await authStore.logout()` 完成（token 已清空）后再 `router.push('/login')`，路由守卫不再拦截，正常回到登录页。

### 部署/运维
- `.env` 新增 `PATROL_SETUP_WIZARD_DONE` 配置项（对应后端 `setup_wizard_done`），控制是否需要引导首次登录向导。

---

## v1.0.0

基础版本：巡检概览、巡检模板、巡检记录、定时任务、系统设置、智能分析（趋势基线 / 健康度评分 / 偏离告警），以及本地账号认证体系（迁移 `0007_local_auth`：密码哈希、强制改密、审计日志）。
