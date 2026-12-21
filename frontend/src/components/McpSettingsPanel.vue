<template>
  <div class="mcp-panel">
    <div class="mcp-toolbar">
      <div>
        <h3 class="section-title settings-h3">MCP 服务</h3>
        <div class="form-hint">
          配置外部 MCP（Model Context Protocol）服务后，启用的服务会自动注入「故障分析 → 深入追问」链路，
          AI 可调用其工具查询实时数据。支持 stdio、Streamable HTTP 与 SSE 三种传输；保存后即时生效，应用重启后自动加载。
        </div>
      </div>
      <div class="mcp-toolbar-actions">
        <el-button size="small" :loading="loading" @click="loadList">
          <el-icon><Refresh /></el-icon>刷新
        </el-button>
        <el-button v-if="canManage" size="small" type="primary" @click="openCreate">
          <el-icon><Plus /></el-icon>新增 MCP 服务
        </el-button>
      </div>
    </div>

    <el-table :data="servers" v-loading="loading" stripe style="width: 100%" empty-text="尚未配置 MCP 服务">
      <el-table-column label="名称" min-width="190">
        <template #default="{ row }">
          <div class="mcp-name">
            <span class="mcp-name-text">{{ row.name }}</span>
            <el-tag size="small" :type="row.enabled ? 'success' : 'info'" effect="plain">
              {{ row.enabled ? '已启用' : '已停用' }}
            </el-tag>
          </div>
          <div v-if="row.description" class="mcp-desc">{{ row.description }}</div>
        </template>
      </el-table-column>
      <el-table-column label="传输方式" width="120">
        <template #default="{ row }">
          <el-tag size="small" effect="plain">{{ transportLabel(row.transport) }}</el-tag>
          <div class="mcp-sub">超时 {{ row.timeout }}s</div>
        </template>
      </el-table-column>
      <el-table-column label="连接信息" min-width="220">
        <template #default="{ row }">
          <div class="mcp-endpoint" :title="endpointText(row)">{{ endpointText(row) }}</div>
          <div class="mcp-sub">
            <template v-if="row.transport === 'stdio'">
              参数 {{ row.args.length }} 个 · 环境变量 {{ Object.keys(row.env).length }} 个
            </template>
            <template v-else>
              请求头 {{ Object.keys(row.headers).length }} 个（敏感值已隐藏）
            </template>
          </div>
        </template>
      </el-table-column>
      <el-table-column label="启用" width="86">
        <template #default="{ row }">
          <el-switch
            :model-value="row.enabled"
            :loading="togglingId === row.id"
            :disabled="!canManage"
            @change="toggleEnabled(row, Boolean($event))"
          />
        </template>
      </el-table-column>
      <el-table-column label="操作" width="200" fixed="right">
        <template #default="{ row }">
          <el-button
            link
            type="primary"
            size="small"
            :loading="testingId === row.id"
            @click="testServer(row)"
          >测试连接</el-button>
          <template v-if="canManage">
            <el-button link type="primary" size="small" @click="openEdit(row)">编辑</el-button>
            <el-button link type="danger" size="small" @click="removeServer(row)">删除</el-button>
          </template>
        </template>
      </el-table-column>
    </el-table>

    <el-dialog
      v-model="dialogVisible"
      :title="editingId ? '编辑 MCP 服务' : '新增 MCP 服务'"
      width="min(720px, 94vw)"
      destroy-on-close
    >
      <el-form label-width="110px" class="mcp-form" @submit.prevent>
        <el-form-item label="服务标识" required>
          <el-input v-model="editor.name" placeholder="如 ops-tools（字母/数字/下划线/连字符）" maxlength="100" />
          <div class="form-hint">作为工具名前缀（mcp__{标识}__{工具名}），保存后不可与其它服务重复</div>
        </el-form-item>
        <el-form-item label="说明">
          <el-input v-model="editor.description" placeholder="用途说明（可选）" maxlength="500" />
        </el-form-item>
        <el-form-item label="启用">
          <el-switch v-model="editor.enabled" />
          <span class="mcp-sub" style="margin-left: 8px">停用后不注入追问链路，但保留配置</span>
        </el-form-item>
        <el-form-item label="传输方式" required>
          <el-radio-group v-model="editor.transport">
            <el-radio-button value="stdio">stdio</el-radio-button>
            <el-radio-button value="http">Streamable HTTP</el-radio-button>
            <el-radio-button value="sse">SSE</el-radio-button>
          </el-radio-group>
        </el-form-item>

        <template v-if="editor.transport === 'stdio'">
          <el-form-item label="启动命令" required>
            <el-input v-model="editor.command" placeholder="如 npx / python / /usr/local/bin/mcp-server" />
          </el-form-item>
          <el-form-item label="启动参数">
            <el-input
              v-model="editor.argsText"
              type="textarea"
              :rows="3"
              placeholder="每行一个参数，例如：&#10;-m&#10;my_mcp_server"
            />
            <div class="form-hint">按行拆分为参数数组；包含空格的参数请写在同一行</div>
          </el-form-item>
          <el-form-item label="环境变量">
            <div class="kv-editor">
              <div v-for="(pair, idx) in editor.envRows" :key="idx" class="kv-row">
                <el-input v-model="pair.key" placeholder="变量名，如 API_TOKEN" class="kv-key" />
                <el-input v-model="pair.value" placeholder="变量值；敏感值显示 ******，留空保持不变" class="kv-val" />
                <el-button link type="danger" :icon="Delete" title="移除" @click="editor.envRows.splice(idx, 1)" />
              </div>
              <el-button size="small" @click="editor.envRows.push({ key: '', value: '' })">
                <el-icon><Plus /></el-icon>添加环境变量
              </el-button>
              <div class="form-hint">敏感键（token/secret/password/api_key 等）不回显明文；保持 ****** 或留空保留原值，删除该行即移除</div>
            </div>
          </el-form-item>
        </template>

        <template v-else>
          <el-form-item label="服务地址" required>
            <el-input v-model="editor.url" placeholder="https://mcp.example.com/mcp" />
            <div class="form-hint">地址中的敏感查询参数（token/key/secret 等）会脱敏显示；保持 ****** 即保留原值</div>
          </el-form-item>
          <el-form-item label="请求头">
            <div class="kv-editor">
              <div v-for="(pair, idx) in editor.headersRows" :key="idx" class="kv-row">
                <el-input v-model="pair.key" placeholder="请求头名，如 Authorization" class="kv-key" />
                <el-input v-model="pair.value" placeholder="请求头值；已保存值显示 ******，留空保持不变" class="kv-val" />
                <el-button link type="danger" :icon="Delete" title="移除" @click="editor.headersRows.splice(idx, 1)" />
              </div>
              <el-button size="small" @click="editor.headersRows.push({ key: '', value: '' })">
                <el-icon><Plus /></el-icon>添加请求头
              </el-button>
              <div class="form-hint">请求头值不回显明文；保持 ****** 或留空保留原值，删除该行即移除</div>
            </div>
          </el-form-item>
        </template>

        <el-form-item label="超时 (秒)">
          <el-input-number v-model="editor.timeout" :min="1" :max="300" />
          <span class="mcp-sub" style="margin-left: 8px">连接与工具调用超时</span>
        </el-form-item>

        <el-divider style="margin: 8px 0 14px" />
        <div class="dialog-test">
          <el-button size="small" :loading="testingForm" @click="testForm">
            <el-icon><VideoPlay /></el-icon>测试连接
          </el-button>
          <span class="mcp-sub">测试不会保存配置，将使用当前表单内容连接并列出工具</span>
        </div>
        <div v-if="formTestResult" class="test-result">
          <el-alert
            :type="formTestResult.success ? 'success' : 'error'"
            :closable="false"
            show-icon
            :title="`${formTestResult.success ? '✓' : '✗'} ${formTestResult.message}（${formTestResult.duration_ms} ms）`"
          />
          <div v-if="formTestResult.success && formTestResult.tools.length" class="tool-preview">
            <div class="tool-preview-title">发现工具（{{ formTestResult.tools.length }}）</div>
            <div v-for="tool in formTestResult.tools" :key="tool.openai_name" class="tool-item">
              <div class="tool-name">
                {{ tool.name }} <code>{{ tool.openai_name }}</code>
              </div>
              <div class="tool-desc">{{ tool.description || '暂无说明' }}</div>
            </div>
          </div>
          <div v-else-if="formTestResult.success" class="mcp-sub">服务未声明任何工具</div>
        </div>
      </el-form>
      <template #footer>
        <el-button @click="dialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="saveServer">保存</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="resultVisible" :title="`测试结果 - ${resultTitle}`" width="min(640px, 94vw)">
      <template v-if="savedResult">
        <el-alert
          :type="savedResult.success ? 'success' : 'error'"
          :closable="false"
          show-icon
          :title="`${savedResult.success ? '✓' : '✗'} ${savedResult.message}（${savedResult.duration_ms} ms）`"
        />
        <div v-if="savedResult.success && savedResult.tools.length" class="tool-preview">
          <div class="tool-preview-title">发现工具（{{ savedResult.tools.length }}）</div>
          <div v-for="tool in savedResult.tools" :key="tool.openai_name" class="tool-item">
            <div class="tool-name">
              {{ tool.name }} <code>{{ tool.openai_name }}</code>
            </div>
            <div class="tool-desc">{{ tool.description || '暂无说明' }}</div>
          </div>
        </div>
        <div v-else-if="savedResult.success" class="mcp-sub">服务未声明任何工具</div>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { Delete, Plus, Refresh, VideoPlay } from '@element-plus/icons-vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { mcpAPI } from '@/api/settings'
