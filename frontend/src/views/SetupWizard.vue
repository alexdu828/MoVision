<script lang="ts">
/** settings 测试端点响应体。http 拦截器已解包 data，以类型谓词收窄到真实业务体
 *  （运行时即拦截器返回的 JSON 对象）。导出供 Settings 页三个测试端点复用。 */
export interface TestResult { success: boolean; message?: string; version?: string }
export function isTestResult(v: unknown): v is TestResult {
  return typeof v === 'object' && v !== null && typeof (v as TestResult).success === 'boolean'
}
</script>

<script setup lang="ts">
import { reactive, ref, onMounted, watch } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { useAuthStore } from '@/store/auth'
import http from '@/api/http'
import { errorMessage } from '@/utils/error'

interface SettingsFormPayload {
  zabbix_api_url?: string
  zabbix_api_timeout?: number
  zabbix_verify_ssl?: string
  zabbix_username?: string
  zabbix_password?: string
  zabbix_api_token?: string
  smtp_host?: string
  smtp_port?: number
  smtp_from?: string
  smtp_user?: string
  smtp_password?: string
  smtp_test_email?: string
  ai_enabled?: string
  ai_provider_preset?: string
  ai_api_url?: string
  ai_api_key?: string
  ai_model?: string
}

const router = useRouter()
const authStore = useAuthStore()

const active = ref(0)
const loading = ref(false)
const saving = ref(false)

const aiPresets: Record<string, { url: string; model: string }> = {
  deepseek: { url: 'https://api.deepseek.com', model: 'deepseek-chat' },
  openai: { url: 'https://api.openai.com/v1', model: 'gpt-4o' },
  qwen: { url: 'https://dashscope.aliyuncs.com/compatible-mode/v1', model: 'qwen-plus' },
  ollama: { url: 'http://localhost:11434/v1', model: 'qwen2.5:7b' },
}

const form = reactive({
  // Zabbix 连接（账号密码 或 API Token）
  zabbix_api_url: '',
  zabbix_api_timeout: 30,
  zabbix_verify_ssl: 'false',
  zabbix_username: 'Admin',
  zabbix_password: '',
  zabbix_api_token: '',
  // 邮箱（SMTP）
  smtp_host: '',
  smtp_port: 587,
  smtp_from: '',
  smtp_user: '',
  smtp_password: '',
  smtp_test_email: '',
  // AI（可选）
  ai_enabled: 'false',
  ai_provider_preset: 'deepseek',
  ai_api_url: 'https://api.deepseek.com',
  ai_api_key: '',
  ai_model: 'deepseek-chat',
})

onMounted(async () => {
  loading.value = true
  try {
    // http 拦截器已解包 response，直接消费返回对象（旧写法 res.data 恒空导致预填失效）
    const d = await http.get<unknown, SettingsFormPayload>('/settings')
    const secretMask = '******'
    form.zabbix_api_url = d.zabbix_api_url ?? ''
    form.zabbix_api_timeout = Number(d.zabbix_api_timeout ?? 30)
    form.zabbix_verify_ssl = d.zabbix_verify_ssl ?? 'false'
    form.zabbix_username = d.zabbix_username ?? 'Admin'
    form.zabbix_password = d.zabbix_password && d.zabbix_password !== secretMask ? d.zabbix_password : ''
    form.zabbix_api_token = d.zabbix_api_token && d.zabbix_api_token !== secretMask ? d.zabbix_api_token : ''
    form.smtp_host = d.smtp_host ?? ''
    form.smtp_port = Number(d.smtp_port ?? 587)
    form.smtp_from = d.smtp_from ?? ''
    form.smtp_user = d.smtp_user ?? ''
    form.smtp_password = d.smtp_password && d.smtp_password !== secretMask ? d.smtp_password : ''
    form.smtp_test_email = d.smtp_test_email ?? form.smtp_user ?? ''
    form.ai_enabled = d.ai_enabled ?? 'false'
    form.ai_provider_preset = d.ai_provider_preset ?? 'deepseek'
    form.ai_api_url = d.ai_api_url ?? aiPresets.deepseek.url
    form.ai_api_key = d.ai_api_key && d.ai_api_key !== secretMask ? d.ai_api_key : ''
    form.ai_model = d.ai_model ?? aiPresets.deepseek.model
  } catch {
    // 预填失败不影响向导，使用默认值
  } finally {
    loading.value = false
  }
})

function onAiPreset() {
  const p = aiPresets[form.ai_provider_preset]
  if (p) {
    form.ai_api_url = p.url
    form.ai_model = p.model
  }
}

