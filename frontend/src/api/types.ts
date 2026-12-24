/** API 类型定义 */

export interface LoginRequest {
  username: string
  password: string
}

export interface LoginResponse {
  access_token: string
  token_type: string
  username: string
  role: string
  must_change_password?: boolean
  needs_setup?: boolean
}

export interface PatrolUser {
  username: string
  role: string
  is_active: boolean
  must_change_password: boolean
  created_at?: string
  updated_at?: string
}

export interface HostGroup {
  groupid: string
  name: string
  internal?: boolean
}

export interface Host {
  hostid: string
  host: string
  name: string
  status: string
  groups: HostGroup[]
  interfaces?: { ip?: string }[]
}

export interface CheckItem {
  type: string
  name: string
  item_key?: string
  unit?: string
  params?: Record<string, unknown>
  warning?: { operator: string; value: number } | null
  error?: { operator: string; value: number } | null
  value_map?: { value?: string | number; label?: string }[]
  matched_items?: string[] | null
  enabled: boolean
  trend_analysis?: boolean
}

export interface WeightConfig {
  dimensions: Record<string, { weight: number; label: string }>
  deductions?: Record<string, number>
}

export interface InspectionTemplate {
  id: number
  name: string
  business_group: string
  description: string
  host_group_ids: number[]
  host_group_names?: string[]
  host_ids?: (string | number)[] | null
  host_names?: string[] | null
  host_count?: number
  schedule_names?: string[]
  checks: CheckItem[]
  weight_config?: WeightConfig | null
  enabled: boolean
  created_by: string
  created_at: string
  updated_at: string
}

export interface ScheduleJob {
  id: number
  name: string
  template_id: number | null
  template_name?: string
  schedule_type: string
  cron_expression?: string
  interval_seconds?: number
  run_at?: string | null
  enabled: boolean
  kind?: string
  plan_id?: number | null
  last_run_at?: string
  last_run_status?: string | null
  last_run_error?: string | null
  next_run_at?: string
  created_at: string
  updated_at: string
}

export interface InspectionTask {
  id: number
  template_id: number | null
  plan_id?: number | null
  template_name: string
  status: string
  trigger_type: string
  started_at?: string
  finished_at?: string
  duration_seconds?: number
  total_hosts: number
  total_checks: number
  healthy_count: number
  warning_count: number
  error_count: number
  critical_count: number
  overall_score?: number
  score_detail?: ScoreDetail | null
  ai_overview?: string | null
  error_message?: string
  created_at: string
}

export interface DimensionScore {
  label: string
  score: number
  weight: number
  covered: boolean
  total_checks?: number
  deduction_total?: number
  healthy?: number
  warning?: number
  error?: number
  critical?: number
  unknown?: number
}

export interface ScoreDetail {
  overall_score?: number | null
  raw_score?: number | null
  level?: string
  forced_downgrade?: boolean
  forced_downgrade_reasons?: string[]
  dimension_scores?: Record<string, DimensionScore>
  coverage?: { covered_dimensions?: number; total_dimensions?: number; ratio?: number }
  deductions?: Record<string, number>
}

export interface TrendRisk {
  id: number
  task_id: number
  template_id?: number | null
  template_name?: string
  host_id: number
  host_name: string
  host_ip?: string
  check_type: string
  check_name: string
  item_id?: number | null
  item_key?: string
  instance?: string
  trend_type: string
  trend_label: string
  risk_level: string
  current_value?: number | null
  threshold?: number | null
  forecast_value?: number | null
  timeleft_days?: number | null
  source: string
  algorithm: string
  native_function?: string | null
  fallback_reason?: string | null
  confidence?: number | null
  backtest_mape?: number | null
  data_points?: number
  quality?: Record<string, unknown>
  details?: Record<string, unknown>
  detected_at?: string | null
  created_at?: string | null
}

export interface InspectionResult {
  id: number
  task_id: number
  host_id: number
  host_name: string
  host_ip: string
  check_type: string
  check_name: string
  item_key: string
  instance?: string | null
  current_value: string
  raw_value?: number
  unit: string
  severity: string
  warning_threshold: string
  error_threshold: string
  trend_value?: number
  trend_deviation?: number
  has_anomaly: boolean
  anomaly_detail?: unknown
  checked_at: string
}

export interface InspectionDetailOut {
  task: InspectionTask
  results: InspectionResult[]
}

