# Zabbix 7.4 VMware 巡检模板方案

## 1. 环境概览

| 主机名 | hostid | 角色 | 关键信息 |
|---|---|---|---|
| **VMWARE** | 10791 | vCenter Server 8.0.3 | 289 items，含 6 个 Datastore |
| **ZW-SR-60.51-ESXI01** | 10816 | ESXi 物理主机 | 108 items，32 CPU / 32GB |
| **ZW-SR-60.52-ESXI02** | 10809 | ESXi 物理主机 | 108 items，32 CPU / 32GB |

vCenter 管理 2 台 ESXi，共 6 个 Datastore（Datastore1 ~ 6）。

## 2. 拆分策略

按 VMware 三层架构拆为 **三个独立巡检模板**：

| 模板 | 侧重 | capacity 权重 | 视角 |
|---|---|---|---|
| VMware 虚拟机巡检 | 虚拟化层资源争抢 | 30% | VM 视角：CPU Ready / Balloon / 快照 |
| VMware ESXi 物理机巡检 | 物理资源水位 | 20% | 宿主机视角：CPU / 内存 / 网络 |
| VMware Datastore 巡检 | 容量与 IO 风险 | **70%** | 存储视角：使用率 / 延迟 |

三种场景的故障模式截然不同——Datastore 满了整个集群停摆、CPU Ready 高导致 VM 卡死、ESXi 内存不足触发 Balloon——混在一个模板里评分会被稀释。拆开后各模板独立评分，容量出问题直接掉到告警线。

---

## 3. 模板一：VMware 虚拟机巡检

### 3.1 模板描述

关注虚拟化层独有指标：超分配、资源争抢、快照爆炸。区别于物理机的 CPU/内存使用率，VM 模板的核心是 **CPU Ready 时间、Balloon 回收、SnapShot 堆积** 这些宿主机资源争抢信号。

### 3.2 指标清单

| # | 指标名称 | Zabbix Item Key | patrol 检查类型 | 阈值 | 说明 |
|---|---|---|---|---|---|
| 1 | CPU Ready (ms) | `vmware.vm.cpu.ready[{$VMWARE.URL},{$VMWARE.VM.UUID}]` | `custom_item` | > 500ms | 同一物理 CPU 上多个 VM 争抢，VM 等待调度的时间。是虚拟化环境最核心的性能指标 |
| 2 | CPU SwapWait (ms) | `vmware.vm.cpu.swapwait[{$VMWARE.URL},{$VMWARE.VM.UUID}]` | `custom_item` | > 0 | VM 在等待从 swap 取回内存的时间。数值 > 0 即表明内存严重不足，触发 swap-in 延迟 |
| 3 | 内存 Balloon (B) | `vmware.vm.memory.size.ballooned[{$VMWARE.URL},{$VMWARE.VM.UUID}]` | `custom_item` | > 0 | ESXi 通过 balloon 驱动强制 VM 释放内存。非 0 说明宿主机内存紧张，正在争抢 |
| 4 | 内存 Host 使用率 (%) | `vmware.vm.memory.size.usage.host[{$VMWARE.URL},{$VMWARE.VM.UUID}]` | `memory_usage` | > 85 | 从宿主机视角看 VM 实际消耗的内存比例，比 guest 内 free 更有意义 |
| 5 | VMware Tools 状态 | `vmware.vm.tools[{$VMWARE.URL},{$VMWARE.VM.UUID},status]` | `service_status` | ≠ 1 | 1=正常；否则 VM 可能无法关机、快照不一致、Guest OS 指标缺失 |
| 6 | 快照数量 | `vmware.vm.snapshot.count[{$VMWARE.URL},{$VMWARE.VM.UUID}]` | `custom_item` | > 0 | 快照会持续增长并占满 Datastore，生产环境应做到 0 快照 |
| 7 | 磁盘整合需求 | `vmware.vm.consolidationneeded[{$VMWARE.URL},{$VMWARE.VM.UUID}]` | `service_status` | = 1 | 快照删除失败后的残留 delta 文件，需要磁盘整合才能释放空间 |
| 8 | 存储读延迟 (ms) | `vmware.vm.storage.totalreadlatency[{$VMWARE.URL},{$VMWARE.VM.UUID},scsi0:0]` | `disk_io` | > 20ms | 从 VM 视角看到的存储读延迟，含 HBA + 网络 + 阵列三层叠加 |
| 9 | 存储写延迟 (ms) | `vmware.vm.storage.totalwritelatency[{$VMWARE.URL},{$VMWARE.VM.UUID},scsi0:0]` | `disk_io` | > 20ms | 同上，写延迟 |