async function saveAll() {
  const SECRET_MASK = '******'
  const payload: Record<string, string> = {
    zabbix_api_url: form.zabbix_api_url,
    zabbix_api_timeout: String(form.zabbix_api_timeout),
    zabbix_verify_ssl: form.zabbix_verify_ssl,
    zabbix_username: form.zabbix_username,
    zabbix_password: form.zabbix_password,
    zabbix_api_token: form.zabbix_api_token,
    smtp_host: form.smtp_host,
    smtp_port: String(form.smtp_port),
    smtp_from: form.smtp_from,
    smtp_user: form.smtp_user,
    smtp_password: form.smtp_password,
    smtp_test_email: form.smtp_test_email,
    ai_enabled: form.ai_enabled,
    ai_provider_preset: form.ai_provider_preset,
    ai_api_url: form.ai_api_url,
    ai_api_key: form.ai_api_key,
    ai_model: form.ai_model,
  }
  // 跳过空值与脱敏占位符：防止向导全量提交把已保存配置（含非密钥键）清空、
  // 或把「******」掩码写回存储；后端对密钥键同样视为“不修改”
  const body = Object.fromEntries(
    Object.entries(payload).filter(([, v]) => {
      const s = String(v ?? '').trim()
      return s !== '' && s !== SECRET_MASK
    }),
  )
  await http.put('/settings', body)
}


async function testZabbix() {
  loading.value = true
  try {
    const res = await http.post<unknown, TestResult>('/settings/test-zabbix', {
      api_url: form.zabbix_api_url,
      api_token: form.zabbix_api_token,
      username: form.zabbix_username,
      password: form.zabbix_password,
      verify_ssl: form.zabbix_verify_ssl,
      timeout: form.zabbix_api_timeout,
    })
    if (isTestResult(res) && res.success) {
      ElMessage.success('Zabbix 连接成功' + (res.version ? ` (${res.version})` : ''))
    } else {
      ElMessage.error('Zabbix 连接失败：' + (res.message || '未知错误'))
    }
  } catch (e: unknown) {
    ElMessage.error('Zabbix 连接失败：' + errorMessage(e))
  } finally {
    loading.value = false
  }
}

async function testSmtp() {
  if (!form.smtp_test_email) {
    ElMessage.warning('请先填写测试接收邮箱')
    return
  }
  loading.value = true
  try {
    const res = await http.post<unknown, TestResult>('/settings/test-smtp', {
      host: form.smtp_host,
      port: Number(form.smtp_port),
      from_addr: form.smtp_from,
      user: form.smtp_user,
      password: form.smtp_password,
      to_addr: form.smtp_test_email,
    })
    // 后端失败返回 200 + {success:false}，必须检查（与 Settings 页同口径）
    if (!isTestResult(res)) ElMessage.error('邮箱测试失败：响应格式异常')
    else if (res.success) ElMessage.success('测试邮件已发送')
    else ElMessage.error('邮箱测试失败：' + (res.message || '未知错误'))
  } catch (e: unknown) {
    ElMessage.error('邮箱测试失败：' + errorMessage(e))
  } finally {
    loading.value = false
  }
}

async function testAi() {
  if (form.ai_enabled !== 'true') {
    ElMessage.warning('请先开启 AI 配置')
    return
  }
  loading.value = true
  try {
    const res = await http.post<unknown, TestResult>('/settings/test-ai', {
      api_url: form.ai_api_url,
      api_key: form.ai_api_key,
      model: form.ai_model,
      temperature: 0.3,
      max_tokens: 1200,
      timeout: 30,
    })
    if (!isTestResult(res)) ElMessage.error('AI 校验失败：响应格式异常')
    else if (res.success) ElMessage.success('AI 配置校验通过')
    else ElMessage.error('AI 校验失败：' + (res.message || '未知错误'))
  } catch (e: unknown) {
    ElMessage.error('AI 校验失败：' + errorMessage(e))
  } finally {
    loading.value = false
  }
}

// ── 模型列表探测（与系统设置页同接口 /settings/ai-models；已存 Key 置空时后端回查）──
const aiModels = ref<string[]>([])
const aiModelsTried = ref(false)
const fetchingModels = ref(false)