export interface HealthScoreData {
  overall_score: number | null
  level: string
  healthy_count: number
  warning_count: number
  error_count: number
  critical_count: number
  total_checks: number
  total_hosts: number
  latest_task_id: number | null
  latest_time: string | null
  template_count: number
  trend: { id?: number; date: string; score: number; template_name: string }[]
}

export interface TaskSummary {
  task_id: number
  status: string
  overall_score: number | null
  total_hosts: number
  total_checks: number
  healthy_count: number
  warning_count: number
  error_count: number
  critical_count: number
  host_summary: HostSummary[]
  type_summary: TypeSummary[]
}

export interface HostSummary {
  host_name: string
  host_id: number
  total: number
  healthy: number
  warning: number
  error: number
  critical: number
}

export interface TypeSummary {
  check_type: string
  check_name: string
  total: number
  healthy: number
  warning: number
  error: number
  critical: number
}

/** 业务链（P1 业务视图） */
export type BizSeverity = 'healthy' | 'warning' | 'error' | 'critical' | 'unknown'

export interface BizChainStatus {
  status: BizSeverity
  score: number | null
  blame_node_id: number | null
  blame_path: number[]
}

export interface BizChainListItem {
  id: number
  name: string
  description: string
  critical: boolean
  sort_order: number
  root_node_ids: number[]
  node_count: number
  version: number
  status: BizChainStatus
  blame_node_name: string
  status_error?: string | null
}

/** 节点指标（从主机监控项清单选择：itemid + key_ + name） */
export interface BizNodeMetric {
  itemid: number | string
  key_: string
  name: string
  unit?: string
}

export type BizNodeTargetType = 'host' | 'host_group'

/** 节点健康触发器（单主机按 triggerid/itemids；群组节点按 description+item_keys 签名） */
export interface BizNodeTrigger {
  triggerid: string
  description: string
  priority: number
  itemids: string[]
  item_keys?: string[]
  signature?: string
}

/** 边监控项级关联：source 节点监控项 key → target 节点监控项 key */
export interface BizItemLink {
  source_key: string
  target_key: string
}

/** GET /business/host-items 主机监控项清单条目 */
export interface BizHostItem {
  itemid: number | string
  key_: string
  name: string
  units: string
  lastvalue: string
}

/** GET /business/host-triggers 主机触发器清单条目 */
export interface BizHostTrigger {
  triggerid: string
  description: string
  priority: number
  value: string
  itemids: string[]
  item_keys?: string[]
  signature?: string
}

export interface BizNodeState {
  base: BizSeverity
  final: BizSeverity
  blame_path: number[]
  score: number | null
  score_enabled?: boolean
  propagate_enabled?: boolean
  weight?: number
  group_host_count?: number | null
  group_abnormal_hosts?: string[]
  group_unknown_hosts?: string[]
}

export interface BizNodeStyle {
  /** 节点框背景色；空 = 卡片默认色 */
  fill?: string
  /** 节点框边框色；空 = 按健康状态着色 */
  stroke?: string
}

export interface BizNode {
  id: number
  chain_id: number
  name: string
  target_type: BizNodeTargetType
  host_id: number | null
  host_name: string
  host_group_id: number | null
  host_group_name: string
  icon: string
  metrics: BizNodeMetric[]
  triggers: BizNodeTrigger[]
  pos_x: number
  pos_y: number
  width: number
  height: number
  style?: BizNodeStyle | null
  score_enabled: boolean
  propagate_enabled: boolean
  weight: number
  state: BizNodeState
}

export type BizAnnotationType = 'note' | 'frame' | 'text' | 'divider'
export type BizAnnotationColor = 'blue' | 'amber' | 'green' | 'gray' | 'red' | 'purple'
export type BizAnnotationAlign = 'left' | 'center' | 'right'

/** 画布注释/装饰组件：仅展示，不参与依赖传播、链状态、巡检或报告计算 */
export interface BizAnnotation {
  id: number
  type: BizAnnotationType
  x: number
  y: number
  width: number
  height: number
  title: string
  text: string
  color: BizAnnotationColor
  font_size: number
  align: BizAnnotationAlign
}

/** 业务画布全局共享自定义图标 */
export interface BizIcon {
  id: number
  name: string
  mime: string
  size: number
  created_by: string
  created_at: string | null
  url: string
}