> 注：部分 item 在 Zabbix 中的 key 不含 macro 而是直接硬编码了 VM UUID，如 `vmware.vm.cpu.ready[{$VMWARE.URL},50204136-6cb2-2a1a-5421-f22c7aeb100b]`。patrol 模板中需用实际 UUID 替换 `{$VMWARE.VM.UUID}`。

### 3.3 评分权重

| 维度 | 权重 | 覆盖指标 |
|---|---|---|
| 基础设施 | 30% | 内存使用率 |
| 服务可用性 | 40% | VMware Tools、磁盘整合、快照数量 |
| 容量风险 | 30% | CPU Ready/SwapWait、Balloon、存储延迟 |

### 3.4 巡检频率建议

每日巡检（`FREQ=DAILY;BYHOUR=8`），VM 层问题一般不会秒级恶化。

---

## 4. 模板二：VMware ESXi 物理机巡检

### 4.1 模板描述

关注 ESXi 宿主机本身的物理资源水位，不包含虚拟化独有指标（Ready/Balloon 已在上一个模板中覆盖）。这是最接近传统物理机巡检的模板。

### 4.2 指标清单

| # | 指标名称 | Zabbix Item Key | patrol 检查类型 | 阈值 | 说明 |
|---|---|---|---|---|---|
| 1 | ESXi CPU 使用率 (%) | `vmware.vm.cpu.usage[{$VMWARE.URL},{$VMWARE.VM.UUID}]` | `cpu_usage` | > 80 | ESXi 整机 CPU 使用率 |
| 2 | CPU 就绪度 (%) | `vmware.vm.cpu.readiness[{$VMWARE.URL},{$VMWARE.VM.UUID}]` | `custom_item` | > 5 | 更高阶的 CPU 指标，涵盖所有 VM 的 Ready 时间汇总 |
| 3 | ESXi 内存使用率 (%) | `vmware.vm.memory.usage[{$VMWARE.URL},{$VMWARE.VM.UUID}]` | `memory_usage` | > 85 | 宿主机总内存消耗 |
| 4 | 网络入站 (bps) | `vmware.vm.net.if.in[{$VMWARE.URL},{$VMWARE.VM.UUID},4000,bps]` | `network_in` | — | 物理网卡 4000 入站速率，与对端交换机读数对比验证 |
| 5 | 网络出站 (bps) | `vmware.vm.net.if.out[{$VMWARE.URL},{$VMWARE.VM.UUID},4000,bps]` | `network_out` | — | 同上，出站 |
| 6 | 系统运行时间 (s) | `vmware.vm.uptime[{$VMWARE.URL},{$VMWARE.VM.UUID}]` | `system_uptime` | < 3600 | 异常重启检测（< 1 小时） |
| 7 | 维护模式 | `vmware.vm.hv.maintenance[{$VMWARE.URL},{$VMWARE.VM.UUID}]` | `service_status` | = 1 | 是否为维护模式，= 1 说明正在维护或未正确退出 |

### 4.3 评分权重

| 维度 | 权重 | 覆盖指标 |
|---|---|---|
| 基础设施 | 50% | CPU、内存、网络 |
| 服务可用性 | 30% | 运行时间、维护模式、CPU 就绪度 |
| 容量风险 | 20% | —（本模板容量风险权重最低） |

### 4.4 巡检频率建议

每日巡检，可配置更高频（如 4 小时一次）以捕捉硬件突发故障。

---

## 5. 模板三：VMware Datastore 巡检

### 5.1 模板描述

这是 **三个模板中最重要的一个**。Datastore 空间耗尽会导致整个 ESXi 集群停摆——所有 VM 暂停、无法 HA 迁移。容量风险权重拉到 70%，一旦 Datastore 亮红灯，评分直接掉到告警线。

