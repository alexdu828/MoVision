<template>
  <div class="page-container">
    <PageHeader title="系统设置" />
    <el-alert type="info" :closable="false" show-icon style="margin-bottom:12px"
      title="系统级配置：Zabbix 系统凭据、显示设置、全局报告调度、通知渠道、AI 分析与 MCP 服务。各分页填写后需点击对应「保存」按钮才会落库，保存后即时生效。" />

    <el-tabs v-model="activeTab" class="settings-tabs">
      <!-- ⚙ 系统配置 -->
      <el-tab-pane name="config"><template #label><el-icon><Setting /></el-icon> 系统配置</template>
        <el-form label-width="140px" style="max-width: 700px">
          <h3 class="section-title settings-h3">Zabbix 系统凭据（后台任务）</h3>
          <div class="form-hint">
            此处配置<b>系统级 Zabbix 凭据</b>（API Token 或 用户名/密码），供<b>全部 Zabbix 操作</b>使用——包括手动新建巡检、查看报告等交互操作，以及定时巡检、计划报告、全局周/月报等后台任务（v1.9.0 起全局日报已下线）。
            后端所有调用均从此处读取凭据（API Token 优先，其次用户名/密码），与用户登录状态无关。
            请在下方填写凭据，以保证各项功能（尤其是后台定时任务）能正常连接 Zabbix；若此处为空或无效，连接状态将显示为「断开」。
          </div>
          <el-form-item label="API 地址">
            <el-input v-model="form.zabbix_api_url" placeholder="https://zabbix74-web:8443/api_jsonrpc.php" />
          </el-form-item>
          <el-form-item label="超时时间 (秒)">
            <el-input-number v-model="form.zabbix_api_timeout" :min="5" :max="120" />
          </el-form-item>
          <el-form-item label="启用 SSL 校验">
            <el-switch v-model="form.zabbix_verify_ssl" :active-value="'true'" :inactive-value="'false'" />
            <div style="font-size:12px;color:var(--el-text-color-secondary);line-height:1.5;margin-top:2px">
              自签证书请先在服务端配置 CA 证书 bundle（PATROL_ZABBIX_CA_BUNDLE，见部署 .env.example），否则开启后会因证书校验失败无法连接
            </div>
          </el-form-item>
          <el-divider style="margin:8px 0" />
          <h3 class="section-title settings-h3">认证方式</h3>
          <el-form-item label="用户名">
            <el-input v-model="form.zabbix_username" placeholder="专用只读账号（不建议内置 Admin）" />
          </el-form-item>
          <el-form-item label="密码">
            <template v-if="!editingPass">
              <span class="secret-status">{{ form.zabbix_password ? '●●●●●● (已设置)' : '未设置' }}</span>
              <el-button link size="small" @click="editingPass = true; form.zabbix_password = ''">{{ form.zabbix_password ? '修改' : '设置' }}</el-button>
            </template>
            <el-input v-else v-model="form.zabbix_password" type="password" placeholder="Zabbix 登录密码" show-password @blur="editingPass = false; if (!form.zabbix_password) form.zabbix_password = savedSecrets.zabbix_password" />
          </el-form-item>
          <el-form-item label="API Token">
            <template v-if="!editingToken">
              <span class="secret-status">{{ form.zabbix_api_token ? '●●●●●● (已设置)' : '未设置' }}</span>
              <el-button link size="small" @click="editingToken = true; form.zabbix_api_token = ''">{{ form.zabbix_api_token ? '修改' : '设置' }}</el-button>
            </template>
            <el-input v-else v-model="form.zabbix_api_token" type="password" placeholder="API Token" show-password @blur="editingToken = false; if (!form.zabbix_api_token) form.zabbix_api_token = savedSecrets.zabbix_api_token" />
          </el-form-item>
          <el-form-item label=" ">
            <el-button size="small" @click="testConnection" :loading="testing" :type="testResult === 'success' ? 'success' : testResult === 'fail' ? 'danger' : undefined">{{ testResult === 'success' ? '✓ 连接成功 ' + testInfo : testResult === 'fail' ? '✗ 连接失败' : '测试连接' }}</el-button>
          </el-form-item>

          <el-divider />
          <h3 class="section-title settings-h3">显示设置</h3>
          <el-form-item label="系统名称">
            <el-input v-model="form.system_title" placeholder="Sentinel" />
            <div style="color: var(--c-text-muted); font-size: 12px; margin-top: 4px">显示在侧边栏顶部的系统品牌名称</div>
          </el-form-item>
          <el-form-item label="系统 Logo">
            <div class="logo-edit">
              <el-upload
                class="logo-uploader"
                :show-file-list="false"
                accept="image/png,image/jpeg,image/gif,image/webp,image/svg+xml"
                :before-upload="beforeLogoUpload"
                :http-request="uploadLogo"
              >
                <el-button size="small" :loading="uploadingLogo">
                  <el-icon><UploadFilled /></el-icon> 上传图片
                </el-button>
              </el-upload>
              <span class="logo-sep">或</span>
              <el-input v-if="!isUploadedLogo" v-model="form.logo_url" placeholder="填写图片 URL" style="flex: 1" clearable />
              <el-tag v-else type="info" effect="plain">{{ isDataUrl ? '已选择本地图片（保存后生效）' : '已上传本地图片' }}</el-tag>
            </div>
            <div v-if="logoPreview" class="logo-preview">
              <div class="logo-preview-swatch is-light" aria-label="浅色主题预览">
                <img
                  :src="logoPreview"
                  class="logo-preview-img"
                  :class="{ 'is-dark-backdrop': logoBackdrop === 'dark' }"
                  alt="Logo 预览"
                />
              </div>
              <div class="logo-preview-swatch is-dark" aria-label="深色主题预览">
                <img
                  :src="logoPreview"
                  class="logo-preview-img"
                  :class="{ 'is-dark-backdrop': logoBackdrop === 'dark' }"
                  alt="Logo 预览"
                />
              </div>
              <span class="logo-preview-label">浅色 / 深色主题预览</span>
              <el-button link type="danger" size="small" @click="clearLogo">移除</el-button>
            </div>
            <div style="color: var(--c-text-muted); font-size: 12px; margin-top: 4px; line-height: 1.6">
              支持上传本地图片（PNG/JPG/GIF/WebP/SVG，≤200KB），上传后点击「保存设置」生效；也可直接填图片 URL。
              Logo 将用于侧栏顶部、登录页品牌区与浏览器 favicon；会自动选择深浅底衬以适配明暗主题。留空则使用默认图标。
            </div>
          </el-form-item>

          <el-divider />
          <el-form-item label="全局报告调度" class="sched-item">
            <div class="sched-grid">
              <!-- v1.9.0：全局日报已下线（每日报告由各汇总分析计划承担），仅调度全局周/月报 -->
              <div class="sched-row">
                <span class="sched-name">每日采集</span>
                <el-time-select v-model="sched.collect_time" start="00:00" step="00:05" end="23:55" style="width:110px" />
                <span class="sched-desc">每天定时采集全部启用模板，与报告发送解耦（默认 23:00）</span>
              </div>
              <div class="sched-row">
                <span class="sched-name">全局周报</span>
                <el-select v-model="sched.digest_weekly_day" style="width:90px">
                  <el-option v-for="(n, i) in ['周一','周二','周三','周四','周五','周六','周日']" :key="i" :value="String(i)" :label="n" />
                </el-select>
                <el-time-select v-model="sched.digest_weekly_time" start="00:00" step="00:05" end="23:55" style="width:110px" />
                <span class="sched-desc">汇总上一完整自然周的趋势分析</span>
              </div>
              <div class="sched-row">
                <span class="sched-name">全局月报</span>
                <el-select v-model="sched.digest_monthly_day" style="width:90px">
                  <el-option v-for="d in 28" :key="d" :value="String(d)" :label="d + ' 号'" />
                </el-select>
                <el-time-select v-model="sched.digest_monthly_time" start="00:00" step="00:05" end="23:55" style="width:110px" />
                <span class="sched-desc">汇总上一完整自然月（1~28 号可选）</span>
              </div>
              <div class="sched-actions">
                <el-button size="small" type="primary" :loading="savingSched" :disabled="settingsLoadFailed" :title="settingsLoadFailed ? '设置加载失败，请刷新页面重试' : undefined" @click="saveSchedule">保存报告调度</el-button>
                <span class="sched-desc">保存后即时生效（自动重注册调度）；仅影响全局综合报告，计划报告时间在各计划里配置</span>
              </div>
            </div>
          </el-form-item>

          <el-divider />
          <el-button size="small" type="primary" :loading="saving" :disabled="settingsLoadFailed" :title="settingsLoadFailed ? '设置加载失败，请刷新页面重试' : undefined" @click="saveConfig">保存设置</el-button>
        </el-form>
      </el-tab-pane>

      <!-- 🔐 登录日志 -->
      <el-tab-pane name="logs"><template #label><el-icon><Lock /></el-icon> 登录日志</template>
        <el-table :data="loginLogs" v-loading="loadingLogs" stripe style="width: 100%">
          <el-table-column prop="username" label="登录用户" width="120" />
          <el-table-column label="登录时间" width="170">
            <template #default="{ row }">{{ formatTime(row.login_time) }}</template>
          </el-table-column>
          <el-table-column prop="ip_address" label="IP 地址" width="150" />
          <el-table-column label="状态" width="80">
            <template #default="{ row }">
              <el-tag :type="row.status === 'success' ? 'success' : 'danger'" size="small">
                {{ row.status === 'success' ? '成功' : '失败' }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column prop="user_agent" label="浏览器/客户端" min-width="250" show-overflow-tooltip />
          <el-table-column prop="fail_reason" label="失败原因" min-width="150" show-overflow-tooltip />
        </el-table>
      </el-tab-pane>

      <!-- 🔔 通知配置 -->
      <el-tab-pane name="notify"><template #label><el-icon><Bell /></el-icon> 通知配置</template>
        <el-form label-width="140px" style="max-width: 600px">
          <h3 class="section-title settings-h3">消息推送</h3>
          <el-form-item label="企业微信 Webhook">
            <div style="display:flex;gap:8px;width:100%">
              <el-input v-model="notify.wechat" placeholder="https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=..." />
              <el-button size="small" :loading="testingWechat" @click="testWebhook('wechat')">测试</el-button>
            </div>
            <div v-if="wechatTestResult" :style="{ marginTop: '4px', fontSize: '12px', color: wechatTestResult === 'ok' ? 'var(--el-color-success)' : 'var(--el-color-danger)' }">
              {{ wechatTestResult === 'ok' ? '✓ ' : '✗ ' }}{{ wechatTestMsg }}
            </div>
          </el-form-item>
          <el-form-item label="钉钉 Webhook">
            <div style="display:flex;gap:8px;width:100%">
              <el-input v-model="notify.dingtalk" placeholder="https://oapi.dingtalk.com/robot/send?access_token=..." />
              <el-button size="small" :loading="testingDingtalk" @click="testWebhook('dingtalk')">测试</el-button>
            </div>
            <div v-if="dingtalkTestResult" :style="{ marginTop: '4px', fontSize: '12px', color: dingtalkTestResult === 'ok' ? 'var(--el-color-success)' : 'var(--el-color-danger)' }">
              {{ dingtalkTestResult === 'ok' ? '✓ ' : '✗ ' }}{{ dingtalkTestMsg }}
            </div>
          </el-form-item>

          <el-divider />
          <h3 class="section-title settings-h3">邮件服务器</h3>
          <el-form-item label="SMTP 服务器">
            <el-input v-model="notify.smtp_host" placeholder="smtp.example.com" />
          </el-form-item>
          <el-form-item label="SMTP 端口">
            <el-input-number v-model="notify.smtp_port" :min="1" :max="65535" />
          </el-form-item>
          <el-form-item label="发件人邮箱">
            <el-input v-model="notify.smtp_from" placeholder="patrol@example.com" />
            <div style="font-size: 12px; color: var(--c-text-sub); line-height: 1.5; margin-top: 4px;">收件人看到的发件地址，也是 SMTP 登录的默认账号</div>
          </el-form-item>
          <el-form-item label="SMTP 登录用户名">
            <el-input v-model="notify.smtp_user" placeholder="通常与发件人相同，部分服务商不同" />
            <div style="font-size: 12px; color: var(--c-text-sub); line-height: 1.5; margin-top: 4px;">登录 SMTP 的鉴权账号。留空则默认等于发件人邮箱（多数邮箱适用）；仅当服务商要求「鉴权账号 ≠ 发件地址」时才填写</div>
          </el-form-item>
          <el-form-item label="SMTP 密码/授权码">
            <template v-if="!editingSMTP">
              <span class="secret-status">{{ notify.smtp_password ? '●●●●●● (已设置)' : '未设置' }}</span>
              <el-button link size="small" @click="editingSMTP = true; notify.smtp_password = ''">{{ notify.smtp_password ? '修改' : '设置' }}</el-button>
            </template>
            <el-input v-else v-model="notify.smtp_password" type="password" placeholder="SMTP 密码或授权码" show-password @blur="editingSMTP = false; if (!notify.smtp_password) notify.smtp_password = savedSecrets.smtp_password" />
          </el-form-item>
          <el-form-item label="TLS 模式">
            <el-select v-model="notify.smtp_tls_mode" style="width:220px">
              <el-option label="强制 TLS（推荐）" value="required" />
              <el-option label="关闭（内网明文网关）" value="off" />
            </el-select>
            <div style="font-size:12px;color:var(--c-text-muted);margin-top:2px">465 恒为 SSL；其它端口默认强制 STARTTLS 并校验证书。自签证书内网网关可选「关闭」。</div>
          </el-form-item>
          <el-form-item label="接收测试邮件">
            <el-input v-model="notify.test_email" placeholder="test@example.com" />
          </el-form-item>
          <el-form-item label="全局报告补充收件人">
            <el-input v-model="notify.global_recipients" placeholder="管理层邮箱，逗号分隔；与启用计划的邮件收件人并集发送全局周/月报" />
            <div class="recipient-preview">
              <template v-if="recipientPreview?.count">
                实际投递 {{ recipientPreview.count }} 人（去重后）：
                <span v-for="s in recipientPreview.sources" :key="s.email" class="recipient-chip">
                  {{ s.email }}（{{ s.sources.join('、') }}）
                </span>
              </template>
              <template v-else>当前无实际收件人：请在启用的汇总分析计划中配置邮件渠道，或在上方填写补充邮箱。</template>
            </div>
          </el-form-item>
          <el-form-item label=" ">
            <el-button size="small" @click="testSMTP" :loading="testingSMTP" :type="smtpResult === 'ok' ? 'success' : smtpResult === 'fail' ? 'danger' : undefined">
              {{ smtpResult === 'ok' ? '✓ 发送成功' : smtpResult === 'fail' ? '✗ 发送失败: ' + smtpInfo : '发送测试邮件' }}
            </el-button>
          </el-form-item>

          <el-divider />
          <el-button size="small" type="primary" :disabled="settingsLoadFailed" :title="settingsLoadFailed ? '设置加载失败，请刷新页面重试' : undefined" @click="saveNotify">保存通知设置</el-button>
        </el-form>
      </el-tab-pane>

      <!-- 🪄 AI 分析 -->
      <el-tab-pane name="ai"><template #label><el-icon><MagicStick /></el-icon> AI 分析</template>
        <el-form label-width="150px" style="max-width: 760px">
          <h3 class="section-title settings-h3">基础配置</h3>
          <el-form-item label="启用 AI 分析">
            <el-switch v-model="ai.ai_enabled" active-value="true" inactive-value="false" />
            <div style="color: var(--c-text-muted); font-size: 12px; margin-top: 4px">开启后巡检报告将调用 AI 模型生成分析内容</div>
          </el-form-item>
          <el-form-item label="服务商预设">
            <el-select v-model="ai.ai_provider_preset" style="width: 220px" @change="onPresetChange">
              <el-option label="DeepSeek" value="deepseek" />
              <el-option label="OpenAI 兼容" value="openai" />
              <el-option label="通义千问" value="qwen" />
              <el-option label="Ollama" value="ollama" />
              <el-option label="自定义" value="custom" />
            </el-select>
          </el-form-item>
          <el-form-item label="API 地址">
            <el-input v-model="ai.ai_api_url" placeholder="https://api.deepseek.com" :disabled="ai.ai_enabled !== 'true'" />
            <div style="color: var(--c-text-muted); font-size: 12px; margin-top: 4px">切换预设时会自动带出对应默认地址（如 Ollama 默认 http://localhost:11434/v1），你可随时手动改成实际部署地址；预设仅在「切换时」写入一次，之后手动修改不会被覆盖，点「保存」才落库</div>
          </el-form-item>
          <el-form-item label="API Key">
            <template v-if="!editingAIKey">
              <span class="secret-status">{{ ai.ai_api_key ? '●●●●●● (已设置)' : '未设置' }}</span>
              <el-button link size="small" :disabled="ai.ai_enabled !== 'true'" @click="editingAIKey = true; ai.ai_api_key = ''">{{ ai.ai_api_key ? '修改' : '设置' }}</el-button>
            </template>
            <el-input v-else v-model="ai.ai_api_key" type="password" placeholder="sk-..." show-password :disabled="ai.ai_enabled !== 'true'" @blur="editingAIKey = false; if (!ai.ai_api_key) ai.ai_api_key = savedSecrets.ai_api_key" />
          </el-form-item>
          <el-form-item label="模型名称">
            <el-select
              v-model="ai.ai_model"
              filterable
              allow-create
              default-first-option
              placeholder="选择或输入模型名称（如 deepseek-chat）"
              :loading="fetchingModels"
              :disabled="ai.ai_enabled !== 'true'"
              style="width: 280px"
              @visible-change="onModelVisible"
            >
              <el-option v-for="m in aiModels" :key="m" :label="m" :value="m" />
            </el-select>
            <el-button
              size="small"
              style="margin-left: 8px"
              :loading="fetchingModels"
              :disabled="ai.ai_enabled !== 'true'"
              @click="fetchModels"
            >获取模型列表</el-button>
            <div style="color: var(--c-text-muted); font-size: 12px; margin-top: 4px">从网关探测可用模型（不计费、不改动已存配置）；网关不支持或探测失败时直接手动输入即可</div>
          </el-form-item>

          <el-divider />
          <h3 class="section-title settings-h3">参数与提示词</h3>
          <el-form-item label="温度 (temperature)">
            <el-slider v-model="ai.ai_temperature" :min="0" :max="1" :step="0.1" style="width: 320px" show-input />
          </el-form-item>
          <el-form-item label="最大 Token">
            <el-input-number v-model="ai.ai_max_tokens" :min="256" :max="8000" :step="256" />
          </el-form-item>
          <el-form-item label="超时 (秒)">
            <el-input-number v-model="ai.ai_timeout" :min="5" :max="300" />
          </el-form-item>
          <el-form-item label="总览提示词">
            <el-input v-model="ai.ai_prompt_overview" type="textarea" :rows="4" />
            <div style="margin-top: 4px">
              <el-button size="small" link type="primary" @click="resetPrompt('ai_prompt_overview')">恢复默认</el-button>
            </div>
          </el-form-item>
          <el-collapse style="margin-bottom: 18px">
            <el-collapse-item title="报告分析提示词（计划日报 / 周报 / 月报 / 全局周月报）" name="report-prompts">
              <el-form-item v-for="f in REPORT_PROMPT_FIELDS" :key="f.key" :label="f.label">
                <el-input v-model="ai[f.key]" type="textarea" :rows="7" />
                <div style="margin-top: 4px">
                  <el-button size="small" link type="primary" @click="resetPrompt(f.key)">恢复默认</el-button>
                </div>
              </el-form-item>
            </el-collapse-item>
          </el-collapse>
          <el-form-item label="生成总览分析">
            <el-switch v-model="ai.ai_use_overview" active-value="true" inactive-value="false" />
            <div style="color: var(--c-text-muted); font-size: 12px; margin-top: 4px">开启后巡检报告生成 Markdown 总览分析</div>
          </el-form-item>
          <el-form-item label="生成问题建议">
            <el-switch v-model="ai.ai_use_suggestions" active-value="true" inactive-value="false" />
            <div style="color: var(--c-text-muted); font-size: 12px; margin-top: 4px">开启后巡检查出问题自动生成处理建议</div>
          </el-form-item>

          <el-divider />
          <el-form-item label=" ">
            <el-button size="small" @click="testAI" :loading="testingAI" :type="aiTestResult === 'ok' ? 'success' : aiTestResult === 'fail' ? 'danger' : undefined">
              {{ aiTestResult === 'ok' ? '✓ ' + aiTestMsg : aiTestResult === 'fail' ? '✗ ' + aiTestMsg : '测试 AI 连接' }}
            </el-button>
            <el-button size="small" type="primary" :loading="savingAI" :disabled="settingsLoadFailed" :title="settingsLoadFailed ? '设置加载失败，请刷新页面重试' : undefined" @click="saveAI" style="margin-left: 12px">保存 AI 设置</el-button>
          </el-form-item>
          <div v-if="aiUsage" class="form-hint">
            近 {{ aiUsage.days }} 天 AI 调用 {{ aiUsage.summary.calls }} 次（成功 {{ aiUsage.summary.success }} / 失败 {{ aiUsage.summary.failed }}），
            Token 合计 {{ aiUsage.summary.total_tokens }}；本月用量 {{ aiUsage.month.total_tokens }}<template v-if="aiUsage.monthly_budget"> / 额度 {{ aiUsage.monthly_budget }}<span v-if="aiUsage.over_budget" style="color:var(--el-color-danger)">（已超额）</span></template>。
            <template v-if="aiUsage.recent_degraded.length">最近降级原因：{{ aiUsage.recent_degraded[0].reason || '未知' }}</template>
          </div>
        </el-form>
      </el-tab-pane>

      <!-- 🔌 MCP 服务 -->
      <el-tab-pane name="mcp"><template #label><el-icon><Connection /></el-icon> MCP 配置</template>
        <McpSettingsPanel v-if="activeTab === 'mcp'" />
      </el-tab-pane>
    </el-tabs>
  </div>
</template>

<script setup lang="ts">
import { ref, reactive, computed, onMounted, watch } from 'vue'
import { Setting, Lock, Bell, MagicStick, UploadFilled, Connection } from '@element-plus/icons-vue'
import { ElMessage, type UploadRawFile } from 'element-plus'
import http from '@/api/http'
import { notifySettingsUpdated } from '@/utils/appEvents'
import { analyzeLogo, type LogoBackdrop } from '@/utils/logo'
import { isTestResult, type TestResult } from './SetupWizard.vue'
import McpSettingsPanel from '@/components/McpSettingsPanel.vue'

interface LoginLogRow {
  id: number
  username: string
  login_time: string
  ip_address: string
  status: string
  user_agent?: string
  fail_reason?: string | null
}
interface SettingsPayload {
  zabbix_api_url?: string
  zabbix_api_timeout?: number | string
  zabbix_verify_ssl?: string
  zabbix_username?: string
  zabbix_password?: string
  zabbix_api_token?: string
  system_title?: string
  logo_url?: string
  ai_enabled?: string
  ai_api_url?: string
  ai_api_key?: string
  ai_model?: string
  ai_provider_preset?: string
  ai_temperature?: number | string
  ai_max_tokens?: number | string
  ai_timeout?: number | string
  ai_prompt_overview?: string
  ai_prompt_digest_daily?: string
  ai_prompt_digest_plan_weekly?: string
  ai_prompt_digest_plan_monthly?: string
  ai_prompt_digest_global_weekly?: string
  ai_prompt_digest_global_monthly?: string
  ai_use_overview?: string
  ai_use_suggestions?: string
  wechat_webhook?: string
  dingtalk_webhook?: string
  smtp_host?: string
  smtp_port?: number | string
  smtp_from?: string
  smtp_user?: string
  smtp_password?: string
  smtp_test_email?: string
  global_digest_recipients?: string
  smtp_tls_mode?: string
  [key: string]: unknown
}
interface LogoUploadOptions {
  file: File
  onSuccess: (res: unknown) => void
  onError: (err: unknown) => void
}
function errorText(e: unknown): string {
  const err = e as { response?: { data?: { detail?: string } }; message?: string }
  return err?.response?.data?.detail || err?.message || ''
}

// 提示词默认值由后端 /settings/prompt-defaults 下发，避免前端重复维护长提示词
const REPORT_PROMPT_FIELDS = [
  { key: 'ai_prompt_digest_daily', label: '计划日报提示词' },
  { key: 'ai_prompt_digest_plan_weekly', label: '计划周报提示词' },
  { key: 'ai_prompt_digest_plan_monthly', label: '计划月报提示词' },
  { key: 'ai_prompt_digest_global_weekly', label: '全局周报提示词' },
  { key: 'ai_prompt_digest_global_monthly', label: '全局月报提示词' },
] as const
const promptDefaults = ref<Record<string, string>>({})
function resetPrompt(key: 'ai_prompt_overview' | typeof REPORT_PROMPT_FIELDS[number]['key']) {
  ai[key] = promptDefaults.value[key] || ''
}

const activeTab = ref('config')
const testing = ref(false)
const testResult = ref('')
const testInfo = ref('')
const testingAI = ref(false)
const aiTestResult = ref('')
const aiTestMsg = ref<string | undefined>('')
const testingSMTP = ref(false)
const smtpResult = ref('')
const smtpInfo = ref('')
const testingWechat = ref(false)
const wechatTestResult = ref<'' | 'ok' | 'fail'>('')
const wechatTestMsg = ref('')
const testingDingtalk = ref(false)
const dingtalkTestResult = ref<'' | 'ok' | 'fail'>('')
const dingtalkTestMsg = ref('')
const editingPass = ref(false)
const editingToken = ref(false)
const editingAIKey = ref(false)
const editingSMTP = ref(false)
const saving = ref(false)
const savingAI = ref(false)
const loadingLogs = ref(false)
const loginLogs = ref<LoginLogRow[]>([])

const uploadingLogo = ref(false)
const logoBackdrop = ref<LogoBackdrop>('light')
const isDataUrl = computed(() => typeof form.logo_url === 'string' && form.logo_url.startsWith('data:'))
const isUploadedLogo = computed(() =>
  typeof form.logo_url === 'string'
  && (form.logo_url.startsWith('data:') || form.logo_url.startsWith('/api/v1/settings/logo')),
)
const logoPreview = computed(() => (form.logo_url || '').trim())

function beforeLogoUpload(file: UploadRawFile) {
  const okType = ['image/png', 'image/jpeg', 'image/gif', 'image/webp', 'image/svg+xml'].includes(file.type)
  if (!okType) { ElMessage.error('仅支持 PNG/JPG/GIF/WebP/SVG 格式'); return false }
  if (file.size > 200 * 1024) { ElMessage.error('图片请控制在 200KB 以内'); return false }
  return true
}

async function uploadLogo(options: LogoUploadOptions) {
  uploadingLogo.value = true
  try {
    const fd = new FormData()
    fd.append('file', options.file)
    const res = await http.post<unknown, { logo_url?: string }>('/settings/logo', fd)
    form.logo_url = res.logo_url || ''
    ElMessage.success('Logo 已选择，请点击「保存设置」生效')
    options.onSuccess(res)
  } catch (e: unknown) {
    options.onError(e)
  } finally {
    uploadingLogo.value = false
  }
}

function clearLogo() {
  form.logo_url = ''
}

const form = reactive({
  zabbix_api_url: '',
  zabbix_api_timeout: 30,
  zabbix_verify_ssl: 'true',
  zabbix_username: '',
  zabbix_password: '',
  zabbix_api_token: '',
  system_title: 'Sentinel',
  logo_url: '',
})

let logoAnalyzeSeq = 0
watch(logoPreview, (url) => {
  const seq = ++logoAnalyzeSeq
  if (!url) {
    logoBackdrop.value = 'light'
    return
  }
  analyzeLogo(url)
    .then((res) => { if (seq === logoAnalyzeSeq) logoBackdrop.value = res.backdrop })
    .catch(() => {})
}, { immediate: true })

const notify = reactive({
  wechat: '',
  dingtalk: '',
  smtp_host: '',
  smtp_port: 587,
  smtp_from: '',
  smtp_user: '',
  smtp_password: '',
  test_email: '',
  global_recipients: '',
  smtp_tls_mode: 'required',
})

// 全局报告调度（v1.7.0；v1.9.0 全局日报下线，仅周/月报，存 SystemSetting，保存后后端即时重注册 job）
const savingSched = ref(false)
const sched = reactive({
  digest_weekly_day: '0',
  digest_weekly_time: '08:00',
  collect_time: '23:00',
  digest_monthly_day: '1',
  digest_monthly_time: '08:00',
})

async function saveSchedule() {
  savingSched.value = true
  try {
    await http.put('/settings', { ...sched })
    ElMessage.success('报告调度已保存并重新注册')
  } catch { /* 拦截器已统一提示 */ }
  finally { savingSched.value = false }
}

const ai = reactive({
  ai_enabled: 'false',
  ai_api_url: 'https://api.deepseek.com',
  ai_api_key: '',
  ai_model: 'deepseek-chat',
  ai_provider_preset: 'deepseek',
  ai_temperature: 0.3,
  ai_max_tokens: 1500,
  ai_timeout: 60,
  ai_prompt_overview: '',
  ai_prompt_digest_daily: '',
  ai_prompt_digest_plan_weekly: '',
  ai_prompt_digest_plan_monthly: '',
  ai_prompt_digest_global_weekly: '',
  ai_prompt_digest_global_monthly: '',
  ai_use_overview: 'true',
  ai_use_suggestions: 'false',
})

function formatTime(t?: string) {
  if (!t) return '—'
  return new Date(t).toLocaleString('zh-CN')
}

// 加载失败标记：禁用保存，避免用页面默认值全量覆盖库内配置
interface RecipientPreview {
  recipients: string[]
  count: number
  plans: { plan_id: number; plan_name: string; emails: string[] }[]
  global_supplement: string[]
  sources: { email: string; sources: string[] }[]
}
interface AiUsageSummary {
  calls: number
  success: number
  failed: number
  prompt_tokens: number
  completion_tokens: number
  total_tokens: number
}
interface AiUsageData {
  days: number
  summary: AiUsageSummary
  month: AiUsageSummary
  monthly_budget: number
  over_budget: boolean
  recent_degraded: { id: number; scene: string; reason: string; created_at: string }[]
}
const settingsLoadFailed = ref(false)
const recipientPreview = ref<RecipientPreview | null>(null)
const aiUsage = ref<AiUsageData | null>(null)
// 服务端已存密钥掩码快照：编辑密钥时 blur 留空则恢复占位，避免状态区误显「未设置」
const savedSecrets = reactive({ zabbix_password: '', zabbix_api_token: '', smtp_password: '', ai_api_key: '' })

function refreshRecipientPreview() {
  http.get('/digests/recipients')
    .then((r: unknown) => { recipientPreview.value = r as RecipientPreview })
    .catch(() => {})
}

// 三块配置共用一次 GET /settings，按字段分发到各表单
async function loadAllSettings() {
  let res: SettingsPayload
  try {
    res = await http.get<unknown, SettingsPayload>('/settings')
    settingsLoadFailed.value = false
  } catch {
    settingsLoadFailed.value = true
    ElMessage.error('设置加载失败，保存已禁用，请刷新页面重试')
    return
  }
  if (res.zabbix_api_url) form.zabbix_api_url = res.zabbix_api_url
  if (res.zabbix_api_timeout) form.zabbix_api_timeout = Number(res.zabbix_api_timeout)
  if (res.zabbix_verify_ssl) form.zabbix_verify_ssl = res.zabbix_verify_ssl
  if (res.zabbix_username) form.zabbix_username = res.zabbix_username
  if (res.zabbix_password) form.zabbix_password = res.zabbix_password
  if (res.zabbix_api_token) form.zabbix_api_token = res.zabbix_api_token
  if (res.system_title) form.system_title = res.system_title
  form.logo_url = res.logo_url || ''
  // 全局报告调度（GET /settings 已带默认值）
  for (const k of Object.keys(sched)) if (res[k]) (sched as Record<string, unknown>)[k] = String(res[k])
  if (res.ai_enabled) ai.ai_enabled = res.ai_enabled
  if (res.ai_api_url) ai.ai_api_url = res.ai_api_url
  if (res.ai_api_key) ai.ai_api_key = res.ai_api_key
  if (res.ai_model) ai.ai_model = res.ai_model
  if (res.ai_provider_preset) ai.ai_provider_preset = res.ai_provider_preset
  if (res.ai_temperature !== undefined && res.ai_temperature !== null && res.ai_temperature !== '') ai.ai_temperature = Number(res.ai_temperature)
  if (res.ai_max_tokens) ai.ai_max_tokens = Number(res.ai_max_tokens)
  if (res.ai_timeout) ai.ai_timeout = Number(res.ai_timeout)
  if (res.ai_prompt_overview) ai.ai_prompt_overview = res.ai_prompt_overview
  for (const f of REPORT_PROMPT_FIELDS) {
    if (res[f.key]) ai[f.key] = String(res[f.key])
  }
  if (res.ai_use_overview) ai.ai_use_overview = res.ai_use_overview
  if (res.ai_use_suggestions) ai.ai_use_suggestions = res.ai_use_suggestions
  notify.wechat = res.wechat_webhook || ''
  notify.dingtalk = res.dingtalk_webhook || ''
  notify.smtp_host = res.smtp_host || ''
  notify.smtp_port = Number(res.smtp_port) || 587
  notify.smtp_from = res.smtp_from || ''
  notify.smtp_user = res.smtp_user || ''
  notify.smtp_password = res.smtp_password || ''
  notify.test_email = res.smtp_test_email || ''
  notify.global_recipients = res.global_digest_recipients || ''
  notify.smtp_tls_mode = res.smtp_tls_mode === 'off' ? 'off' : 'required'
  refreshRecipientPreview()
  http.get('/settings/prompt-defaults')
    .then((r: unknown) => { promptDefaults.value = (r || {}) as Record<string, string> })
    .catch(() => {})
  http.get('/settings/ai-usage')
    .then((r: unknown) => { aiUsage.value = r as AiUsageData })
    .catch(() => {})
  savedSecrets.zabbix_password = form.zabbix_password
  savedSecrets.zabbix_api_token = form.zabbix_api_token
  savedSecrets.smtp_password = notify.smtp_password
  savedSecrets.ai_api_key = ai.ai_api_key
}

async function loadLoginLogs() {
  if (activeTab.value !== 'logs') return
  loadingLogs.value = true
  try {
    loginLogs.value = await http.get('/settings/login-logs')
  } finally { loadingLogs.value = false }
}

async function testConnection() {
  testing.value = true; testResult.value = ''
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
      testResult.value = 'success'
      testInfo.value = res.version || ''
    } else {
      testResult.value = 'fail'
      testInfo.value = res.message || '连接失败'
      ElMessage.error('Zabbix 连接失败：' + (res.message || '未知错误'))
    }
  } catch (e: unknown) {
    testResult.value = 'fail'
    const detail = errorText(e) || '请求异常'
    testInfo.value = detail
    ElMessage.error('Zabbix 连接失败：' + detail)
  } finally { testing.value = false }
}

