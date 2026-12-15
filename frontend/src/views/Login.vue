<template>
  <section class="login-view" aria-labelledby="loginTitle">
    <div class="login-panel">
      <header class="login-top">
        <a class="brand" href="#" @click.prevent="accountEl?.focus()" aria-label="Zabbix 智能巡检系统">
          <svg class="brand-logo" viewBox="0 0 32 32" aria-hidden="true"><rect width="32" height="32" fill="#0f62fe"/><path d="M16 6.2l7.4 4.3v8.9L16 23.8l-7.4-4.4v-8.9L16 6.2z" fill="none" stroke="#fff" stroke-width="2"/><circle cx="16" cy="15" r="2.6" fill="#fff"/></svg>
          <span class="brand-text"><strong>Zabbix 智能巡检系统</strong><span>ZABBIX OPS</span></span>
        </a>
        <div class="login-top-right">
          <button type="button" class="text-link" @click="onLang">简体中文</button>
          <button type="button" class="text-link" @click="onHelp">帮助</button>
        </div>
      </header>

      <div class="login-content">
        <div class="login-inner">
          <p class="eyebrow"><span class="eyebrow-mark"></span>ACCOUNT LOGIN <span class="slash">/</span> 账号登录</p>
          <h1 id="loginTitle">登录 Zabbix</h1>
          <p class="lead">使用巡检账号登录，进入智能巡检工作台。</p>

          <form novalidate autocomplete="on" @submit.prevent="handleSubmit">
            <div class="field" :class="{ 'has-error': !!errors.account }">
              <label for="account">账号</label>
              <div class="input-wrap">
                <svg class="input-ico" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" aria-hidden="true"><circle cx="8" cy="5.4" r="2.7"/><path d="M2.9 13.4c.8-2.4 2.8-3.7 5.1-3.7s4.3 1.3 5.1 3.7"/></svg>
                <input
                  id="account"
                  name="account"
                  ref="accountEl"
                  v-model.trim="form.username"
                  type="text"
                  autocomplete="username"
                  placeholder="请输入账号"
                  :disabled="busy"
                  :aria-invalid="!!errors.account"
                  aria-describedby="accountError"
                  spellcheck="false"
                  @input="errors.account = ''"
                />
              </div>
              <p id="accountError" class="field-error" role="alert" v-show="!!errors.account">{{ errors.account }}</p>
            </div>

            <div class="field" :class="{ 'has-error': !!errors.password }">
              <label for="password">密码</label>
              <div class="input-wrap">
                <svg class="input-ico" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" aria-hidden="true"><rect x="3.5" y="7" width="9" height="6.5"/><path d="M5.5 7V5.2a2.5 2.5 0 0 1 5 0V7"/></svg>
                <input
                  id="password"
                  name="password"
                  ref="passwordEl"
                  v-model="form.password"
                  :type="showPassword ? 'text' : 'password'"
                  autocomplete="current-password"
                  placeholder="请输入密码"
                  :disabled="busy"
                  :aria-invalid="!!errors.password"
                  aria-describedby="passwordError"
                  spellcheck="false"
                  @input="errors.password = ''"
                />
                <button
                  type="button"
                  class="input-action"
                  :aria-label="showPassword ? '隐藏密码' : '显示密码'"
                  :aria-pressed="showPassword"
                  :disabled="busy"
                  @click="togglePassword"
                >
                  <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" aria-hidden="true"><path d="M1.5 8s2.4-4 6.5-4 6.5 4 6.5 4-2.4 4-6.5 4S1.5 8 1.5 8z"/><circle cx="8" cy="8" r="1.8"/><path v-if="showPassword" d="M2.2 2.2l11.6 11.6"/></svg>
                </button>
              </div>
              <p id="passwordError" class="field-error" role="alert" v-show="!!errors.password">{{ errors.password }}</p>
            </div>

            <div class="form-row">
              <label class="checkbox">
                <input v-model="remember" type="checkbox" />
                <span class="box"><svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M3 8.4l3.1 3.1L13 4.7"/></svg></span>
                <span>记住账号</span>
              </label>
              <button type="button" class="link-btn" :aria-expanded="forgotOpen" aria-controls="forgotNote" @click="forgotOpen = !forgotOpen">忘记密码？</button>
            </div>
            <div class="info-strip" id="forgotNote" v-show="forgotOpen">系统未开通自助重置密码，请联系系统管理员重置账号密码。</div>

            <button
              id="loginBtn"
              ref="loginBtnEl"
              type="submit"
              class="btn btn-primary btn-login"
              :class="{ 'is-loading': phase === 'loading', 'is-success': phase === 'success' }"
              :disabled="busy"
            >
              <span class="btn-label"><span class="spinner" aria-hidden="true"></span><span>{{ btnLabel }}</span></span>
              <span class="btn-icon" aria-hidden="true">
                <svg v-if="phase === 'success'" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="2"><path d="M3 8.4l3.1 3.1L13 4.7"/></svg>
                <svg v-else viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6"><path d="M2.5 8h10.5M9 4l4 4-4 4"/></svg>
              </span>
            </button>

            <div class="login-steps" v-show="showSteps">
              <div v-for="(label, i) in STEP_LABELS" :key="label" class="login-step" :class="stepClass(i)">
                <span class="step-dot"></span><span>{{ label }}</span>
              </div>
            </div>
            <div class="sr-only" aria-live="polite">{{ liveText }}</div>

            <div v-if="defaultCred" class="demo-strip">
              <div class="demo-copy"><span class="tag tag-blue mono">INIT</span><span>首次登录请使用初始账号，登录成功后将强制修改密码</span></div>
              <button type="button" class="link-btn" :disabled="busy" @click="fillInitial">填入初始账号</button>
            </div>
          </form>

          <p class="legal">登录即表示同意 <a href="#" class="legal-link" @click.prevent="onLegal">平台使用协议</a> 与 <a href="#" class="legal-link" @click.prevent="onLegal">隐私政策</a></p>
        </div>
      </div>

      <footer class="login-foot">
        <span>© 2026 Zabbix 智能巡检系统</span>
        <span class="mono">PATROL v1.10.0</span>
      </footer>
    </div>

    <aside class="visual-panel" aria-hidden="true">
      <header class="visual-head">
        <div class="visual-title"><span class="square-dot"></span><span>实时巡检预览</span></div>
        <span class="mono visual-meta">FILM PREVIEW / 14S LOOP</span>
      </header>

      <div class="visual-stage">
        <canvas ref="filmCanvas" class="preview-canvas" role="img" aria-label="Zabbix 智能巡检流程动效预览：登录、巡检台、拓扑诊断与报告"></canvas>
      </div>

      <footer class="visual-foot">
        <div class="visual-caption">
          <span class="visual-index">/ 14s</span>
          <p>循环播放与演示影片一致的巡检流程动效：登录 → 巡检台 → 拓扑诊断 → 报告（演示数据）。</p>
        </div>
        <div class="visual-foot-meta"><span>DEMO LOOP</span><span>8PX GRID</span><span>CARBON / IBM STYLE</span></div>
      </footer>
    </aside>
  </section>