async function fetchModels() {
  if (fetchingModels.value) return
  if (!form.ai_api_url) { ElMessage.warning('请先填写 API 地址'); return }
  fetchingModels.value = true
  try {
    const res = await http.post<unknown, { success?: boolean; models?: string[]; message?: string }>(
      '/settings/ai-models',
      { api_url: form.ai_api_url, api_key: form.ai_api_key },
    )
    if (res?.success && res.models?.length) {
      aiModels.value = res.models
      ElMessage.success(`已获取 ${res.models.length} 个模型`)
    } else {
      ElMessage.warning(res?.message || '网关不支持模型列表，请手动输入')
    }
  } catch (e: unknown) {
    ElMessage.warning('获取模型列表失败，请手动输入')
  } finally {
    fetchingModels.value = false
  }
}

function onModelVisible(open: boolean) {
  // 首次展开懒加载；已探测过（含失败）不再自动重复打扰，可点「获取模型列表」手动重试
  if (open && !aiModelsTried.value) {
    aiModelsTried.value = true
    fetchModels()
  }
}

// API 地址变化（切服务商/手动改）时缓存列表失效，允许重新探测
watch(() => form.ai_api_url, () => {
  aiModels.value = []
  aiModelsTried.value = false
})

async function nextStep() {
  saving.value = true
  try {
    await saveAll()
    active.value += 1
  } catch (e: unknown) {
    ElMessage.error('保存失败：' + errorMessage(e))
  } finally {
    saving.value = false
  }
}

function prevStep() {
  if (active.value > 0) active.value -= 1
}

async function finish() {
  saving.value = true
  try {
    await saveAll()
    await http.post('/settings/setup-complete')
    authStore.setNeedsSetup(false)
    if (authStore.mustChangePassword) router.push('/change-password')
    else router.push('/dashboard')
  } catch (e: unknown) {
    ElMessage.error('保存失败：' + errorMessage(e))
  } finally {
    saving.value = false
  }
}