import { useAuthStore } from '@/store/auth'
import type { MCPServer, MCPServerPayload, MCPTestResult, MCPTransport } from '@/api/types'

interface KVRow {
  key: string
  value: string
}

const authStore = useAuthStore()
const canManage = computed(() => authStore.isAdmin)
const servers = ref<MCPServer[]>([])
const loading = ref(false)
const togglingId = ref<number | null>(null)
const testingId = ref<number | null>(null)
const saving = ref(false)
const testingForm = ref(false)
const dialogVisible = ref(false)
const editingId = ref<number | null>(null)
const formTestResult = ref<MCPTestResult | null>(null)
const resultVisible = ref(false)
const resultTitle = ref('')
const savedResult = ref<MCPTestResult | null>(null)

const editor = reactive({
  name: '',
  description: '',
  enabled: true,
  transport: 'stdio' as MCPTransport,
  command: '',
  argsText: '',
  url: '',
  headersRows: [] as KVRow[],
  envRows: [] as KVRow[],
  timeout: 30,
})

function errorText(e: unknown): string {
  const err = e as { response?: { data?: { detail?: string } }; message?: string }
  const detail = err?.response?.data?.detail
  if (Array.isArray(detail)) {
    return detail.map((d: { msg?: string }) => d.msg || '').filter(Boolean).join('；')
  }
  return detail || err?.message || '请求失败'
}