</template>

<script setup lang="ts">
import { ref, reactive, onMounted, onBeforeUnmount, nextTick } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { useAuthStore } from '@/store/auth'
import http from '@/api/http'
import { createLoginFilm } from '@/components/login/LoginFilm'

interface FilmHandle {
  start(): void
  stop(): void
  redraw(): void
  destroy(): void
}

const router = useRouter()
const authStore = useAuthStore()

const STORE_REMEMBER = 'patrol_remember_account'
const STORE_ACCOUNT = 'patrol_saved_account'
const STEP_LABELS = ['身份校验', '工作区加载', '巡检数据同步']

const reduceMotion = !!window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches
/** 设计稿时间轴按系统「减少动态效果」偏好缩放至 20% */
function d(ms: number) { return reduceMotion ? Math.max(1, Math.round(ms * 0.2)) : ms }

const form = reactive({ username: '', password: '' })
const errors = reactive({ account: '', password: '' })
const showPassword = ref(false)
const remember = ref(true)
const forgotOpen = ref(false)
const busy = ref(false)
const phase = ref<'idle' | 'loading' | 'success'>('idle')
const btnLabel = ref('登录')
const showSteps = ref(false)
const stepIndex = ref(0)
const stepsDone = ref(false)
const liveText = ref('')
// 初始账密提示（公开接口；仅种子密码仍有效时返回，改密后消失）
const defaultCred = ref<{ username: string; password: string } | null>(null)

