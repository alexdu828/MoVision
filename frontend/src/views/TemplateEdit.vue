<template>
  <div class="page-container">
    <PageHeader :title="isEdit ? '编辑模板' : '创建巡检模板'" />
    <el-alert type="info" :closable="false" show-icon style="margin-bottom:12px"
      title="巡检模板分两步配置：先填写业务组并选择目标主机组（巡检清单留空表示巡检组内全部主机，也可从组内勾选指定设备），再配置巡检指标、阈值与评分权重。保存后可在「巡检模板」页点击「巡检预览」执行单次巡检并试发通知，或由巡检计划自动编排定时执行。" />

    <el-steps :active="step" simple style="margin-bottom: 20px">
      <el-step title="选择巡检目标" icon="Monitor" />
      <el-step title="配置巡检指标" icon="Setting" />
    </el-steps>

    <!-- Step 1 -->
    <div v-show="step === 0">
      <el-card shadow="never" class="card-margin">
        <template #header>基本信息</template>
        <el-form ref="formRef1" :model="form" :rules="rules1" label-width="120px">
          <el-form-item label="模板名称" prop="name">
            <el-input v-model="form.name" placeholder="例如：每日基础设施巡检" />
          </el-form-item>
          <el-form-item label="业务组" prop="business_group">
            <el-select
              v-model="form.business_group"
              filterable
              allow-create
              default-first-option
              clearable
              placeholder="选择已有业务组，或输入新业务组名称后回车"
              style="width: 100%"
            >
              <el-option v-for="g in businessGroupOptions" :key="g" :label="g" :value="g" />
            </el-select>
          </el-form-item>
          <el-form-item label="描述">
            <el-input v-model="form.description" type="textarea" :rows="2" placeholder="巡检目标和范围说明" />
          </el-form-item>
          <el-form-item v-if="isEdit" label="状态">
            <el-switch v-model="form.enabled" active-text="启用" inactive-text="禁用" />
            <span style="font-size:12px;color:var(--c-text-muted);margin-left:12px">禁用后该模板的所有巡检将暂停执行</span>
          </el-form-item>
          <el-form-item label="目标主机组" prop="host_group_ids">
            <el-select v-model="form.host_group_ids" multiple filterable placeholder="选择主机组" style="width: 100%" :loading="loadingGroups" @change="onGroupChange">
              <el-option v-for="g in hostGroups" :key="g.groupid" :label="g.name" :value="Number(g.groupid)" />
            </el-select>
          </el-form-item>
        </el-form>
      </el-card>

      <el-card shadow="never" class="card-margin">
        <template #header>
          <span>巡检清单 <span style="font-size: 12px; color: var(--c-text-muted); font-weight: normal">留空 = 巡检所选主机组下全部主机；添加设备后仅巡检勾选的设备</span></span>
        </template>
        <div v-if="!form.host_group_ids.length" style="text-align: center; padding: 40px; color: var(--c-text-muted)">请先在上方选择目标主机组</div>
        <div v-else style="display: flex; gap: 16px; height: 420px; overflow: hidden">
          <div style="flex: 1; border: 1px solid var(--c-border); border-radius: 0; display: flex; flex-direction: column; overflow: hidden">
            <div style="padding: 8px 12px; background: var(--c-soft-bg); border-bottom: 1px solid var(--c-border); font-size: 13px; font-weight: 600; display: flex; justify-content: space-between; align-items: center">
              <span><el-icon><FolderOpened /></el-icon> 可选主机</span>
              <span style="font-weight: normal; color: var(--c-text-muted); font-size: 12px">{{ availableHosts.length }} 台</span>
            </div>
            <div style="display:flex;align-items:center;gap:8px;padding:0 8px 4px">
              <el-input v-model="hostSearch" placeholder="搜索主机名..." prefix-icon="Search" clearable size="small" style="flex:1" />
              <el-button size="small" text @click="addAllToChecklist" :disabled="!availableHosts.length" style="color:var(--c-blue-deep);flex-shrink:0">全选</el-button>
            </div>
            <div style="flex: 1; overflow-y: auto; padding: 4px 0">
              <div v-for="host in availableHosts" :key="host.hostid" class="host-item" :class="{ 'host-item-selected': _selectedHostSet.has(Number(host.hostid)) }" @click="addToChecklist(host)">
                <div style="display: flex; align-items: center; gap: 8px">
                  <span style="font-weight: 600; font-size: 13px">{{ host.name || host.host }}</span>
                  <span style="font-size: 12px; color: var(--c-text-muted)">{{ host.interfaces?.[0]?.ip || '' }}</span>
                </div>
                <el-tag :type="host.status === '0' ? 'success' : 'danger'" size="small">&#9679;</el-tag>
              </div>
              <div v-if="!availableHosts.length" style="text-align: center; padding: 20px; color: var(--c-text-muted); font-size: 13px">{{ hostSearch ? '无匹配结果' : '无可选主机' }}</div>
            </div>
          </div>
          <div style="display: flex; flex-direction: column; justify-content: center; gap: 8px; padding: 0 4px">
            <el-button size="small" type="primary" :icon="Plus" :disabled="!availableHosts.length" @click="addAllToChecklist" />
            <el-button size="small" type="danger" :icon="Delete" :disabled="!checklist.length" @click="removeAllFromChecklist" />
          </div>
          <div style="flex: 1; border: 1px solid var(--c-border); border-radius: 0; display: flex; flex-direction: column; overflow: hidden">
            <div style="padding: 8px 12px; background: var(--c-blue-soft); border-bottom: 1px solid var(--c-border); font-size: 13px; font-weight: 600; display: flex; justify-content: space-between; align-items: center">
              <span><el-icon><Search /></el-icon> 巡检清单</span>
              <span style="font-weight: normal; color: var(--c-text-muted); font-size: 12px">{{ checklistSearch ? filteredChecklist.length + ' / ' : '' }}{{ checklist.length ? checklist.length + ' 台' : (hostsInGroups.length ? '全组 ' + hostsInGroups.length + ' 台' : '全组') }}</span>
            </div>
            <div style="display:flex;align-items:center;gap:8px;padding:0 8px 4px">
              <el-input v-model="checklistSearch" placeholder="搜索已选设备..." prefix-icon="Search" clearable size="small" style="flex:1" />
              <el-button size="small" text @click="removeAllFromChecklist" :disabled="!checklist.length" style="color:var(--c-danger);flex-shrink:0">清空</el-button>
            </div>
            <div style="flex: 1; overflow-y: auto; padding: 4px 0">
              <div v-for="host in filteredChecklist" :key="host.hostid" class="host-item host-item-checked" @click="removeFromChecklist(host)">
                <div style="display: flex; align-items: center; gap: 8px">
                  <span style="font-weight: 600; font-size: 13px">{{ host.name || host.host }}</span>
                  <span style="font-size: 12px; color: var(--c-text-muted)">{{ host.interfaces?.[0]?.ip || '' }}</span>
                </div>
                <el-tag type="success" size="small">&#10003;</el-tag>
              </div>
              <div v-if="!filteredChecklist.length" style="text-align: center; padding: 40px; color: var(--c-text-muted); font-size: 13px">{{ checklistSearch ? '无匹配设备' : '清单为空：默认巡检所选主机组下全部主机，也可从左侧添加指定设备' }}</div>
            </div>
          </div>
        </div>
      </el-card>
    </div>

    <!-- Step 2 -->
    <div v-show="step === 1">
      <el-card shadow="never" class="card-margin">
        <template #header>
          <span>巡检指标配置</span>
          <el-button type="primary" link style="margin-left: 12px" @click="addCheck">+ 添加指标</el-button>
        </template>
        <div
          v-for="(check, idx) in form.checks"
          :key="idx"
          style="margin-bottom: 16px"
          draggable="true"
          @dragstart="onDragStart($event, idx)"
          @dragover.prevent="onDragOver($event, idx)"
          @dragleave="onDragLeave"
          @drop="onDrop($event, idx)"
          @dragend="onDragEnd"
          :class="{ 'drag-over': dragOverIdx === idx && dragIdx !== idx, 'dragging': dragIdx === idx }"
        >
          <el-card shadow="never" style="border: 1px solid var(--c-border)">
            <div style="display: flex; justify-content: space-between; margin-bottom: 12px; align-items: center">
              <div style="display: flex; align-items: center; gap: 8px">
                <el-icon
                  class="drag-handle"
                  title="拖动手柄：按住此处可上下移动指标"
                  style="cursor:grab;color:var(--c-text-muted)"
                  @mousedown="dragHandlePressed = true"
                  @mouseup="dragHandlePressed = false"
                  @mouseleave="dragHandlePressed = false"
                  @touchstart.prevent="dragHandlePressed = true"
                  @touchend="dragHandlePressed = false"
                ><svg viewBox="0 0 24 24" width="14" height="14" stroke="currentColor" stroke-width="2" fill="none"><circle cx="9" cy="5" r="1.5"/><circle cx="15" cy="5" r="1.5"/><circle cx="9" cy="12" r="1.5"/><circle cx="15" cy="12" r="1.5"/><circle cx="9" cy="19" r="1.5"/><circle cx="15" cy="19" r="1.5"/></svg></el-icon>
                <strong>巡检指标 #{{ idx + 1 }}</strong>
                <el-button-group>
                  <el-button size="small" :icon="ArrowUp" :disabled="idx === 0" @click="moveCheck(idx, -1)" />
                  <el-button size="small" :icon="ArrowDown" :disabled="idx === form.checks.length - 1" @click="moveCheck(idx, 1)" />
                </el-button-group>
              </div>
              <el-button type="danger" link @click="form.checks.splice(idx, 1)">删除</el-button>
            </div>
            <el-row :gutter="12">
              <el-col :span="7">
                <el-form-item label="类型">
                  <el-select v-model="check.type" @change="(v: string) => onCheckTypeChange(check, v)">
                    <el-option label="CPU 使用率" value="cpu_usage" /><el-option label="CPU 负载" value="cpu_load" />
                    <el-option label="内存使用率" value="memory_usage" /><el-option label="可用内存" value="memory_available" />
                    <el-option label="磁盘使用率" value="disk_usage" /><el-option label="磁盘 IO" value="disk_io" />
                    <el-option label="网络入流量" value="network_in" /><el-option label="网络出流量" value="network_out" />
                    <el-option label="系统运行时间" value="system_uptime" /><el-option label="PING 丢包率" value="ping_loss" />
                    <el-option label="PING 响应时间" value="ping_response" /><el-option label="端口连通性" value="port_check" />
                    <el-option label="服务状态" value="service_status" /><el-option label="SSL 证书到期" value="ssl_expiry" />
                    <el-option label="日志错误数" value="log_error_count" />
                    <el-option label="硬件健康" value="hardware_health" /><el-option label="RAID 状态" value="raid_status" />
                    <el-option label="电源状态" value="psu_status" /><el-option label="风扇状态" value="fan_status" />
                    <el-option label="温度" value="temperature" /><el-option label="SMART 状态" value="smart_status" />
                    <el-option label="BMC 健康" value="bmc_health" />
                    <el-option label="自定义监控项" value="custom_item" />
                  </el-select>
                </el-form-item>
              </el-col>
              <el-col :span="6">
                <el-form-item label="显示名称"><el-input v-model="check.name" placeholder="自动填充" /></el-form-item>
              </el-col>
              <el-col :span="3">
                <el-form-item label="单位"><el-input v-model="check.unit" placeholder="auto" style="width:100%" /></el-form-item>
              </el-col>
              <el-col :span="8">
                <el-form-item label="监控项 Key">
                  <div style="display: flex; align-items: center; gap: 4px; width: 100%">
                    <el-select v-if="check._suggestions?.length" v-model="check.item_key" placeholder="选择检测到的 Key" filterable style="flex: 1" @clear="clearSuggestions(check)" clearable>
                      <el-option v-for="s in check._suggestions" :key="s.key_" :label="s.key_" :value="s.key_">
                        <span>{{ s.key_ }}</span><span style="color: var(--c-text-muted); font-size: 12px; margin-left: 8px">{{ s.name }}</span>
                      </el-option>
                    </el-select>
                    <el-input v-else v-model="check.item_key" :placeholder="isMultiInstanceType(check.type) ? '留空=自动发现全部实例，支持关键字/通配符' : '输入 Key 或点右侧自动检测'" style="flex: 1" />
                    <el-tooltip content="从 Zabbix 自动检测" placement="top">
                      <el-button size="small" type="primary" :icon="Search" :loading="check._detecting" :disabled="!form.host_group_ids.length" @click="detectItemKey(check)" />
                    </el-tooltip>
                    <el-tooltip content="预览匹配：在样例主机上演算此输入会命中哪些监控项，可勾选需要的实例" placement="top">
                      <el-button size="small" :icon="View" :disabled="!form.host_group_ids.length" @click="openPreview(check)" />
                    </el-tooltip>
                    <el-button v-if="check._suggestions?.length" size="small" @click="clearSuggestions(check)">&#10005;</el-button>
                  </div>
                  <el-tag v-if="check.matched_items?.length" size="small" type="success" style="margin-top:4px">已选 {{ check.matched_items.length }} 个实例</el-tag>
                </el-form-item>
              </el-col>
            </el-row>
            <!-- 阈值：所有指标类型均可配置（数值型按运算符比较，状态类可配合值映射） -->
            <el-row :gutter="12">
              <el-col :span="8">
                <el-form-item label="告警阈值">
                  <div style="display: flex; align-items: center; gap: 6px">
                    <el-switch v-model="check._warningEnabled" size="small" @change="(v: boolean) => toggleThreshold(check, 'warning', v)" />
                    <el-select :model-value="check.warning?.operator || 'gt'" size="small" :disabled="!check._warningEnabled" style="width:74px"
                      @update:model-value="(v: string) => { if (check.warning) check.warning.operator = v }">
                      <el-option v-for="op in THRESHOLD_OPERATORS" :key="op.value" :label="op.label" :value="op.value" />
                    </el-select>
                    <el-input-number :model-value="check.warning?.value" @update:model-value="(v: number | undefined) => { if (check.warning && typeof v === 'number') check.warning.value = v }" :min="thresholdMin(check.type)" :max="thresholdMax(check.type)" :disabled="!check._warningEnabled" style="flex: 1; min-width: 90px" />
                  </div>
                </el-form-item>
              </el-col>
              <el-col :span="8">
                <el-form-item label="严重阈值">
                  <div style="display: flex; align-items: center; gap: 6px">
                    <el-switch v-model="check._errorEnabled" size="small" @change="(v: boolean) => toggleThreshold(check, 'error', v)" />
                    <el-select :model-value="check.error?.operator || 'gt'" size="small" :disabled="!check._errorEnabled" style="width:74px"
                      @update:model-value="(v: string) => { if (check.error) check.error.operator = v }">
                      <el-option v-for="op in THRESHOLD_OPERATORS" :key="op.value" :label="op.label" :value="op.value" />
                    </el-select>
                    <el-input-number :model-value="check.error?.value" @update:model-value="(v: number | undefined) => { if (check.error && typeof v === 'number') check.error.value = v }" :min="thresholdMin(check.type)" :max="thresholdMax(check.type)" :disabled="!check._errorEnabled" style="flex: 1; min-width: 90px" />
                  </div>
                </el-form-item>
              </el-col>
              <el-col :span="4">
                <el-form-item label="趋势"><el-switch v-model="check.trend_analysis" /></el-form-item>
              </el-col>
              <el-col :span="4">
                <el-form-item label="启用"><el-switch v-model="check.enabled" /></el-form-item>
              </el-col>
            </el-row>
            <!-- 值映射：对所有指标类型开放（在线状态/状态类可直接映射 Zabbix 数值→文字） -->
            <el-row :gutter="12" style="margin-top:4px">
              <el-col :span="24">
                <el-form-item label="值映射">
                  <el-tooltip content="将 Zabbix 返回的原始数值映射为报表中显示的文字，如在线状态 1→在线、0→离线" placement="top">
                    <div style="display:flex;gap:6px;align-items:center;flex-wrap:wrap">
                      <template v-for="(m, mi) in (check.value_map || [])" :key="mi">
                        <span style="font-size:12px;color:var(--c-text-sub)">值</span>
                        <el-input v-model="m.value" size="small" placeholder="值" style="width:60px" />
                        <span style="font-size:12px;color:var(--c-text-sub)">→</span>
                        <el-input v-model="m.label" size="small" placeholder="显示" style="width:80px" />
                        <el-button size="small" type="danger" link @click="check.value_map.splice(mi,1)">✕</el-button>
                      </template>
                      <el-button size="small" @click="addValueMap(check)">+ 添加映射</el-button>
                    </div>
                  </el-tooltip>
                </el-form-item>
              </el-col>
            </el-row>
          </el-card>
        </div>
        <el-empty v-if="!form.checks.length" description="请添加至少一个巡检指标" />
      </el-card>

      <el-card shadow="never" class="card-margin">
        <template #header>健康评分配置（五维）</template>
        <el-alert title="评分口径" type="info" :closable="false" show-icon style="margin-bottom: 16px">
          <template #default>
            <p style="margin: 4px 0; line-height: 1.6">综合健康度 = &Sigma;(维度得分 &times; 维度权重) &divide; 100；维度得分 = max(0, 100 - &Sigma;扣分)。各维度权重总和必须为 100%。</p>
            <p style="margin: 4px 0; color: var(--c-text-sub); font-size: 13px">等级：健康 ≥85 / 关注 60–84 / 异常 &lt;60。命中一级告警未恢复、硬件异常、数据冗余丧失、对象不可达任一项时强制降级为异常（封顶 59 分）。</p>
          </template>
        </el-alert>
        <el-row :gutter="16">
          <el-col v-for="(dim, key) in form.weight_config?.dimensions" :key="key" :xs="24" :sm="12" :md="8" :lg="4">
            <el-form-item :label="dim.label">
              <el-input-number v-model="dim.weight" :min="0" :max="100" :formatter="(v: number | string) => v + '%'" :parser="(v: string) => Number(v.replace('%', ''))" style="width: 100%" />
            </el-form-item>
          </el-col>
        </el-row>
        <div style="font-size: 12px; line-height: 18px; color: var(--c-text-muted); margin: 4px 0 12px">扣分规则（按检查结果严重级别，单位：分）</div>
        <el-row :gutter="16">
          <el-col v-for="(label, key) in DEDUCTION_LABELS" :key="key" :xs="24" :sm="12" :md="8" :lg="4">
            <el-form-item :label="label">
              <el-input-number v-model="form.weight_config.deductions![key]" :min="0" :max="100" style="width: 100%" />
            </el-form-item>
          </el-col>
        </el-row>
      </el-card>
    </div>

    <!-- 预览匹配弹窗 -->
    <el-dialog v-model="preview.visible" title="预览匹配" :width="'min(800px, 94vw)'" @close="onPreviewClose">
      <div style="display:flex;align-items:center;gap:10px;margin-bottom:12px">
        <span style="font-size:13px;color:var(--c-text-sub);flex-shrink:0">样例主机</span>
        <el-select v-model="preview.hostId" filterable size="small" style="width:260px" @change="runPreview">
          <el-option v-for="h in (checklist.length ? checklist : hostsInGroups)" :key="h.hostid" :label="h.name || h.host" :value="Number(h.hostid)" />
        </el-select>
        <el-tag v-if="preview.mode" size="small" type="info">{{ modeLabel(preview.mode) }}</el-tag>
        <span style="flex:1" />
        <el-button v-if="preview.items.length" size="small" @click="selectAllPreview(true)">全选</el-button>
        <el-button v-if="preview.items.length" size="small" @click="selectAllPreview(false)">取消全选</el-button>
        <el-button size="small" type="primary" :loading="preview.loading" @click="runPreview">重新演算</el-button>
      </div>
      <el-alert v-if="!preview.loading && preview.error" type="error" :closable="false" show-icon
        :title="preview.error" style="margin-bottom:8px" />
      <el-alert v-else-if="!preview.loading && preview.done && !preview.items.length" type="warning" :closable="false" show-icon
        title="该主机上没有命中任何监控项" style="margin-bottom:8px" />
      <el-table v-else :data="preview.items" v-loading="preview.loading" size="small" max-height="380" border
        @selection-change="onPreviewSelectionChange" ref="previewTableRef">
        <el-table-column type="selection" width="40" />
        <el-table-column prop="instance" label="实例" width="130" show-overflow-tooltip />
        <el-table-column prop="key_" label="监控项 Key" min-width="240" show-overflow-tooltip />
        <el-table-column prop="name" label="名称" min-width="150" show-overflow-tooltip />
        <el-table-column label="最新值" width="130">
          <template #default="{ row }">
            <span>{{ row.normalized_value ?? row.lastvalue }}{{ row.units ? ' ' + row.units : '' }}</span>
            <el-tooltip v-if="row.mode === 'pfree'" content="pfree（剩余%）已归一为使用率" placement="top">
              <el-tag size="small" type="warning" style="margin-left:4px">归一</el-tag>
            </el-tooltip>
          </template>
        </el-table-column>
      </el-table>
      <div style="font-size:12px;color:var(--c-text-muted);margin-top:8px">
        勾选需要巡检的实例；全选 = 不筛选（巡检全部匹配实例），全不选 = 显式跳过所有匹配实例。匹配规则与巡检执行完全一致。
      </div>
    </el-dialog>

    <div style="display: flex; justify-content: space-between; margin-top: 20px">
      <el-button v-if="step > 0" size="small" @click="step--"><el-icon><ArrowLeft /></el-icon> 上一步</el-button>
      <div v-else />
      <div style="display: flex; gap: 12px">
        <el-button size="small" @click="$router.back()">取消</el-button>
        <el-button v-if="step < 1" size="small" type="primary" @click="nextStep">下一步 <el-icon><ArrowRight /></el-icon></el-button>
        <el-button v-else size="small" type="primary" :loading="saving" @click="save">{{ isEdit ? '保存修改' : '创建模板' }}</el-button>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref, reactive, computed, onMounted, nextTick } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import type { FormInstance } from 'element-plus'
