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
}

export interface CheckItem {
  type: string
  name: string
  item_key?: string
  params?: Record<string, any>
  warning?: { operator: string; value: number }
  error?: { operator: string; value: number }
  enabled: boolean
  trend_analysis?: boolean
}

export interface WeightConfig {
  dimensions: Record<string, { weight: number; label: string }>
}

export interface InspectionTemplate {
  id: number
  name: string
  description: string
  host_group_ids: number[]
  host_group_names?: string[]
  checks: CheckItem[]
  weight_config?: WeightConfig
  enabled: boolean
  created_by: string
  created_at: string
  updated_at: string
}

export interface ScheduleJob {
  id: number
  name: string
  template_id: number
  template_name?: string
  schedule_type: string
  cron_expression?: string
  interval_seconds?: number
  enabled: boolean
  last_run_at?: string
  next_run_at?: string
  created_at: string
  updated_at: string
}

export interface InspectionTask {
  id: number
  template_id: number | null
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
  error_message?: string
  created_at: string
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
  current_value: string
  raw_value?: number
  unit: string
  severity: string
  warning_threshold: string
  error_threshold: string
  trend_value?: number
  trend_deviation?: number
  has_anomaly: boolean
  anomaly_detail?: any
  checked_at: string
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