function transportLabel(t: string): string {
  if (t === 'stdio') return 'stdio'
  if (t === 'http') return 'HTTP'
  if (t === 'sse') return 'SSE'
  return t
}

function endpointText(row: MCPServer): string {
  if (row.transport === 'stdio') {
    return [row.command, ...(row.args || [])].filter(Boolean).join(' ') || '—'
  }
  return row.url || '—'
}

async function loadList() {
  loading.value = true
  try {
    servers.value = await mcpAPI.list()
  } catch {
    servers.value = []
  } finally {
    loading.value = false
  }
}

function resetEditor() {
  editor.name = ''
  editor.description = ''
  editor.enabled = true
  editor.transport = 'stdio'
  editor.command = ''
  editor.argsText = ''
  editor.url = ''
  editor.headersRows = []
  editor.envRows = []
  editor.timeout = 30
  formTestResult.value = null
}

function openCreate() {
  editingId.value = null
  resetEditor()
  dialogVisible.value = true
}

function openEdit(row: MCPServer) {
  editingId.value = row.id
  editor.name = row.name
  editor.description = row.description || ''
  editor.enabled = row.enabled
  editor.transport = row.transport
  editor.command = row.command || ''
  editor.argsText = (row.args || []).join('\n')
  editor.url = row.url || ''
  editor.headersRows = Object.entries(row.headers || {}).map(([key, value]) => ({ key, value }))
  editor.envRows = Object.entries(row.env || {}).map(([key, value]) => ({ key, value }))
  editor.timeout = Number(row.timeout) || 30
  formTestResult.value = null
  dialogVisible.value = true
}