import { Search, Plus, Delete, ArrowUp, ArrowDown, ArrowLeft, ArrowRight, FolderOpened, View } from '@element-plus/icons-vue'
import { templateAPI } from '@/api/templates'
import { hostAPI } from '@/api/hosts'
import type { Host, HostGroup, CheckItem, WeightConfig } from '@/api/types'

interface PreviewRow {
  instance?: string
  key_?: string
  name?: string
  lastvalue?: string | number
  normalized_value?: string | number
  units?: string
}
interface EditableCheck extends Omit<CheckItem, 'warning' | 'error' | 'unit' | 'value_map' | 'matched_items' | 'params'> {
  unit: string
  params?: Record<string, unknown>
  value_map: { value?: string | number; label?: string }[]
  matched_items: string[] | null
  warning: { operator: string; value: number } | null
  error: { operator: string; value: number } | null
  _suggestions: { key_?: string; name?: string }[]
  _detecting: boolean
  _warningEnabled: boolean
  _errorEnabled: boolean
}
type SaveCheck = Omit<EditableCheck, '_suggestions' | '_detecting' | '_warningEnabled' | '_errorEnabled'> & {
  _suggestions?: { key_?: string; name?: string }[]
  _detecting?: boolean
  _warningEnabled?: boolean
  _errorEnabled?: boolean
} & Record<string, unknown>
type SavePayload = Record<string, unknown> & { checks: SaveCheck[] }