### 5.2 指标清单

当前环境 6 个 Datastore，key 中硬编码了 Datastore UUID：

| # | 指标名称 | Zabbix Item Key（示例） | patrol 检查类型 | 阈值 | 说明 |
|---|---|---|---|---|---|
| 1 | Datastore1 空闲率 | `vmware.datastore.size[{$VMWARE.URL},69857985-15b06f39-3b5a-c4cbe1c83baa,pfree]` | `disk_usage` | < 15% | 容量低于 15% 进入风险区 |
| 2 | Datastore2 空闲率 | `vmware.datastore.size[{$VMWARE.URL},69857cc1-15152c0c-facf-c4cbe1c83baa,pfree]` | `disk_usage` | < 15% | — |
| 3 | Datastore3 空闲率 | `vmware.datastore.size[{$VMWARE.URL},698583bc-05f0b3cc-f488-c4cbe1c83baa,pfree]` | `disk_usage` | < 15% | — |
| 4 | Datastore4 空闲率 | `vmware.datastore.size[{$VMWARE.URL},69858405-cbbfea81-d88c-c4cbe1c83baa,pfree]` | `disk_usage` | < 15% | — |
| 5 | Datastore5 空闲率 | `vmware.datastore.size[{$VMWARE.URL},6985b243-efb020b3-0f2f-c4cbe1c83baa,pfree]` | `disk_usage` | < 15% | — |
| 6 | Datastore6 空闲率 | `vmware.datastore.size[{$VMWARE.URL},6985b453-17f13591-11e9-c4cbe1c83baa,pfree]` | `disk_usage` | < 15% | — |
| 7 | DS1 读延迟 | `vmware.datastore.read[{$VMWARE.URL},69857985-15b06f39-3b5a-c4cbe1c83baa,latency]` | `disk_io` | > 30ms | 读延迟偏高，排查存储网络或阵列后端 |
| 8 | DS1 写延迟 | `vmware.datastore.write[{$VMWARE.URL},69857985-15b06f39-3b5a-c4cbe1c83baa,latency]` | `disk_io` | > 30ms | 写延迟偏高，注意写缓存策略（WT/WB） |
| 9 | DS2 ~ DS6 延迟 | 同上替换 UUID | `disk_io` | > 30ms | 每个 Datastore 一对读/写延迟 |

> Datastore 的读写延迟各 6 项（每 DS 一个），共 12 个 IO 指标 + 6 个使用率 = 18 项。实际配置时可按需裁剪，核心守住 `pfree < 15%` 这条红线。

### 5.3 评分权重

| 维度 | 权重 | 覆盖指标 |
|---|---|---|
| 基础设施 | 10% | —（本模板不涉及 CPU/内存） |
| 服务可用性 | 20% | —（存储 IO 延迟可视为可用性指标） |
| **容量风险** | **70%** | **所有 Datastore 使用率指标** |

容量风险占绝对主导。Datastore 满了整个集群停摆，比 CPU 飙高致命得多。权重配 70% 保证容量出问题直接拉垮总分。

### 5.4 巡检频率建议

推荐**每 4 小时一次**，比 VM 和 ESXi 模板更频繁。存储容量变化可能在几小时内从 20% 跌到 10%（如快照爆炸或批量创建 VM）。

---

## 6. 评分权重总览

| 模板 | infra | service | capacity | 核心逻辑 |
|---|---|---|---|---|
| VM 虚拟机 | 30% | 40% | 30% | 虚拟化争抢（Ready/Balloon）+ 快照风险并重 |
| ESXi 物理机 | 50% | 30% | 20% | 物理资源水位为主 |
| Datastore | 10% | 20% | **70%** | 容量就是一切，满了全停 |

---

## 7. 评分公式

```
综合评分 = Σ(维度得分 × 维度权重) ÷ Σ(维度权重)

维度得分 = avg(该维度下有数据的所有指标的得分)

单项得分：
  - 正常：100 分
  - 注意（warning）：60 分
  - 异常（critical）：0 分
```

仅当某维度有实际检查数据时才参与计算。三个模板的维度覆盖不重叠，互相独立。

---

## 8. 巡检调度建议