async function testAI() {
  testingAI.value = true; aiTestResult.value = ''; aiTestMsg.value = ''
  try {
    const res = await http.post<unknown, TestResult>('/settings/test-ai', {
      api_url: ai.ai_api_url,
      api_key: ai.ai_api_key,
      model: ai.ai_model,
      temperature: ai.ai_temperature,
      max_tokens: ai.ai_max_tokens,
      timeout: ai.ai_timeout,
      prompt_overview: ai.ai_prompt_overview,
    })
    aiTestResult.value = res.success ? 'ok' : 'fail'
    aiTestMsg.value = res.message
    if (res.success) ElMessage.success(res.message)
    else ElMessage.error(res.message)
  } catch (e: unknown) {
    aiTestResult.value = 'fail'
    aiTestMsg.value = errorText(e) || '请求异常'
  } finally { testingAI.value = false }
}

// ── 模型列表探测（/settings/ai-models；掩码/空 Key 由后端回查库中真实值）──
const aiModels = ref<string[]>([])
const aiModelsTried = ref(false)
const fetchingModels = ref(false)

async function fetchModels() {
  if (fetchingModels.value) return
  if (!ai.ai_api_url) { ElMessage.warning('请先填写 API 地址'); return }
  fetchingModels.value = true
  try {
    const res = await http.post<unknown, { success?: boolean; models?: string[]; message?: string }>(
      '/settings/ai-models',
      { api_url: ai.ai_api_url, api_key: ai.ai_api_key },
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

// API 地址变化（切预设/手动改）时缓存列表失效，允许重新探测
watch(() => ai.ai_api_url, () => {
  aiModels.value = []
  aiModelsTried.value = false
})

function onPresetChange(preset: string) {
  const presetUrls: Record<string, string> = {
    deepseek: 'https://api.deepseek.com',
    openai: 'https://api.openai.com/v1',
    qwen: 'https://dashscope.aliyuncs.com/compatible-mode/v1',
    ollama: 'http://localhost:11434/v1',
  }
  // 仅在切换预设时带出对应 API 地址；选「自定义」不覆盖用户已填值
  if (preset in presetUrls) {
    ai.ai_api_url = presetUrls[preset]
  }
}

async function saveConfig() {
  saving.value = true
  try {
    const res = await http.put<unknown, { logo_url?: string }>('/settings', {
      zabbix_api_url: form.zabbix_api_url,
      zabbix_api_timeout: String(form.zabbix_api_timeout),
      zabbix_verify_ssl: form.zabbix_verify_ssl,
      zabbix_username: form.zabbix_username,
      zabbix_password: form.zabbix_password,
      zabbix_api_token: form.zabbix_api_token,
      system_title: form.system_title,
      logo_url: form.logo_url,
    })
    if (typeof res?.logo_url === 'string') form.logo_url = res.logo_url
    notifySettingsUpdated()
    ElMessage.success('设置已保存')
  } finally { saving.value = false }
}

async function saveAI() {
  savingAI.value = true
  try {
    await http.put('/settings', {
      ai_enabled: ai.ai_enabled,
      ai_api_url: ai.ai_api_url,
      ai_api_key: ai.ai_api_key,
      ai_model: ai.ai_model,
      ai_provider_preset: ai.ai_provider_preset,
      ai_temperature: String(ai.ai_temperature),
      ai_max_tokens: String(ai.ai_max_tokens),
      ai_timeout: String(ai.ai_timeout),
      ai_prompt_overview: ai.ai_prompt_overview,
      ...Object.fromEntries(REPORT_PROMPT_FIELDS.map((f) => [f.key, ai[f.key]])),
      ai_use_overview: ai.ai_use_overview,
      ai_use_suggestions: ai.ai_use_suggestions,
    })
    notifySettingsUpdated()
    ElMessage.success('AI 设置已保存')
  } catch { /* 拦截器已统一提示 */ }
  finally { savingAI.value = false }
}

async function testWebhook(channel: 'wechat' | 'dingtalk') {
  const testing = channel === 'wechat' ? testingWechat : testingDingtalk
  const result = channel === 'wechat' ? wechatTestResult : dingtalkTestResult
  const msg = channel === 'wechat' ? wechatTestMsg : dingtalkTestMsg
  const webhook = channel === 'wechat' ? notify.wechat : notify.dingtalk
  testing.value = true; result.value = ''; msg.value = ''
  try {
    const res = await http.post<unknown, TestResult>('/settings/test-notify', { channel, webhook })
    result.value = res.success ? 'ok' : 'fail'
    msg.value = res.message || (res.success ? '发送成功' : '发送失败')
  } catch (e: unknown) {
    result.value = 'fail'
    msg.value = errorText(e) || '请求异常'
  } finally { testing.value = false }
}

async function testSMTP() {
  if (!notify.smtp_host) { ElMessage.warning('请先填写 SMTP 服务器'); return }
  if (!notify.test_email) { ElMessage.warning('请先填写接收测试邮件地址'); return }
  testingSMTP.value = true; smtpResult.value = ''; smtpInfo.value = ''
  try {
    const res = await http.post<unknown, TestResult>('/settings/test-smtp', {
      host: notify.smtp_host, port: notify.smtp_port,
      from_addr: notify.smtp_from, user: notify.smtp_user,
      password: notify.smtp_password, to_addr: notify.test_email,
      tls_mode: notify.smtp_tls_mode,
    })
    smtpResult.value = res.success ? 'ok' : 'fail'
    smtpInfo.value = res.message || ''
    if (res.success) ElMessage.success('测试邮件发送成功')
    else ElMessage.error(res.message || '发送失败')
  } catch (e: unknown) { smtpResult.value = 'fail'; smtpInfo.value = errorText(e) || '请求异常' }
  finally { testingSMTP.value = false }
}

async function saveNotify() {
  saving.value = true
  try {
    await http.put('/settings', {
      wechat_webhook: notify.wechat,
      dingtalk_webhook: notify.dingtalk,
      smtp_host: notify.smtp_host,
      smtp_port: String(notify.smtp_port),
      smtp_from: notify.smtp_from,
      smtp_user: notify.smtp_user,
      smtp_password: notify.smtp_password,
      smtp_test_email: notify.test_email,
      global_digest_recipients: notify.global_recipients,
      smtp_tls_mode: notify.smtp_tls_mode,
    })
    ElMessage.success('通知设置已保存')
    refreshRecipientPreview()
  } catch { /* 拦截器已统一提示 */ }
  finally { saving.value = false }
}

watch(activeTab, (tab) => {
  if (tab === 'logs') loadLoginLogs()
})

onMounted(() => {
  loadAllSettings()
})
</script>

<style scoped>
.recipient-preview { font-size: 12px; color: var(--c-text-muted); line-height: 1.6; margin-top: 4px; }
.recipient-chip { display: inline-block; margin-right: 8px; color: var(--c-text-sub); }
.settings-tabs :deep(.el-tabs__header) { margin-bottom: 20px; }
.settings-tabs :deep(.el-tabs__content) { padding: 0 4px; }
.settings-h3 { margin: 16px 0 12px !important; }
.settings-h3:first-child { margin-top: 0 !important; }
.page-container :deep(.el-form) { max-width: 820px; }
.form-hint {
  margin: 0 0 16px;
  padding: 10px 14px;
  font-size: 12px;
  line-height: 1.7;
  color: var(--c-text-sub);
  background: var(--c-soft-bg);
  border: 1px solid var(--c-border);
  border-radius: 0;
}
.form-hint b {
  color: var(--c-heading);
  font-weight: 600;
}
.logo-edit {
  display: flex;
  align-items: center;
  gap: 8px;
}
.logo-sep {
  color: var(--c-text-muted);
  font-size: 12px;
}
.logo-preview {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-top: 8px;
  flex-wrap: wrap;
}
.logo-preview-swatch {
  width: 56px;
  height: 44px;
  display: flex;
  align-items: center;
  justify-content: center;
  border: 1px solid var(--c-border);
}
.logo-preview-swatch.is-light { background: #f4f4f4; }
.logo-preview-swatch.is-dark { background: #161616; }
.logo-preview-img {
  width: 32px;
  height: 32px;
  border-radius: 0;
  object-fit: contain;
  background: transparent;
  display: block;
}
.logo-preview-img.is-dark-backdrop { background: #161616; }
.logo-preview-label {
  color: var(--c-text-muted);
  font-size: 12px;
}

/* 全局报告调度卡片（v1.7.0） */
.sched-grid { display:flex; flex-direction:column; gap:8px; width:100%; }
.sched-row { display:flex; align-items:center; gap:10px; flex-wrap:wrap; }
.sched-name { font-weight:600; font-size:13px; width:64px; flex:none; }
.sched-desc { font-size:12px; color:var(--c-text-muted); }
.sched-actions { display:flex; align-items:center; gap:12px; margin-top:4px; }
</style>