const accountEl = ref<HTMLInputElement | null>(null)
const passwordEl = ref<HTMLInputElement | null>(null)
const loginBtnEl = ref<HTMLButtonElement | null>(null)
const filmCanvas = ref<HTMLCanvasElement | null>(null)
let film: FilmHandle | null = null
let timers: number[] = []

function stepClass(i: number) {
  if (stepsDone.value || i < stepIndex.value) return 'is-done'
  if (i === stepIndex.value && phase.value === 'loading') return 'is-active'
  return ''
}

function clearTimers() {
  timers.forEach((t) => clearTimeout(t))
  timers = []
}

function focusFirstError() {
  if (errors.account) accountEl.value?.focus()
  else if (errors.password) passwordEl.value?.focus()
}

async function togglePassword() {
  showPassword.value = !showPassword.value
  await nextTick()
  passwordEl.value?.focus()
}

function fillInitial() {
  if (busy.value || !defaultCred.value) return
  form.username = defaultCred.value.username
  form.password = defaultCred.value.password
  showPassword.value = false
  remember.value = true
  errors.account = ''
  errors.password = ''
  ElMessage.success('已填入初始账号，首次登录成功后将强制修改密码')
  loginBtnEl.value?.focus()
}

function onLang() {
  ElMessage.info('当前界面语言：简体中文')
}
function onHelp() {
  ElMessage.info('使用初始账号登录时，首次登录将强制修改密码；忘记密码请联系系统管理员。')
}
function onLegal() {
  ElMessage.info('「平台使用协议」与「隐私政策」页面尚未接入，请联系管理员获取。')
}

function persistRemember() {
  try {
    if (remember.value) {
      localStorage.setItem(STORE_REMEMBER, '1')
      localStorage.setItem(STORE_ACCOUNT, form.username.trim())
    } else {
      localStorage.removeItem(STORE_REMEMBER)
      localStorage.removeItem(STORE_ACCOUNT)
    }
  } catch { /* 隐私模式等场景忽略 */ }
}

function routeAfterLogin() {
  persistRemember()
  // 强制首登改密优先于配置向导：向导页需调认证接口，未改密前会被后端 403 拦截
  if (authStore.mustChangePassword) router.push('/change-password')
  else if (authStore.needsSetup) router.push('/setup-wizard')
  else router.push('/dashboard')
}