/** 连接点边：节点上/右/下/左四向锚点 */
export type BizEdgeSide = 'top' | 'right' | 'bottom' | 'left'

/** 边形状：直线 / 自然曲线 / 正交折线 / 圆角折线 / 弧线 */
export type BizEdgeShape = 'line' | 'curve' | 'ortho' | 'rounded' | 'arc'
/** 边虚实：实线 / 虚线 / 点线 / 点划线 */
export type BizEdgeDash = 'solid' | 'dashed' | 'dotted' | 'dashdot'
/** 边两端端点样式；空 = 默认两端空心圆点 */
export type BizEdgeEndpoint = 'hollow-circle' | 'solid-circle' | 'arrow' | 'none'
/** 边线条样式：全部可选，空 = 回退语义默认（强依赖灰实线 / 弱依赖灰虚线 / 选中蓝加粗） */
export interface BizEdgeStyle {
  shape?: BizEdgeShape
  color?: string
  /** 彩虹渐变；开启后优先于 color，选中/故障路径仍覆盖 */
  rainbow?: boolean
  width?: number
  dash?: BizEdgeDash
  source_endpoint?: BizEdgeEndpoint
  target_endpoint?: BizEdgeEndpoint
}

export interface BizEdge {
  id: number
  chain_id: number
  source_id: number
  target_id: number
  strength: 'strong' | 'weak'
  item_links: BizItemLink[]
  source_side?: BizEdgeSide | null
  target_side?: BizEdgeSide | null
  style?: BizEdgeStyle | null
}

export interface BizChainDetail extends BizChainListItem {
  nodes: BizNode[]
  edges: BizEdge[]
  annotations: BizAnnotation[]
}

export interface BizAnnotationSave {
  id?: number
  type: BizAnnotationType
  x: number
  y: number
  width: number
  height: number
  title?: string
  text?: string
  color?: BizAnnotationColor
  font_size?: number
  align?: BizAnnotationAlign
}

/** PUT 整体保存载荷：新建节点用负数临时 id，边引用同批负 id，后端映射真实 id */
export interface BizNodeSave {
  id?: number
  name: string
  target_type?: BizNodeTargetType
  host_id?: number | null
  host_name?: string
  host_group_id?: number | null
  host_group_name?: string
  icon?: string
  metrics?: BizNodeMetric[]
  triggers?: BizNodeTrigger[]
  pos_x: number
  pos_y: number
  width?: number
  height?: number
  style?: BizNodeStyle | null
  score_enabled?: boolean
  propagate_enabled?: boolean
  weight?: number
}

export interface BizEdgeSave {
  id?: number
  source_id: number
  target_id: number
  strength: 'strong' | 'weak'
  item_links?: BizItemLink[]
  source_side?: BizEdgeSide | null
  target_side?: BizEdgeSide | null
  style?: BizEdgeStyle | null
}

export interface BizChainSavePayload {
  name?: string
  description?: string
  critical?: boolean
  sort_order?: number
  root_node_ids?: number[]
  nodes: BizNodeSave[]
  edges: BizEdgeSave[]
  annotations?: BizAnnotationSave[]
  /** 加载时的乐观锁版本；服务端不一致返回 409，防止覆盖他人修改 */
  version: number
}

/** GET /business/chains/{id}/status 轻量刷新（画布轮询用） */
export interface BizChainStatusOut extends BizChainStatus {
  nodes: Record<number, BizNodeState>
  /** 实时采集部分/全部失败时的错误信息；状态降级为 unknown 或部分值 */
  status_error?: string | null
}

/** 巡检计划页任务（target_type=templates 设备模板组 / chain 业务链 / all 全部启用模板） */
export type PlanTargetType = 'templates' | 'chain' | 'all'
export type PlanPeriodType = 'daily' | 'weekly' | 'monthly'

/** 单个汇总周期配置（v1.11.0：periods JSON，每类型至多一条） */
export interface PeriodConfig {
  type: PlanPeriodType
  send_time: string        // HH:MM，该周期到点的汇总发送时刻
  days: number[]           // weekly: 0-6（周一=0）；monthly: 1-28；daily: []
}