const route = useRoute()
const router = useRouter()
const formRef1 = ref<FormInstance>()
const saving = ref(false)
const loadingGroups = ref(false)
const hostGroups = ref<HostGroup[]>([])
const hostsInGroups = ref<Host[]>([])
const businessGroups = ref<string[]>([])
const checklist = ref<Host[]>([])
const hostSearch = ref('')
const checklistSearch = ref('')
const dragIdx = ref<number | null>(null)
const dragOverIdx = ref<number | null>(null)
// 仅当从拖动手柄按下时，才允许发起拖拽（避免卡片任意位置误触移动）
const dragHandlePressed = ref(false)
const step = ref(0)

const isEdit = computed(() => !!route.params.id)

const _selectedHostSet = computed(() => new Set(checklist.value.map((h) => Number(h.hostid))))

const availableHosts = computed(() => {
  let list = hostsInGroups.value.filter((h) => !_selectedHostSet.value.has(Number(h.hostid)))
  if (hostSearch.value) {
    const q = hostSearch.value.toLowerCase()
    list = list.filter((h) => h.name?.toLowerCase().includes(q) || h.host?.toLowerCase().includes(q) || h.interfaces?.[0]?.ip?.includes(q))
  }
  return list
})

const filteredChecklist = computed(() => {
  if (!checklistSearch.value) return checklist.value
  const q = checklistSearch.value.toLowerCase()
  return checklist.value.filter((h) => h.name?.toLowerCase().includes(q) || h.host?.toLowerCase().includes(q) || h.interfaces?.[0]?.ip?.includes(q))
})