async function handleSubmit() {
  if (busy.value) return
  errors.account = form.username.trim() ? '' : '请输入账号'
  errors.password = form.password ? '' : '请输入密码'
  if (errors.account || errors.password) {
    focusFirstError()
    return
  }

  busy.value = true
  phase.value = 'loading'
  btnLabel.value = '正在验证身份…'
  liveText.value = '正在验证身份'
  stepIndex.value = 0
  stepsDone.value = false
  showSteps.value = true
  forgotOpen.value = false
  errors.account = ''
  errors.password = ''

  // 设计稿步骤时间轴（820/1480ms 推进）与真实认证请求并行
  timers.push(window.setTimeout(() => {
    stepIndex.value = 1
    btnLabel.value = '正在加载工作区…'
    liveText.value = '身份校验完成，正在加载工作区'
  }, d(820)))
  timers.push(window.setTimeout(() => {
    stepIndex.value = 2
    btnLabel.value = '正在同步巡检数据…'
    liveText.value = '正在同步巡检数据'
  }, d(1480)))

  const startedAt = performance.now()
  let apiOk = false
  let apiError = ''
  try {
    await authStore.login({ username: form.username.trim(), password: form.password })
    apiOk = true
  } catch (err: any) {
    apiError = err?.response?.data?.detail || '登录失败，请检查账号密码'
  }

  if (!apiOk) {
    clearTimers()
    busy.value = false
    phase.value = 'idle'
    showSteps.value = false
    btnLabel.value = '登录'
    liveText.value = ''
    errors.password = apiError
    passwordEl.value?.focus()
    return
  }

  // 成功态最早出现在时间轴 2080ms（设计稿编排）；API 更慢时等待返回再进入，不虚假报成功
  const elapsed = performance.now() - startedAt
  const waitSuccess = Math.max(0, d(2080) - elapsed)
  timers.push(window.setTimeout(() => {
    stepsDone.value = true
    phase.value = 'success'
    btnLabel.value = '登录成功'
    liveText.value = '登录成功，正在进入智能巡检台'
  }, waitSuccess))
  timers.push(window.setTimeout(routeAfterLogin, Math.max(waitSuccess + 420, d(2500))))
}

onMounted(async () => {
  document.title = '登录 · Zabbix 智能巡检系统'
  try {
    const res: any = await http.get('/auth/default-credentials')
    if (res?.available) defaultCred.value = { username: res.username, password: res.password }
  } catch { /* 提示属增强，获取失败不影响登录 */ }
  try {
    if (localStorage.getItem(STORE_REMEMBER) === '0') remember.value = false
    const saved = localStorage.getItem(STORE_ACCOUNT)
    if (saved && remember.value) form.username = saved
  } catch { /* ignore */ }
  if (filmCanvas.value) film = createLoginFilm(filmCanvas.value) as FilmHandle
})

onBeforeUnmount(() => {
  clearTimers()
  film?.destroy()
  film = null
  document.title = 'Zabbix 智能巡检系统'
})
</script>

<style scoped>
/* ── 设计 token：light = 设计稿原值（与项目 Carbon light token 同值）；dark = 项目 Carbon dark 映射 ── */
.login-view {
  --lv-ink: #161616;          /* gray-100 */
  --lv-ink-2: #393939;        /* gray-80 */
  --lv-ink-sub: #525252;      /* gray-70 */
  --lv-ink-muted: #6f6f6f;    /* gray-60 */
  --lv-ink-faint: #8d8d8d;    /* gray-50 */
  --lv-line: #c6c6c6;         /* gray-30 */
  --lv-line-soft: #e0e0e0;    /* gray-20 */
  --lv-dot: #a8a8a8;          /* gray-40 */
  --lv-surface: #ffffff;      /* white */
  --lv-surface-2: #f4f4f4;    /* gray-10 */
  --lv-surface-hover: #e8e8e8;/* gray-hover */
  --lv-blue: #0f62fe;         /* blue-60 主按钮填充，双主题不变 */
  --lv-blue-70: #0043ce;
  --lv-blue-80: #002d9c;
  --lv-blue-10: #edf5ff;      /* blue-10 底 */
  --lv-blue-ink: #002d9c;     /* tag-blue 文字 */
  --lv-accent: #0f62fe;       /* 图形/链接强调（dark 切 Blue 40） */
  --lv-accent-hover: #0043ce;
  --lv-red: #da1e28;
  --lv-green: #198038;
  --lv-green-ink: #0e6027;
  --lv-font-sans: 'IBM Plex Sans', 'MiSans', 'PingFang SC', 'Hiragino Sans GB', 'Microsoft YaHei', sans-serif;
  --lv-font-mono: 'IBM Plex Mono', 'SFMono-Regular', Menlo, Consolas, monospace;

  display: grid;
  grid-template-columns: minmax(520px, 44%) minmax(0, 1fr);
  min-height: 100vh;
  min-height: 100dvh;
  background: var(--lv-surface);
  color: var(--lv-ink);
  font-family: var(--lv-font-sans);
}