export interface ZabbixProblemHost {
  hostid?: string
  name: string
}
export interface ZabbixProblem {
  eventid: string | number
  name: string
  severity: string | number
  severity_label?: string
  clock: number
  acknowledged?: boolean
  hosts?: ZabbixProblemHost[]
}
export interface ZabbixResolvedProblem {
  eventid: string | number
  recovery_eventid?: string | number
  name: string
  severity: string | number
  severity_label?: string
  clock: number
  r_clock: number
  duration_seconds?: number
  acknowledged?: boolean
  hosts?: ZabbixProblemHost[]
}
export interface ZabbixProblemGroup {
  groupid: string
  name: string
  problem_count: number
}
export interface ZabbixProblemAIResponse {
  suggestion?: string
  detail?: {
    summary: string
    risk_level: string
    key_findings?: string[]
    recommendations?: string[]
    report_markdown?: string
  } | null
}
export interface ProblemSummaryItem {
  source: 'patrol' | 'zabbix'
  title: string
  level: string
  level_label?: string
  hosts?: string
  value?: string
  context?: string
  time?: string
}
export interface ProblemSummaryStats {
  total: number
  by_level: Record<string, number>
  by_source: Record<string, number>
}
export interface ArtifactRef {
  id: string
  kind: 'document' | 'spreadsheet' | string
  format: 'md' | 'html' | 'pdf' | 'docx' | 'xlsx' | string
  filename: string
  mime: string
  size_bytes: number
  status: 'ready' | 'expired' | 'failed' | string
  preview?: {
    type?: 'html' | 'table' | 'download_only' | string
    url?: string
  }
  download_url: string
  created_at?: string
  expires_at?: string
  warnings?: string[]
  analysis_id?: string
  conversation_id?: string
  title?: string
}
export interface ProblemSummaryResponse extends ZabbixProblemAIResponse {
  stats: ProblemSummaryStats
  /** 后端将 Markdown 故障链报告经白名单转换后的 HTML，前端再经 DOMPurify 消毒 */
  html?: string
  /** 模型输出达到长度上限时为 true，前端需提示并允许继续/重新生成 */
  truncated?: boolean
  finish_reason?: string
  truncated_reason?: string
  /** 本次分析的关联 ID，用于 Artifact 持久化与追问上下文 */
  analysis_id?: string
  /** 初步分析确定性生成的 Markdown/HTML/PDF/Word/Excel 文件 */
  artifacts?: ArtifactRef[]
  /** Artifact 生成失败时的提示（不影响分析正文） */
  artifact_warnings?: string[]
}
export interface ProblemSummaryFollowupToolCall {
  id: string
  server: string
  tool: string
  arguments: unknown
  result?: string
  error?: string
  duration_ms?: number
}
export interface ProblemSummaryFollowupResponse {
  conversation_id: string
  answer: string
  /** 后端将 Markdown 回答经白名单转换后的 HTML，前端再经 DOMPurify 消毒 */
  html?: string
  /** 本轮 AI 调用 MCP 工具的记录（预留能力；未接入 MCP 服务时为空） */
  tool_calls?: ProblemSummaryFollowupToolCall[]
  /** 是否已注册可用 MCP 客户端 */
  mcp_available?: boolean
  /** 模型输出达到长度上限或超过字符硬上限时为 true */
  truncated?: boolean
  finish_reason?: string
  truncated_reason?: string
  /** 历史上下文按条数/字符裁剪时为 true */
  history_truncated?: boolean
  /** 本轮追问关联的分析 ID */
  analysis_id?: string
  /** 本轮追问确定性生成的文件（如“生成 PDF/Word/Excel 文件”） */
  artifacts?: ArtifactRef[]
  /** 文件生成警告（如源报告截断） */
  artifact_warnings?: string[]
}
export interface PatrolIssue {
  id: number
  severity: string
  severity_label?: string
  description: string
  task_name?: string
  task_id?: number
  triggered_at?: string
  host_name?: string
  check_name?: string
  current_value?: string | number
  alert_count?: number
  suggestion?: string
  ai_suggestion?: string
  source?: string
  suggestion_source?: string
  is_resolved?: boolean
  duration_hours?: number | null
  source_key?: string
  host_id?: number | null
  item_key?: string
  instance?: string
  fault_case_id?: number | null
  fault_status?: string
  fault_owner?: string
  fault_action?: string
  fault_root_cause?: string
  fault_verify_note?: string
  fault_disposed_at?: string
}