const form = reactive({
  name: '', business_group: '', description: '', host_group_ids: [] as number[], host_ids: [] as number[],
  checks: [] as EditableCheck[],
  enabled: true as boolean,
  weight_config: {
    dimensions: {
      availability: { weight: 30, label: '可用性' },
      performance: { weight: 20, label: '性能' },
      capacity: { weight: 20, label: '容量' },
      hardware: { weight: 20, label: '硬件健康' },
      alert: { weight: 10, label: '告警状态' },
    },
    deductions: { healthy: 0, warning: 10, error: 25, critical: 50, unknown: 5 },
  } as WeightConfig,
})

const DEDUCTION_LABELS: Record<string, string> = {
  healthy: '健康', warning: '关注', error: '异常', critical: '严重', unknown: '未知',
}

const businessGroupOptions = computed(() => {
  const names = new Set(businessGroups.value)
  const current = form.business_group.trim()
  if (current) names.add(current)
  return Array.from(names).sort((a, b) => a.localeCompare(b, 'zh-CN'))
})

const rules1 = {
  name: [{ required: true, message: '请输入模板名称', trigger: 'blur' }],
  business_group: [{ required: true, message: '请选择或输入业务组', trigger: ['blur', 'change'] }],
  host_group_ids: [{ required: true, message: '请选择至少一个主机组', trigger: 'change' }],
}

