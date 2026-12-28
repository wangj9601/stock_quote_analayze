import { apiService } from './api'

export interface SchedulerNode {
  node_code: string
  display_name: string
  host?: string | null
  pid?: number | null
  status: 'online' | 'offline' | string
  is_online: boolean
  heartbeat_age_seconds?: number | null
  started_at?: string | null
  last_heartbeat_at?: string | null
  running_count: number
  meta?: Record<string, any>
}

export interface JobSummary {
  nodes_total: number
  nodes_online: number
  nodes_offline: number
  jobs_total: number
  jobs_enabled: number
  running_count: number
  today_completed: number
  today_failed: number
  today_skipped: number
  workflow_conflict_count: number
}

export interface BuiltinHandlerMeta {
  key: string
  name: string
  category: string
  description?: string
  param_schema?: Record<string, any>
  default_params?: Record<string, any>
  workflow_node_key?: string | null
  default_timeout_seconds?: number
  default_cron?: Record<string, any> | null
  interval_seconds?: number | null
}

export interface WorkflowRef {
  id: number
  name: string
  enabled: boolean
  trigger_type: string
}

export interface ScheduledJobRun {
  run_id: string
  job_id: number
  job_key?: string | null
  job_name?: string | null
  owner_node: string
  trigger_source: string
  status: string
  cancel_requested: boolean
  worker_pid?: number | null
  params_snapshot?: Record<string, any>
  created_at?: string | null
  started_at?: string | null
  finished_at?: string | null
  duration_ms?: number | null
  summary?: string | null
  error_message?: string | null
  log_tail?: string
  alert_sent: boolean
}

export interface ScheduledJob {
  id: number
  job_key: string
  name: string
  category: string
  description?: string | null
  owner_node: string
  job_mode: 'scheduled' | 'external_sync' | 'daemon' | string
  handler_type: 'builtin' | 'script' | 'readonly' | string
  handler_target?: string | null
  params: Record<string, any>
  execution_mode: 'subprocess' | 'thread' | string
  enabled: boolean
  is_builtin: boolean
  trigger_type: 'cron' | 'interval' | 'manual' | string
  cron_expr?: Record<string, any> | null
  interval_seconds?: number | null
  schedule_text: string
  skip_on_holiday: string
  timeout_seconds: number
  max_instances: number
  mutex_key?: string | null
  alert_enabled: boolean
  alert_channels: string[]
  alert_config: Record<string, any>
  workflow_node_key?: string | null
  referenced_by_workflows: WorkflowRef[]
  has_workflow_conflict: boolean
  next_run_at?: string | null
  last_run_at?: string | null
  last_status?: string | null
  last_duration_ms?: number | null
  active_run?: ScheduledJobRun | null
  created_at?: string | null
  updated_at?: string | null
}

class ScheduledJobsService {
  getSummary() {
    return apiService.get<JobSummary>('/scheduled-jobs/summary')
  }

  getNodes() {
    return apiService.get<{ items: SchedulerNode[] }>('/scheduled-jobs/nodes')
  }

  getHandlers() {
    return apiService.get<{
      builtin_handlers: BuiltinHandlerMeta[]
      whitelisted_scripts: string[]
      whitelist_dirs: string[]
      whitelist_module_prefixes: string[]
    }>('/scheduled-jobs/handlers')
  }

  listJobs(params?: {
    owner_node?: string
    category?: string
    enabled?: boolean
    conflict_only?: boolean
    keyword?: string
  }) {
    return apiService.get<{ items: ScheduledJob[]; total: number }>('/scheduled-jobs/jobs', { params })
  }

  createJob(payload: Partial<ScheduledJob>) {
    return apiService.post<ScheduledJob>('/scheduled-jobs/jobs', payload)
  }

  updateJob(jobId: number, payload: Partial<ScheduledJob>) {
    return apiService.put<ScheduledJob>(`/scheduled-jobs/jobs/${jobId}`, payload)
  }

  toggleJob(jobId: number, enabled: boolean) {
    return apiService.patch<ScheduledJob>(`/scheduled-jobs/jobs/${jobId}/toggle`, { enabled })
  }

  deleteJob(jobId: number) {
    return apiService.delete<{ deleted: boolean; id: number }>(`/scheduled-jobs/jobs/${jobId}`)
  }

  runJob(jobId: number, override_params?: Record<string, any>) {
    return apiService.post<{ run_id: string; status: string }>(`/scheduled-jobs/jobs/${jobId}/run`, {
      override_params: override_params || null,
    })
  }

  cancelRun(runId: string) {
    return apiService.post<ScheduledJobRun>(`/scheduled-jobs/runs/${runId}/cancel`)
  }

  listRuns(params?: {
    job_id?: number
    status?: string
    trigger_source?: string
    owner_node?: string
    limit?: number
    offset?: number
  }) {
    return apiService.get<{ items: ScheduledJobRun[]; total: number }>('/scheduled-jobs/runs', { params })
  }

  getRun(runId: string) {
    return apiService.get<ScheduledJobRun>(`/scheduled-jobs/runs/${runId}`)
  }

  testAlert(jobId: number) {
    return apiService.post<{ wechat: boolean | null; email: boolean | null; errors: Record<string, string> }>(
      `/scheduled-jobs/jobs/${jobId}/test-alert`
    )
  }
}

export const scheduledJobsService = new ScheduledJobsService()