function rowsToMap(rows: KVRow[], label: string): Record<string, string> {
  const out: Record<string, string> = {}
  for (const row of rows) {
    const key = (row.key || '').trim()
    const value = row.value ?? ''
    if (!key && !value) continue
    if (!key) throw new Error(`${label}键名不能为空`)
    if (key in out) throw new Error(`${label}键名「${key}」重复`)
    out[key] = value
  }
  return out
}

function buildPayload(): MCPServerPayload {
  const name = (editor.name || '').trim()
  if (!name) throw new Error('请填写服务标识')
  if (!/^[A-Za-z0-9][A-Za-z0-9_-]{0,99}$/.test(name)) {
    throw new Error('服务标识仅支持字母、数字、下划线和连字符，且以字母或数字开头')
  }
  const timeout = Number(editor.timeout) || 30
  const base: MCPServerPayload = {
    name,
    description: (editor.description || '').trim(),
    enabled: editor.enabled,
    transport: editor.transport,
    timeout,
  }
  if (editor.transport === 'stdio') {
    const command = (editor.command || '').trim()
    if (!command) throw new Error('stdio 模式必须填写启动命令')
    const args = (editor.argsText || '')
      .split(/\r?\n/)
      .map((s) => s.trim())
      .filter(Boolean)
    return {
      ...base,
      command,
      args,
      url: '',
      headers: {},
      env: rowsToMap(editor.envRows, '环境变量'),
    }
  }
  const url = (editor.url || '').trim()
  if (!url) throw new Error('HTTP/SSE 模式必须填写服务地址')
  let parsed: URL
  try {
    parsed = new URL(url)
  } catch {
    throw new Error('服务地址格式不合法')
  }
  if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') {
    throw new Error('服务地址必须以 http:// 或 https:// 开头')
  }
  return {
    ...base,
    command: '',
    args: [],
    url,
    headers: rowsToMap(editor.headersRows, '请求头'),
    env: {},
  }
}

async function saveServer() {
  let payload: MCPServerPayload
  try {
    payload = buildPayload()
  } catch (e) {
    ElMessage.warning((e as Error).message)
    return
  }
  saving.value = true
  try {
    if (editingId.value) {
      await mcpAPI.update(editingId.value, payload)
      ElMessage.success('MCP 服务已更新')
    } else {
      await mcpAPI.create(payload)
      ElMessage.success('MCP 服务已创建')
    }
    dialogVisible.value = false
    await loadList()
  } catch {
    /* 拦截器已统一提示 */
  } finally {
    saving.value = false
  }
}

async function toggleEnabled(row: MCPServer, enabled: boolean) {
  togglingId.value = row.id
  try {
    const payload: MCPServerPayload = {
      name: row.name,
      description: row.description || '',
      enabled,
      transport: row.transport,
      command: row.command || '',
      args: row.args || [],
      url: row.url || '',
      headers: row.headers || {},
      env: row.env || {},
      timeout: row.timeout,
    }
    await mcpAPI.update(row.id, payload)
    ElMessage.success(enabled ? '已启用，配置已生效' : '已停用，配置已生效')
    await loadList()
  } catch {
    /* 失败保持原状态 */
  } finally {
    togglingId.value = null
  }
}