async function onGroupChange() {
  checklist.value = []; hostsInGroups.value = []; form.host_ids = []
  hostSearch.value = ''; checklistSearch.value = ''
  preview.hostId = 0; preview.items = []; preview.mode = ''; preview.done = false; preview.error = ''
  previewSelection.value = []
  if (!form.host_group_ids.length) return
  try { hostsInGroups.value = await hostAPI.getHosts(form.host_group_ids.join(',')) } catch {}
}

function addToChecklist(host: Host) {
  if (!_selectedHostSet.value.has(Number(host.hostid))) { checklist.value.push(host); form.host_ids = checklist.value.map((h) => Number(h.hostid)) }
}
function removeFromChecklist(host: Host) {
  const idx = checklist.value.findIndex((h) => Number(h.hostid) === Number(host.hostid))
  if (idx >= 0) { checklist.value.splice(idx, 1); form.host_ids = checklist.value.map((h) => Number(h.hostid)) }
}
function addAllToChecklist() { availableHosts.value.forEach((h) => checklist.value.push(h)); form.host_ids = checklist.value.map((h) => Number(h.hostid)) }
function removeAllFromChecklist() { checklist.value = []; form.host_ids = [] }

async function nextStep() {
  const valid = await formRef1.value?.validate().catch(() => false)
  if (!valid) return
  // 清单为空表示巡检所选主机组下全部主机，不再强制添加具体主机
  step.value = 1
}

function addCheck() {
  form.checks.push({ type: 'cpu_usage', name: 'CPU 使用率', item_key: '', unit: '', value_map: [], params: {}, matched_items: null, warning: { operator: 'gt', value: 80 }, error: { operator: 'gt', value: 90 }, enabled: true, trend_analysis: false, _suggestions: [], _detecting: false, _warningEnabled: true, _errorEnabled: true })
}