[data-theme='dark'] .login-view {
  --lv-ink: #f4f4f4;
  --lv-ink-2: #e0e0e0;
  --lv-ink-sub: #c6c6c6;
  --lv-ink-muted: #8d8d8d;
  --lv-ink-faint: #8d8d8d;
  --lv-line: #525252;
  --lv-line-soft: #393939;
  --lv-dot: #a8a8a8;
  --lv-surface: #262626;      /* g90 面板 */
  --lv-surface-2: #161616;    /* g100 输入/视觉面板底 */
  --lv-surface-hover: #333333;
  --lv-blue-10: #1f3350;
  --lv-blue-ink: #78a9ff;
  --lv-accent: #78a9ff;       /* Carbon dark interactive */
  --lv-accent-hover: #a6c8ff;
  --lv-red: #fa4d56;
  --lv-green: #42be65;
  --lv-green-ink: #42be65;
}

.login-view *, .login-view *::before, .login-view *::after { box-sizing: border-box; }
.login-view button, .login-view input { font-family: inherit; }

/* ---------- atoms ---------- */
.mono { font-family: var(--lv-font-mono); letter-spacing: .02em; }
.sr-only { position: absolute !important; width: 1px; height: 1px; padding: 0; margin: -1px; overflow: hidden; clip: rect(0 0 0 0); white-space: nowrap; border: 0; }
.btn { display: inline-flex; align-items: center; justify-content: center; gap: 8px; min-height: 48px; padding: 0 18px; border: 1px solid transparent; border-radius: 0; font-size: 14px; line-height: 1; font-weight: 500; letter-spacing: .01em; text-decoration: none; white-space: nowrap; user-select: none; transition: background-color .15s ease, border-color .15s ease, color .15s ease; }
.btn svg { width: 16px; height: 16px; flex-shrink: 0; }
.btn-primary { background: var(--lv-blue); color: #fff; }
.btn-primary:hover { background: var(--lv-blue-70); color: #fff; }
.btn-primary:active { background: var(--lv-blue-80); }
.btn:disabled { background: var(--lv-line-soft); border-color: transparent; color: var(--lv-ink-faint); }
.btn:focus-visible { outline: 2px solid var(--lv-accent); outline-offset: 2px; }
.btn-primary:focus-visible { outline-color: var(--lv-ink); }
.spinner { width: 16px; height: 16px; border: 2px solid rgba(255, 255, 255, .35); border-top-color: #fff; border-radius: 50%; animation: spin .75s linear infinite; flex-shrink: 0; display: inline-block; }
.tag { display: inline-flex; align-items: center; justify-content: center; gap: 4px; padding: 1px 7px; min-height: 20px; border-radius: 0; font-size: 11px; font-weight: 500; line-height: 1.5; letter-spacing: .02em; white-space: nowrap; vertical-align: middle; }
.tag.mono { font-family: var(--lv-font-mono); font-weight: 400; letter-spacing: .04em; }
.tag-blue { background: var(--lv-blue-10); color: var(--lv-blue-ink); }
.link-btn { border: 0; background: none; padding: 0; color: var(--lv-accent); font-size: 12px; font-weight: 500; white-space: nowrap; text-underline-offset: 2px; cursor: pointer; }
.link-btn:hover { color: var(--lv-accent-hover); text-decoration: underline; }
.link-btn:focus-visible { outline: 2px solid var(--lv-accent); outline-offset: 3px; }
.link-btn:disabled { color: var(--lv-ink-faint); cursor: not-allowed; }

/* ---------- Login ---------- */
.login-panel { display: flex; flex-direction: column; min-width: 0; padding: 28px 40px 22px; background: var(--lv-surface); }
.login-top { display: flex; align-items: center; justify-content: space-between; gap: 16px; }
.brand { display: inline-flex; align-items: center; gap: 10px; color: var(--lv-ink); text-decoration: none; }
.brand:hover { text-decoration: none; }
.brand-logo { width: 28px; height: 28px; flex-shrink: 0; }
.brand-text { display: flex; flex-direction: column; line-height: 1.15; }
.brand-text strong { font-size: 14px; font-weight: 600; letter-spacing: .01em; }
.brand-text span { margin-top: 3px; font-family: var(--lv-font-mono); font-size: 9px; letter-spacing: .14em; color: var(--lv-ink-muted); }
.login-top-right { display: flex; align-items: center; gap: 12px; color: var(--lv-ink-muted); }
.text-link { border: 0; background: none; padding: 0; font-size: 12px; line-height: 1.5; color: var(--lv-ink-sub); cursor: pointer; }
.text-link:hover { color: var(--lv-ink); text-decoration: underline; }
.text-link:focus-visible { outline: 2px solid var(--lv-accent); outline-offset: 3px; }

.login-content { flex: 1; display: flex; align-items: center; padding: 40px 0 32px; }
.login-inner { width: 100%; max-width: 420px; margin: 0 auto; }
.eyebrow { display: flex; align-items: center; gap: 8px; margin: 0 0 22px; font-family: var(--lv-font-mono); font-size: 11px; line-height: 1.4; letter-spacing: .12em; color: var(--lv-ink-muted); text-transform: uppercase; }
.eyebrow-mark { display: inline-block; width: 6px; height: 6px; background: var(--lv-accent); flex-shrink: 0; }
.eyebrow .slash { color: var(--lv-line); }
.login-inner h1 { margin: 0; font-size: clamp(40px, 3.7vw, 56px); font-weight: 300; line-height: 1.1; letter-spacing: -.025em; color: var(--lv-ink); }
.login-inner .lead { margin: 14px 0 30px; font-size: 15px; line-height: 1.65; color: var(--lv-ink-sub); max-width: 34ch; }

.field { margin-bottom: 20px; }
.field label { display: block; margin-bottom: 6px; font-size: 12px; font-weight: 500; line-height: 1.4; letter-spacing: .02em; color: var(--lv-ink-sub); }
.input-wrap { position: relative; display: flex; align-items: center; background: var(--lv-surface-2); border-bottom: 2px solid transparent; transition: background-color .15s ease, border-color .15s ease; }
.input-wrap:hover { background: var(--lv-surface-hover); }
.input-wrap:focus-within { background: var(--lv-surface-2); border-bottom-color: var(--lv-accent); }
.field.has-error .input-wrap { border-bottom-color: var(--lv-red); }
.field.has-error .input-wrap:hover { background: var(--lv-surface-2); }
.input-ico { position: absolute; left: 14px; top: 50%; width: 16px; height: 16px; transform: translateY(-50%); color: var(--lv-ink-muted); pointer-events: none; transition: color .15s ease; }
.input-wrap:focus-within .input-ico { color: var(--lv-ink); }
.field.has-error .input-ico { color: var(--lv-red); }
.input-wrap input { width: 100%; height: 52px; padding: 0 46px 0 42px; border: 0; outline: none; background: transparent; font-size: 15px; line-height: 1.4; color: var(--lv-ink); caret-color: var(--lv-accent); }
.input-wrap input::placeholder { color: var(--lv-ink-muted); opacity: 1; }
.input-wrap input:disabled { color: var(--lv-ink-muted); -webkit-text-fill-color: var(--lv-ink-muted); opacity: 1; cursor: not-allowed; }
.input-action { position: absolute; right: 0; top: 0; width: 44px; height: 100%; display: grid; place-items: center; border: 0; background: transparent; color: var(--lv-ink-muted); cursor: pointer; }
.input-action:hover { background: var(--lv-line-soft); color: var(--lv-ink); }
.input-action:focus-visible { outline: 2px solid var(--lv-accent); outline-offset: -4px; }
.input-action:disabled { cursor: not-allowed; }
.input-action svg { width: 18px; height: 18px; }
.field-error { display: flex; align-items: flex-start; gap: 6px; margin: 6px 0 0; font-size: 12px; line-height: 1.45; color: var(--lv-red); }
.field-error::before { content: ""; width: 5px; height: 5px; margin-top: 5px; background: var(--lv-red); flex-shrink: 0; }

.form-row { display: flex; align-items: center; justify-content: space-between; gap: 16px; margin: 2px 0 20px; }
.checkbox { position: relative; display: inline-flex; align-items: center; gap: 9px; font-size: 13px; line-height: 1.4; color: var(--lv-ink-sub); cursor: pointer; user-select: none; }
.checkbox input { position: absolute; left: 0; top: 50%; width: 16px; height: 16px; margin: 0; transform: translateY(-50%); opacity: 0; cursor: pointer; }
.checkbox .box { width: 16px; height: 16px; display: grid; place-items: center; flex-shrink: 0; background: var(--lv-surface); border: 1px solid var(--lv-ink-faint); transition: background-color .12s ease, border-color .12s ease; }
.checkbox .box svg { width: 12px; height: 12px; color: #fff; opacity: 0; }
.checkbox input:checked + .box { background: var(--lv-blue); border-color: var(--lv-blue); }
.checkbox input:checked + .box svg { opacity: 1; }
.checkbox:hover .box { border-color: var(--lv-ink); }
.checkbox input:focus-visible + .box { outline: 2px solid var(--lv-accent); outline-offset: 2px; }

.info-strip { margin: -2px 0 18px; padding: 10px 12px; background: var(--lv-blue-10); border-left: 2px solid var(--lv-accent); font-size: 12px; line-height: 1.6; color: var(--lv-ink-2); }

.btn-login { position: relative; width: 100%; height: 52px; min-height: 52px; justify-content: space-between; padding: 0 18px 0 20px; overflow: hidden; font-size: 15px; cursor: pointer; }
.btn-login .btn-label { display: inline-flex; align-items: center; gap: 9px; }
.btn-login .btn-icon { display: inline-flex; transition: transform .18s ease; }
.btn-login:hover:not(:disabled) .btn-icon { transform: translateX(4px); }
.btn-login.is-loading:disabled, .btn-login.is-success:disabled { background: var(--lv-blue-70); color: #fff; cursor: progress; border-color: transparent; }
.btn-login.is-loading { justify-content: flex-start; gap: 12px; }
.btn-login.is-loading .btn-icon { display: none; }
.btn-login.is-success .btn-icon { display: inline-flex; }
.btn-login.is-loading .spinner { display: block; }
.btn-login:not(.is-loading) .spinner { display: none; }
.btn-login.is-success { background: var(--lv-blue-80) !important; cursor: default; }
.btn-login.is-success:hover { background: var(--lv-blue-80); }

.login-steps { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 0; margin-top: 12px; padding-top: 12px; border-top: 1px solid var(--lv-line-soft); }
.login-step { display: flex; align-items: center; gap: 7px; min-width: 0; padding-right: 8px; font-size: 12px; line-height: 1.4; color: var(--lv-ink-muted); }
.step-dot { width: 6px; height: 6px; flex-shrink: 0; background: var(--lv-surface); border: 1px solid var(--lv-dot); }
.login-step.is-active { color: var(--lv-accent); font-weight: 500; }
.login-step.is-active .step-dot { background: var(--lv-accent); border-color: var(--lv-accent); animation: blink 1s steps(2) infinite; }
.login-step.is-done { color: var(--lv-green-ink); }
.login-step.is-done .step-dot { background: var(--lv-green); border-color: var(--lv-green); }

.demo-strip { display: flex; align-items: center; justify-content: space-between; gap: 12px; margin-top: 18px; padding: 10px 12px; background: var(--lv-surface-2); border-left: 2px solid var(--lv-line); }
.demo-copy { display: flex; align-items: center; gap: 8px; min-width: 0; font-size: 12px; line-height: 1.5; color: var(--lv-ink-sub); }
.legal { margin: 22px 0 0; font-size: 12px; line-height: 1.65; color: var(--lv-ink-muted); }
.legal a { color: var(--lv-ink-sub); text-decoration: underline; text-underline-offset: 2px; }
.legal a:hover { color: var(--lv-accent); }
.login-foot { display: flex; align-items: center; justify-content: space-between; gap: 16px; padding-top: 8px; font-size: 11px; line-height: 1.5; color: var(--lv-ink-muted); }
.login-foot .mono { font-size: 10px; letter-spacing: .08em; color: var(--lv-ink-faint); }

/* ---------- Login visual ---------- */
.visual-panel { position: relative; display: flex; flex-direction: column; min-width: 0; padding: 28px 32px 22px; overflow: hidden; background: var(--lv-surface-2); border-left: 1px solid var(--lv-line-soft); }
.visual-head { position: relative; z-index: 2; display: flex; align-items: center; justify-content: space-between; gap: 16px; }
.visual-title { display: inline-flex; align-items: center; gap: 8px; font-size: 13px; font-weight: 500; line-height: 1.4; color: var(--lv-ink); }
.square-dot { width: 6px; height: 6px; flex-shrink: 0; background: var(--lv-accent); }
.visual-meta { font-size: 10px; letter-spacing: .1em; color: var(--lv-ink-faint); }
.visual-stage { position: relative; flex: 1; min-height: 360px; margin: 18px -32px 14px; overflow: hidden; background: var(--lv-surface-2); }
.preview-canvas { position: absolute; inset: 0; display: block; width: 100%; height: 100%; }
.visual-foot { position: relative; z-index: 2; padding-top: 16px; border-top: 1px solid var(--lv-line-soft); }
.visual-caption { display: flex; align-items: flex-start; gap: 16px; min-height: 46px; }
.visual-index { flex-shrink: 0; padding-top: 2px; font-family: var(--lv-font-mono); font-size: 10px; letter-spacing: .1em; color: var(--lv-accent); }
.visual-caption p { margin: 0; max-width: 48ch; font-size: 14px; line-height: 1.65; color: var(--lv-ink-sub); }
.visual-foot-meta { display: flex; justify-content: space-between; gap: 12px; flex-wrap: wrap; font-family: var(--lv-font-mono); font-size: 9px; letter-spacing: .12em; color: var(--lv-ink-faint); }

@keyframes spin { to { transform: rotate(360deg); } }
@keyframes blink { 0%, 49% { opacity: 1; } 50%, 100% { opacity: 0; } }

/* ---------- Responsive ---------- */
@media (max-width: 1240px) {
  .login-view { grid-template-columns: minmax(460px, 46%) minmax(0, 1fr); }
  .visual-panel { padding: 24px 24px 20px; }
  .visual-stage { margin-left: -24px; margin-right: -24px; }
}
@media (max-width: 980px) {
  .login-view { grid-template-columns: minmax(0, 1fr); }
  .visual-panel { display: none; }
  .login-panel { min-height: 100vh; min-height: 100dvh; padding: 24px 32px 20px; }
  .login-content { padding: 32px 0 24px; }
  .login-inner { max-width: 460px; }
}

@media (prefers-reduced-motion: reduce) {
  .login-view *, .login-view *::before, .login-view *::after {
    animation-duration: .01ms !important;
    animation-iteration-count: 1 !important;
    transition-duration: .01ms !important;
    scroll-behavior: auto !important;
  }
}
</style>