async function removeServer(row: MCPServer) {
  try {
    await ElMessageBox.confirm(
      `确定删除 MCP 服务「${row.name}」？删除后追问链路将不再使用其工具。`,
      '删除确认',
      { type: 'warning', confirmButtonText: '删除', cancelButtonText: '取消' },
    )
  } catch {
    return
  }
  try {
    await mcpAPI.remove(row.id)
    ElMessage.success('MCP 服务已删除')
    await loadList()
  } catch {
    /* 拦截器已统一提示 */
  }
}

async function testForm() {
  let payload: MCPServerPayload
  try {
    payload = buildPayload()
  } catch (e) {
    ElMessage.warning((e as Error).message)
    return
  }
  testingForm.value = true
  formTestResult.value = null
  try {
    const res = await mcpAPI.test({ ...payload, ...(editingId.value ? { id: editingId.value } : {}) })
    formTestResult.value = res
    if (res.success) ElMessage.success(res.message)
    else ElMessage.warning(res.message)
  } catch (e) {
    formTestResult.value = {
      success: false,
      message: errorText(e),
      tools: [],
      duration_ms: 0,
    }
  } finally {
    testingForm.value = false
  }
}

async function testServer(row: MCPServer) {
  testingId.value = row.id
  resultTitle.value = row.name
  savedResult.value = null
  try {
    savedResult.value = await mcpAPI.testSaved(row.id)
  } catch (e) {
    savedResult.value = {
      success: false,
      message: errorText(e),
      tools: [],
      duration_ms: 0,
    }
  } finally {
    testingId.value = null
    resultVisible.value = true
  }
}

onMounted(() => {
  loadList()
})
</script>

<style scoped>
.mcp-panel { max-width: 1120px; }
.mcp-toolbar { display: flex; justify-content: space-between; align-items: flex-start; gap: 12px; flex-wrap: wrap; margin-bottom: 10px; }
.mcp-toolbar-actions { display: flex; gap: 8px; flex-shrink: 0; }
.settings-h3 { margin: 4px 0 8px !important; }
.form-hint { font-size: 12px; color: var(--c-text-muted); line-height: 1.6; margin-top: 4px; }
.mcp-name { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.mcp-name-text { font-weight: 600; word-break: break-all; }
.mcp-desc { font-size: 12px; color: var(--c-text-muted); margin-top: 2px; white-space: pre-wrap; word-break: break-word; }
.mcp-sub { font-size: 12px; color: var(--c-text-muted); line-height: 1.5; }
.mcp-endpoint { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 12px; word-break: break-all; line-height: 1.5; }
.mcp-form { max-width: 100%; }
.kv-editor { width: 100%; display: flex; flex-direction: column; gap: 8px; }
.kv-row { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.kv-key { flex: 1 1 160px; min-width: 120px; }
.kv-val { flex: 2 1 220px; min-width: 150px; }
.dialog-test { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; padding-left: 110px; }
.test-result { margin: 12px 0 0 110px; }
.tool-preview { margin-top: 12px; border: 1px solid var(--el-border-color-lighter); border-radius: 6px; padding: 10px 12px; display: flex; flex-direction: column; gap: 8px; }
.tool-preview-title { font-size: 13px; font-weight: 600; }
.tool-item { border-top: 1px dashed var(--el-border-color-lighter); padding-top: 8px; }
.tool-item:first-of-type { border-top: none; padding-top: 0; }
.tool-name { font-size: 13px; word-break: break-all; }
.tool-name code { font-size: 11px; color: var(--c-text-muted); margin-left: 4px; word-break: break-all; }
.tool-desc { font-size: 12px; color: var(--c-text-muted); line-height: 1.5; margin-top: 2px; word-break: break-word; }

@media (max-width: 640px) {
  .dialog-test { padding-left: 0; }
  .test-result { margin-left: 0; }
}
</style>