function moveCheck(idx: number, dir: number) {
  const t = idx + dir; if (t < 0 || t >= form.checks.length) return
  const tmp = form.checks[t]; form.checks[t] = form.checks[idx]; form.checks[idx] = tmp
}

function onDragStart(e: DragEvent, idx: number) {
  // 非手柄区域发起的拖拽一律取消，确保只有按住拖动手柄才能移动
  if (!dragHandlePressed.value) {
    e.preventDefault()
    return
  }
  dragHandlePressed.value = false
  dragIdx.value = idx
  e.dataTransfer!.effectAllowed = 'move'
}
function onDragOver(e: DragEvent, idx: number) {
  dragOverIdx.value = idx
}
function onDragLeave() {
  dragOverIdx.value = null
}
function onDrop(_e: DragEvent, idx: number) {
  const from = dragIdx.value
  if (from !== null && from !== idx) {
    const item = form.checks.splice(from, 1)[0]
    form.checks.splice(idx, 0, item)
  }
  dragIdx.value = null
  dragOverIdx.value = null
}
function onDragEnd() {
  dragHandlePressed.value = false
  dragIdx.value = null
  dragOverIdx.value = null
}

const THRESHOLD_OPERATORS = [
  { value: 'gt', label: '>' },
  { value: 'gte', label: '≥' },
  { value: 'lt', label: '<' },
  { value: 'lte', label: '≤' },
  { value: 'eq', label: '=' },
  { value: 'ne', label: '≠' },
]
const VALID_OPERATORS = new Set(THRESHOLD_OPERATORS.map((o) => o.value))
const PERCENT_TYPES = new Set<string>(['cpu_usage', 'cpu_load', 'memory_usage', 'disk_usage', 'ping_loss'])
// 百分比类指标范围 0~100，其余类型允许更大的数值/负值阈值（如可用内存、自定义指标差值）
function thresholdMax(type: string): number {
  return PERCENT_TYPES.has(type) ? 100 : 999999999999
}
function thresholdMin(type: string): number {
  return PERCENT_TYPES.has(type) ? 0 : -999999999999
}

// 多实例类型（磁盘/网卡）：Key 留空 = 自动发现该主机全部分区/设备/网卡并逐实例展开
const MULTI_INSTANCE_TYPES = new Set<string>(['disk_usage', 'disk_io', 'network_in', 'network_out'])
function isMultiInstanceType(type: string): boolean {
  return MULTI_INSTANCE_TYPES.has(type)
}

function onCheckTypeChange(check: EditableCheck, type: string) {
  const m: Record<string, { name: string; key: string }> = {
    cpu_usage: { name: 'CPU 使用率', key: 'system.cpu.util[,user]' },
    cpu_load: { name: 'CPU 负载', key: 'system.cpu.load[all,avg1]' },
    memory_usage: { name: '内存使用率', key: 'vm.memory.size[pused]' },
    memory_available: { name: '可用内存', key: 'vm.memory.size[available]' },
    disk_usage: { name: '磁盘使用率', key: '' },
    disk_io: { name: '磁盘 IO', key: '' },
    network_in: { name: '网络入流量', key: '' },
    network_out: { name: '网络出流量', key: '' },
    system_uptime: { name: '系统运行时间', key: 'system.uptime' },
    ping_loss: { name: 'PING 丢包率', key: 'icmppingloss' },
    ping_response: { name: 'PING 响应时间', key: 'icmppingsec' },
    port_check: { name: '端口连通性', key: '' },
    service_status: { name: '服务状态', key: '' },
    ssl_expiry: { name: 'SSL 证书到期', key: '' },
    log_error_count: { name: '日志错误数', key: '' },
    custom_item: { name: '自定义', key: '' },
  }
  const cfg = m[type] || { name: type, key: '' }; check.name = cfg.name; check.item_key = cfg.key; check.matched_items = null
}

// 预览匹配
const preview = reactive({ visible: false, loading: false, done: false, hostId: 0 as number, mode: '', items: [] as PreviewRow[], error: '', check: null as EditableCheck | null })
const previewTableRef = ref<{ toggleRowSelection(row: PreviewRow, selected: boolean): void; clearSelection(): void } | null>(null)
const previewSelection = ref<PreviewRow[]>([])
function modeLabel(mode: string): string {
  return ({ exact: '精确匹配', keyword: '关键字模糊', wildcard: '通配符', discover: '自动发现', default: '默认候选' } as Record<string, string>)[mode] || mode
}
function errorDetail(e: unknown, fallback: string): string {
  const err = e as { response?: { data?: { detail?: unknown } }; message?: string }
  const d = err?.response?.data?.detail
  if (typeof d === 'string') return d
  if (Array.isArray(d)) return d.map((x: { msg?: string }) => x?.msg).filter(Boolean).join('；') || fallback
  return err?.message || fallback
}
function openPreview(check: EditableCheck) {
  preview.check = check
  preview.items = []; preview.mode = ''; preview.done = false; preview.error = ''; previewSelection.value = []
  // 每次打开都按当前主机组/清单重置样例主机，避免沿用上一个主机组已失效的 hostId
  const pool = checklist.value.length ? checklist.value : hostsInGroups.value
  preview.hostId = pool.length ? Number(pool[0].hostid) : 0
  preview.visible = true
  runPreview()
}
function onPreviewSelectionChange(rows: PreviewRow[]) {
  previewSelection.value = rows
}
function selectAllPreview(select: boolean) {
  const table = previewTableRef.value
  if (!table) return
  if (select) { preview.items.forEach((row) => table.toggleRowSelection(row, true)) }
  else { table.clearSelection() }
}
function onPreviewClose() {
  const check = preview.check
  if (!check) return
  // 预览失败/无命中时保留原有 matched_items，避免误清空已保存的实例选择
  if (!preview.done || preview.error || !preview.items.length) return
  const selected = previewSelection.value
  if (selected.length === preview.items.length) {
    // 全选 = 不筛选，巡检全部匹配实例
    check.matched_items = null
  } else if (selected.length === 0) {
    // 全不选 = 显式不巡检任何匹配实例
    check.matched_items = []
  } else {
    check.matched_items = selected.map((r) => r.instance || r.key_ || '').filter(Boolean)
  }
}
async function runPreview() {
  if (!preview.check) return
  const check = preview.check
  preview.loading = true; preview.error = ''; preview.done = false; previewSelection.value = []
  try {
    const res = await hostAPI.previewMatch(check.type, check.item_key || '', preview.hostId || 0, form.host_group_ids.join(','))
    if (preview.check !== check) return
    preview.mode = res.mode
    preview.items = res.items || []
    if (!preview.hostId && res.host_id) preview.hostId = res.host_id
    preview.done = true
    await nextTick()
    const table = previewTableRef.value
    if (table) {
      table.clearSelection()
      const saved = check.matched_items
      if (saved === null || saved === undefined) {
        // null = 不筛选，等价于全部实例均参与巡检
        preview.items.forEach((row) => table.toggleRowSelection(row, true))
      } else if (saved.length) {
        preview.items.forEach((row) => {
          if (saved.includes(row.instance || row.key_ || '')) table.toggleRowSelection(row, true)
        })
      }
    }
  } catch (e) {
    if (preview.check !== check) return
    preview.error = errorDetail(e, '预览匹配失败，请检查 Zabbix 连接或模板配置')
    preview.items = []
  } finally {
    preview.loading = false
  }
}