async function skip() {
  saving.value = true
  try {
    await http.post('/settings/setup-complete')
    authStore.setNeedsSetup(false)
    if (authStore.mustChangePassword) router.push('/change-password')
    else router.push('/dashboard')
  } catch (e: unknown) {
    ElMessage.error('操作失败：' + errorMessage(e))
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <div class="wizard-wrap">
    <el-card class="wizard-card" shadow="never" v-loading="loading">
      <div class="wizard-header">
        <h1>欢迎使用 Zabbix 智能巡检</h1>
        <p class="sub">首次使用，请完成基础配置后开始使用系统。Zabbix 连接与邮箱为推荐配置，AI 为可选项。</p>
      </div>

      <el-steps :active="active" align-center finish-status="success" class="wizard-steps">
        <el-step title="Zabbix 连接" />
        <el-step title="邮箱通知" />
        <el-step title="AI 配置（可选）" />
      </el-steps>

      <!-- 步骤 1：Zabbix 连接 -->
      <div v-show="active === 0" class="step-body">
        <el-alert
          type="info"
          :closable="false"
          show-icon
          title="支持两种方式：账号密码 或 仅填写 API Token（二选一即可）。"
          class="mb"
        />
        <el-form label-width="130px" label-position="right">
          <el-form-item label="Zabbix API 地址">
            <el-input v-model="form.zabbix_api_url" placeholder="http://127.0.0.1:8080/api_jsonrpc.php" />
          </el-form-item>
          <el-form-item label="超时(秒)">
            <el-input-number v-model="form.zabbix_api_timeout" :min="5" :max="120" />
          </el-form-item>
          <el-form-item label="SSL 校验">
            <el-switch v-model="form.zabbix_verify_ssl" active-value="true" inactive-value="false" />
          </el-form-item>
          <el-divider>方式一：账号密码</el-divider>
          <el-form-item label="用户名">
            <el-input v-model="form.zabbix_username" placeholder="默认 Admin" />
          </el-form-item>
          <el-form-item label="密码">
            <el-input v-model="form.zabbix_password" type="password" show-password placeholder="Zabbix 登录密码" />
          </el-form-item>
          <el-divider>方式二：API Token</el-divider>
          <el-form-item label="API Token">
            <el-input v-model="form.zabbix_api_token" placeholder="留空则使用上方账号密码" />
          </el-form-item>
          <el-form-item>
            <el-button type="primary" @click="testZabbix" :loading="loading">测试连接</el-button>
          </el-form-item>
        </el-form>
      </div>

      <!-- 步骤 2：邮箱 -->
      <div v-show="active === 1" class="step-body">
        <el-alert
          type="info"
          :closable="false"
          show-icon
          title="配置 SMTP 后，系统可将巡检报告通过邮件发送。"
          class="mb"
        />
        <el-form label-width="130px" label-position="right">
          <el-form-item label="SMTP 服务器">
            <el-input v-model="form.smtp_host" placeholder="smtp.example.com" />
          </el-form-item>
          <el-form-item label="SMTP 端口">
            <el-input-number v-model="form.smtp_port" :min="1" :max="65535" />
          </el-form-item>
          <el-form-item label="发件人邮箱">
            <el-input v-model="form.smtp_from" placeholder="patrol@example.com" />
          </el-form-item>
          <el-form-item label="SMTP 登录用户名">
            <el-input v-model="form.smtp_user" placeholder="通常为发件人邮箱" />
          </el-form-item>
          <el-form-item label="SMTP 密码/授权码">
            <el-input v-model="form.smtp_password" type="password" show-password placeholder="邮箱授权码或密码" />
          </el-form-item>
          <el-form-item label="接收测试邮件">
            <el-input v-model="form.smtp_test_email" placeholder="用于接收测试邮件的地址" />
          </el-form-item>
          <el-form-item>
            <el-button type="primary" @click="testSmtp" :loading="loading">发送测试邮件</el-button>
          </el-form-item>
        </el-form>
      </div>

      <!-- 步骤 3：AI -->
      <div v-show="active === 2" class="step-body">
        <el-alert
          type="warning"
          :closable="false"
          show-icon
          title="AI 为可选项。若暂不启用，可跳过本步；后续可在「系统设置」中开启。"
          class="mb"
        />
        <el-form label-width="130px" label-position="right">
          <el-form-item label="启用 AI">
            <el-switch v-model="form.ai_enabled" active-value="true" inactive-value="false" />
          </el-form-item>
          <template v-if="form.ai_enabled === 'true'">
            <el-form-item label="服务商">
              <el-select v-model="form.ai_provider_preset" @change="onAiPreset" style="width: 100%">
                <el-option label="DeepSeek" value="deepseek" />
                <el-option label="OpenAI" value="openai" />
                <el-option label="通义千问" value="qwen" />
                <el-option label="Ollama(本地)" value="ollama" />
              </el-select>
            </el-form-item>
            <el-form-item label="API 地址">
              <el-input v-model="form.ai_api_url" />
            </el-form-item>
            <el-form-item label="API Key">
              <el-input v-model="form.ai_api_key" type="password" show-password />
            </el-form-item>
            <el-form-item label="模型">
              <el-select
                v-model="form.ai_model"
                filterable
                allow-create
                default-first-option
                placeholder="选择或输入模型名称"
                :loading="fetchingModels"
                style="width: calc(100% - 118px)"
                @visible-change="onModelVisible"
              >
                <el-option v-for="m in aiModels" :key="m" :label="m" :value="m" />
              </el-select>
              <el-button size="small" style="margin-left: 8px" :loading="fetchingModels" @click="fetchModels">获取模型列表</el-button>
            </el-form-item>
            <el-form-item>
              <el-button type="primary" @click="testAi" :loading="loading">校验 AI</el-button>
            </el-form-item>
          </template>
        </el-form>
      </div>

      <div class="wizard-footer">
        <el-button v-if="active > 0" @click="prevStep">上一步</el-button>
        <el-button link type="info" @click="skip">跳过向导</el-button>
        <div class="footer-right">
          <el-button v-if="active < 2" type="primary" @click="nextStep" :loading="saving">下一步</el-button>
          <el-button v-else type="success" @click="finish" :loading="saving">完成并进入系统</el-button>
        </div>
      </div>
    </el-card>
  </div>
</template>

<style scoped>
.wizard-wrap {
  min-height: 100dvh;
  display: flex;
  align-items: center;
  justify-content: center;
  background: var(--c-bg);
  padding: 24px;
}
.wizard-card {
  width: 720px;
  max-width: 100%;
  border-radius: 0;
}
.wizard-header h1 {
  margin: 0 0 6px;
  font-family: 'IBM Plex Sans', 'MiSans', sans-serif;
  font-size: 20px;
  line-height: 28px;
  font-weight: 600;
  letter-spacing: 0;
  color: var(--c-heading);
}
.wizard-header .sub {
  margin: 0 0 8px;
  color: var(--c-text-sub);
  font-size: 14px;
}
.wizard-steps {
  margin: 16px 0 8px;
}
.step-body {
  min-height: 280px;
  padding-top: 8px;
}
.mb {
  margin-bottom: 16px;
}
.wizard-footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-top: 16px;
  border-top: 1px solid var(--c-border);
  padding-top: 16px;
}
.footer-right {
  display: flex;
  gap: 8px;
}
</style>