export interface PatrolFaultLog {
  id: number
  at: string
  actor: string
  kind: string
  detail: string
}

export interface PatrolFaultCase {
  id: number
  source_key: string
  host_id?: number | null
  host_name: string
  check_name: string
  item_key?: string
  instance?: string
  title: string
  severity: string
  severity_label?: string
  current_value?: string
  first_seen_at?: string
  last_seen_at?: string
  recovered_at?: string
  closed_at?: string
  status: string
  owner: string
  root_cause: string
  action: string
  verify_note: string
  disposed_at?: string
  close_reason?: string
  prev_case_id?: number | null
  logs?: PatrolFaultLog[]
}

export interface ResolvedFaultItem {
  source: 'patrol' | 'zabbix'
  key: string
  title: string
  severity: 'crit' | 'high' | 'warn' | 'info'
  severity_raw: string | number
  severity_label?: string
  clock: number
  r_clock: number
  duration_seconds?: number | null
  hosts: { hostid?: string | number | null; name: string }[]
  host_name?: string
  check_name?: string
  // 巡检处置
  case_id?: number
  status?: string
  owner?: string
  root_cause?: string
  action?: string
  verify_note?: string
  disposed_at?: string
  close_reason?: string
  first_seen_at?: string
  recovered_at?: string
  closed_at?: string
  prev_case_id?: number | null
  // Zabbix 恢复
  eventid?: string
  recovery_eventid?: string
  problem_eventid?: string | null
  triggerid?: string
  acknowledged?: boolean | null
  host_group_ids?: string[]
}

export interface FaultSyncState {
  cursor_clock: number
  backfill_done: boolean
  status: string
  last_error: string
  last_synced_at: string
  total_events?: number | null
}

export interface ResolvedFaultResponse {
  items: ResolvedFaultItem[]
  total: number
  page: number
  page_size: number
  days: number
  source_counts: { patrol: number; zabbix: number }
  stats: { patrol_count: number; zabbix_count: number; total: number; mttr_seconds: number | null }
  sync: FaultSyncState
}

/** 任务分组（v1.11.0：纯组织概念，不影响执行与报告发送） */
export interface PlanGroup {
  id: number
  name: string
  description: string
  task_count: number       // 组内任务数（>0 时后端拒绝删除）
}

export interface ReportPlan {
  id: number
  name: string
  description: string
  template_ids: number[]
  target_type: PlanTargetType
  chain_id: number | null
  periods: PeriodConfig[]
  group_id: number | null
  exec_lead_minutes: number
  notify_method: string
  notify_target: string
  wechat_webhook?: string
  dingtalk_webhook?: string
  attach_detail_excel: boolean
  enabled: boolean
  created_at?: string | null
  updated_at?: string | null
  /** 路由层附带：模板名列表 / 跨任务引用提示 / 业务链名 / 分组名 */
  template_names: string[]
  shared_templates: { template_id: number; template_name: string; other_plans: string[] }[]
  chain_name: string
  group_name?: string | null
}

/** MCP 服务配置（设置页） */
export type MCPTransport = 'stdio' | 'http' | 'sse'

export interface MCPServer {
  id: number
  name: string
  description: string
  enabled: boolean
  transport: MCPTransport
  command: string
  args: string[]
  url: string
  headers: Record<string, string>
  env: Record<string, string>
  timeout: number
  created_at?: string | null
  updated_at?: string | null
}

export interface MCPServerPayload {
  name: string
  description?: string
  enabled: boolean
  transport: MCPTransport
  command?: string
  args?: string[]
  url?: string
  headers?: Record<string, string>
  env?: Record<string, string>
  timeout: number
}

export interface MCPToolPreview {
  name: string
  description: string
  openai_name: string
}

export interface MCPTestResult {
  success: boolean
  message: string
  tools: MCPToolPreview[]
  duration_ms: number
}

/** 任务创建/更新载荷（chain 任务 template_ids=[]、chain_id 必填；periods 传入即整体替换） */
export interface ReportPlanForm {
  name: string
  description?: string
  template_ids: number[]
  target_type: PlanTargetType
  chain_id?: number | null
  group_id?: number | null
  periods: PeriodConfig[]
  exec_lead_minutes: number
  notify_method: string
  notify_target: string
  wechat_webhook?: string
  dingtalk_webhook?: string
  attach_detail_excel?: boolean
  enabled?: boolean
}