function addValueMap(check: EditableCheck) {
  if (!check.value_map) check.value_map = []
  check.value_map.push({ value: '', label: '' })
}

function toggleThreshold(check: EditableCheck, type: 'warning' | 'error', enabled: boolean) {
  if (enabled) check[type] = { operator: 'gt', value: type === 'warning' ? 80 : 90 }
  else check[type] = null
}

async function detectItemKey(check: EditableCheck) {
  if (!form.host_group_ids.length) { ElMessage.warning('请先选择目标主机组'); return }
  check._detecting = true
  try {
    const res = await hostAPI.suggestKeys(form.host_group_ids.join(','), check.type, check.item_key || '')
    check._suggestions = res.items || []
    if (!check._suggestions.length) { ElMessage.info('未找到匹配的监控项，请手动输入 Key'); return }
    if (check._suggestions.length === 1) { check.item_key = check._suggestions[0].key_ || ''; ElMessage.success('已自动选用: ' + check.item_key); check._suggestions = [] }
  } catch { check._suggestions = [] } finally { check._detecting = false }
}
function clearSuggestions(check: EditableCheck) { check._suggestions = [] }

function validateBeforeSave(): string | null {
  if (!form.name.trim()) return '请输入模板名称'
  if (!form.business_group.trim()) return '请输入业务组'
  if (!form.host_group_ids.length) return '请选择至少一个目标主机组'
  if (!form.checks.length) return '请添加至少一个巡检指标'
  for (let i = 0; i < form.checks.length; i++) {
    const c = form.checks[i]
    if (!c.name?.trim()) return `巡检指标 #${i + 1} 的显示名称为空`
    // 多实例类型（磁盘/网卡）允许 Key 留空 = 自动发现全部实例
    if (c.enabled !== false && !c.item_key?.trim() && !isMultiInstanceType(c.type)) {
      return `巡检指标「${c.name}」的监控项 Key 为空，请填写或点击搜索自动检测`
    }
    const warn = c._warningEnabled ? c.warning : null
    const err = c._errorEnabled ? c.error : null
    if (c._warningEnabled && (!warn || !VALID_OPERATORS.has(warn.operator) || typeof warn.value !== 'number' || !Number.isFinite(warn.value))) {
      return `巡检指标「${c.name}」的告警阈值配置无效，请填写有限数字并选择运算符`
    }
    if (c._errorEnabled && (!err || !VALID_OPERATORS.has(err.operator) || typeof err.value !== 'number' || !Number.isFinite(err.value))) {
      return `巡检指标「${c.name}」的严重阈值配置无效，请填写有限数字并选择运算符`
    }
    if (warn && err) {
      const warnInc = ['gt', 'gte'].includes(warn.operator)
      const errInc = ['gt', 'gte'].includes(err.operator)
      const warnDec = ['lt', 'lte'].includes(warn.operator)
      const errDec = ['lt', 'lte'].includes(err.operator)
      if (warnInc && errInc && err.value < warn.value) return `巡检指标「${c.name}」的严重阈值应不低于告警阈值`
      if (warnDec && errDec && err.value > warn.value) return `巡检指标「${c.name}」的严重阈值应不高于告警阈值`
    }
  }
  const dims = form.weight_config?.dimensions || {}
  const keys = Object.keys(dims)
  const requiredDims = ['availability', 'performance', 'capacity', 'hardware', 'alert']
  if (!requiredDims.every((k) => keys.includes(k)) || keys.length !== requiredDims.length) {
    return '评分权重维度必须包含可用性、性能、容量、硬件健康、告警状态'
  }
  let sum = 0
  for (const k of keys) {
    const w = dims[k]?.weight
    if (typeof w !== 'number' || !Number.isFinite(w) || w < 0) return '评分权重必须为非负数'
    sum += w
  }
  if (Math.abs(sum - 100) > 1e-6) return `评分权重总和必须为 100%（当前 ${sum}%）`
  const deductions = form.weight_config?.deductions || {}
  for (const [k, v] of Object.entries(deductions)) {
    if (typeof v !== 'number' || !Number.isFinite(v) || v < 0) return `扣分规则「${DEDUCTION_LABELS[k] || k}」必须为非负数`
  }
  return null
}