| 模板 | 频率 | rrule |
|---|---|---|
| VM 虚拟机巡检 | 每日 08:00 | `FREQ=DAILY;BYHOUR=8;BYMINUTE=0` |
| ESXi 物理机巡检 | 每日 06:00 | `FREQ=DAILY;BYHOUR=6;BYMINUTE=0` |
| Datastore 巡检 | 每 4 小时 | `FREQ=HOURLY;INTERVAL=4` |

错峰调度避免同时拉取大量 Zabbix trend 数据。Datastore 频率最高，确保容量异常第一时间被发现。

---

## 9. 补充指标（可选增强）

以下指标可作为 `custom_item` 按需加入：

| 模板 | 指标 | Zabbix Key | 说明 |
|---|---|---|---|
| VM | vCenter 活动告警 | `vmware.alarms.get[{$VMWARE.URL}]` | 拉取 vCenter 原生告警列表 |
| VM | 内存交换量 (B) | `vmware.vm.memory.size.swapped[{$VMWARE.URL},{$VMWARE.VM.UUID}]` | > 0 说明宿主机内存已不足，VM 内存被换出到 disk |
| VM | 内存压缩量 (B) | `vmware.vm.memory.size.compressed[{$VMWARE.URL},{$VMWARE.VM.UUID}]` | > 0 说明 ESXi 正在通过压缩缓解内存压力 |
| ESXi | 硬件传感器状态 | `vmware.hv.sensor.health.state[{$VMWARE.URL}]` | ≠ green → 风扇/电源/温度异常 |
| Datastore | Datastore 类型 | `vmware.datastore.type[{$VMWARE.URL},{#DATASTORENAME}]` | 区分 NFS/VMFS/vSAN |

---

## 10. 在 zabbix-patrol 中的配置步骤

1. **登录 patrol** → 「巡检模板」→「新建模板」，填写模板名称并选择目标主机组（如 VMWARE 主机 10791 所在主机组）；巡检清单可留空（巡检组内全部主机）或勾选指定主机作为数据源
2. **下一步 → 配置巡检指标**：按上表逐项添加指标，类型与阈值运算符（`>`、`≥`、`<`、`≤`、`=`、`≠`）按指标语义选择，key 填入完整 Zabbix item key
3. **配置评分权重**：在同一页的「评分权重配置」中按对应模板配置 infra/service/capacity 百分比（非负且总和必须为 100%）
4. **保存**后到「巡检计划」页新建计划，关联对应模板并配置周期、发送时刻与收件人；系统自动编排各模板的巡检执行任务，无需手工维护 rrule/Schedule
5. **重复以上** 创建另外两个模板（注意巡检模板名称需全局唯一）

> 注意：Datastore key 中 UUID 是硬编码的，需从 Zabbix Web UI 中的 item 详情页复制完整 key。若环境扩容新增 Datastore，需手动加指标。

---

## 11. 附录：Zabbix API 查询参考

以下命令可快速获取 VMware 相关数据，便于后续维护模板：

```bash
TOKEN=$(curl -sk -X POST 'https://10.10.60.120/api_jsonrpc.php' \
  -H 'Content-Type: application/json' \
  -d '{"jsonrpc":"2.0","method":"user.login","params":{"username":"Admin","password":"zabbix"},"id":1}' \
  | python3 -c "import sys,json; print(json.load(sys.stdin)['result'])")

# 获取所有主机
curl -sk -X POST 'https://10.10.60.120/api_jsonrpc.php' \
  -H 'Content-Type: application/json' \
  -H "Authorization: Bearer ${TOKEN}" \
  -d '{"jsonrpc":"2.0","method":"host.get","params":{"output":["hostid","host","name"],"selectGroups":"name"},"id":1}'

# 获取特定主机的 items（按 key 模式筛选）
curl -sk -X POST 'https://10.10.60.120/api_jsonrpc.php' \
  -H 'Content-Type: application/json' \
  -H "Authorization: Bearer ${TOKEN}" \
  -d '{"jsonrpc":"2.0","method":"item.get","params":{"hostids":["10791"],"output":["name","key_","lastvalue"],"sortfield":"key_"},"id":1}'
```