async function save() {
  const invalid = validateBeforeSave()
  if (invalid) { ElMessage.warning(invalid); return }
  saving.value = true
  // Fix C: 深拷贝 payload，避免直接 mutate 表单数据（保存失败时原始数据不丢失）
  const payload = JSON.parse(JSON.stringify(form)) as SavePayload
  payload.name = form.name.trim()
  payload.business_group = form.business_group.trim()
  for (let i = 0; i < payload.checks.length; i++) {
    const c = payload.checks[i]
    const src = form.checks[i]
    c.name = c.name.trim()
    // 仅按开关决定是否保存阈值，不按指标类型静默清空合法阈值
    if (!src._warningEnabled) c.warning = null
    else if (c.warning) c.warning = { operator: c.warning.operator || 'gt', value: c.warning.value }
    if (!src._errorEnabled) c.error = null
    else if (c.error) c.error = { operator: c.error.operator || 'gt', value: c.error.value }
    // 清除前端临时字段
    delete c._suggestions; delete c._detecting; delete c._warningEnabled; delete c._errorEnabled
  }
  try {
    if (isEdit.value) { await templateAPI.update(Number(route.params.id), payload); ElMessage.success('已保存') }
    else { await templateAPI.create(payload); ElMessage.success('创建成功') }
    router.push('/templates')
  } catch {} finally { saving.value = false }
}

async function loadEditData() {
  if (!isEdit.value) return
  try {
    const t = await templateAPI.get(Number(route.params.id))
    form.name = t.name; form.business_group = t.business_group || ''; form.description = t.description
    form.host_group_ids = [...(t.host_group_ids || [])]
    form.host_ids = (t.host_ids || []).map(Number).filter((n) => Number.isFinite(n))
    form.enabled = t.enabled !== undefined ? t.enabled : true
    form.checks = (t.checks || []).map((c): EditableCheck => ({
      ...c,
      unit: c.unit || '',
      value_map: c.value_map || [],
      warning: c.warning ? { ...c.warning, operator: c.warning.operator || 'gt' } : null,
      error: c.error ? { ...c.error, operator: c.error.operator || 'gt' } : null,
      // 保留 null（不筛选）与 []（显式不选任何实例）的区别
      matched_items: c.matched_items === undefined ? null : c.matched_items,
      enabled: c.enabled !== false,
      _warningEnabled: c.warning !== null && c.warning !== undefined,
      _errorEnabled: c.error !== null && c.error !== undefined,
      _suggestions: [],
      _detecting: false,
    }))
    const wc = t.weight_config
    if (wc?.dimensions) {
      const defaults = form.weight_config.dimensions
      const legacy: Record<string, string> = { service: 'availability', infra: 'performance', capacity: 'capacity' }
      const src = wc.dimensions
      const isLegacy = Object.keys(src).length > 0 && Object.keys(src).every((k) => k in legacy)
      const dims: Record<string, { weight: number; label: string }> = {}
      for (const key of Object.keys(defaults)) {
        const rawKey = isLegacy ? Object.keys(legacy).find((k) => legacy[k] === key) : key
        const cfg = rawKey ? src[rawKey] : undefined
        dims[key] = {
          weight: isLegacy ? (cfg?.weight ?? 0) : (cfg?.weight ?? defaults[key].weight),
          label: defaults[key].label,
        }
      }
      const deductions = { ...(form.weight_config.deductions || {}) }
      for (const key of Object.keys(DEDUCTION_LABELS)) {
        const val = wc.deductions?.[key]
        if (typeof val === 'number' && Number.isFinite(val) && val >= 0) deductions[key] = val
      }
      form.weight_config = { dimensions: dims, deductions }
    }
    checklist.value = []
    hostsInGroups.value = []
    preview.hostId = 0
    if (form.host_group_ids.length) {
      hostsInGroups.value = await hostAPI.getHosts(form.host_group_ids.join(','))
      if (form.host_ids.length) {
        const s = new Set(form.host_ids)
        checklist.value = hostsInGroups.value.filter((h) => s.has(Number(h.hostid)))
      }
    }
  } catch { ElMessage.error('加载模板失败'); router.push('/templates') }
}

async function loadBusinessGroups() {
  try {
    const list = await templateAPI.list()
    businessGroups.value = Array.from(
      new Set(list.map((t) => (t.business_group || '').trim()).filter(Boolean)),
    ).sort((a, b) => a.localeCompare(b, 'zh-CN'))
  } catch {}
}

onMounted(async () => {
  loadingGroups.value = true
  void loadBusinessGroups()
  try { hostGroups.value = await hostAPI.getGroups() } finally { loadingGroups.value = false }
  if (!form.checks.length) addCheck(); await loadEditData()
})
</script>

<style scoped>
.host-item { display: flex; justify-content: space-between; align-items: center; padding: 8px 12px; margin: 2px 6px; border-radius: 0; cursor: pointer; transition: background 0.15s; border: 1px solid transparent; color: var(--c-text); }
.host-item:hover { background: var(--c-blue-soft); border-color: var(--c-blue-mid); }
.host-item-selected { background: var(--c-blue-soft); border-color: var(--c-blue-mid); opacity: 0.5; cursor: not-allowed; }
.host-item-checked { background: var(--c-ok-soft); border-color: var(--c-ok); }
.host-item-checked:hover { background: var(--c-ok-soft); filter: brightness(1.08); }
.drag-handle { cursor: grab; opacity: 0.5; transition: opacity 0.15s }
.drag-handle:hover { opacity: 1 }
.dragging { opacity: 0.3 }
.drag-over .el-card { border-color: var(--c-blue) !important; outline: 2px solid var(--c-blue); outline-offset: -2px; background: var(--c-blue-soft) !important }
</style>
