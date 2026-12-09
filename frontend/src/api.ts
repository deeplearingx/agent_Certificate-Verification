export type TaskStatus = 'pending' | 'running' | 'completed' | 'failed' | 'cancelled' | 'cancelling'
export type Task = {
  task_id: string; status: TaskStatus; filename: string; created_at: string; updated_at: string;
  progress: number; current_step: string | null; logs: string[]; warnings: string[]; errors: string[];
  report_path: string | null; certificate_no: string | null; outcome: AnalyticsOutcome; check_outcomes: Record<string, AnalyticsOutcome>; review_status: string | null; review_note: string | null; reviewed_at: string | null;
}
export type TaskList = { items: Task[]; total: number }
export type ModelProvider = 'server' | 'deepseek' | 'qwen' | 'zhipu' | 'siliconflow'
export type VerificationSettings = { model: string; has_api_key: boolean; selected_provider: ModelProvider; saved: Record<ModelProvider, { model: string; api_base: string; has_api_key: boolean }> }
export type TaskVerificationOptions = { provider: ModelProvider; model: string }
export type VerificationSettingsUpdate = { provider: ModelProvider; model: string; api_key: string; api_base: string }
export type SystemLlmSettings = {
  api_base: string
  model: string
  has_server_api_key: boolean
  server_api_key_masked: string
  temperature: number
  max_tokens: number
  topk: number
  batch_size: number
  max_workers: number
  use_llm_verification: boolean
  use_llm_location_check: boolean
}
export type SystemVerificationSettings = {
  cnas_effective_date_policy: 'strict' | 'warn_only'
  default_fallback_policy: 'pass' | 'review'
  default_cycle: string
  default_temp_range: string
  default_humidity_range: string
  default_temp_delta: string
  parameter_enable_branch_adapters: boolean
  parameter_planner_mode: 'live' | 'shadow' | 'off'
  parameter_semantic_auditor_mode: 'live' | 'shadow' | 'off'
  task_timeout_seconds: number
  mineru_parse_timeout_seconds: number
  reuse_stale_md_source_match: boolean
}
export type SystemPathsSettings = {
  embed_model_path: string
  cnas_db_dir: string
  temperature_db_dir: string
  general_cycle_db_dir: string
  huawei_cycle_db_dir: string
  address_db_dir: string
  local_pdf_dir: string
  local_md_dir: string
  local_json_dir: string
  final_reports_dir: string
  reports_dir: string
}
export type PathStatusItem = { resolved: string; exists: boolean; ready: boolean }
export type SystemSettings = {
  env_file: string
  env_exists: boolean
  llm: SystemLlmSettings
  verification: SystemVerificationSettings
  paths: SystemPathsSettings
  path_status: Record<string, PathStatusItem>
}
export type SystemSettingsUpdate = {
  llm?: Partial<Omit<SystemLlmSettings, 'has_server_api_key' | 'server_api_key_masked'>> & {
    server_api_key?: string
    clear_server_api_key?: boolean
  }
  verification?: Partial<SystemVerificationSettings>
  paths?: Partial<SystemPathsSettings>
}
export type LlmTestRequest = { provider: ModelProvider; model?: string; api_key?: string; api_base?: string }
export type LlmTestResult = { ok: boolean; provider: string; model: string; api_base: string; latency_ms: number; message: string }
export type EnvironmentDiagnostics = {
  python: { version: string; executable: string; platform: string; recommended_ok: boolean }
  torch: { installed: boolean; version: string; cuda_available: boolean; device_count: number; device_name: string; error?: string }
  mineru: { installed: boolean; version: string }
  dependencies: Array<{ name: string; installed: boolean }>
  embedding_model: { path: string; exists: boolean; ready: boolean }
  env_config: { env_file: string; env_exists: boolean; has_server_api_key: boolean; encryption_key_ready: boolean }
  frontend_build: { dist_index: string; ready: boolean }
  install_meta: Record<string, unknown>
  knowledge_bases: KnowledgeStatus[]
}
export type Overview = { total: number; counts: Record<string, number>; recent: Task[] }
export type AnalyticsOutcome = 'PASS' | 'REVIEW' | 'FAIL' | 'ERROR' | 'UNKNOWN'
export type Analytics = {
  start: string; end: string; total: number; outcomes: Record<AnalyticsOutcome, number>;
  daily: Array<{ date: string; total: number } & Record<AnalyticsOutcome, number>>;
  issues: Array<{ check: string; status: AnalyticsOutcome; name: string; value: number }>;
  portrait: Array<{ key: string; label: string; status: AnalyticsOutcome; count: number; checks: Record<string, AnalyticsOutcome> }>;
  matrix: Array<{ instrument: string; check: string; rate: number | null; count: number }>;
  instruments: string[];
  scatter: Array<{ task_id: string; filename: string; points: number; seconds: number; outcome: AnalyticsOutcome }>;
  attention: Array<{ task_id: string; filename: string; certificate_no: string | null; outcome: AnalyticsOutcome; instrument: string; created_at: string }>;
  check_counts: Record<string, Record<AnalyticsOutcome, number>>;
}
export type SyncResponse = {
  success: boolean; kb_version: string; kb_type: string; collection: string;
  changes: Record<string, number>; validation_warnings: string[]; error_message: string;
  duration_seconds: number; total_after_sync: number; needs_rebuild: boolean;
}
export type KnowledgeHistory = { timestamp: string | null; kb_version: string | null; success: boolean; adds: number; updates: number; deletes: number; total: number; error_message: string }
export type KnowledgeStatus = { type: string; label: string; available: boolean; usable: boolean; count: number | null; collection: string; version: string | null; updated_at: string | null; history: KnowledgeHistory[] }
export type KnowledgeSearch = { type: string; query: string; used_fallback: boolean; hits: Array<{ content: string; source: string; distance: number }> }
export type KnowledgeSyncOptions = { sheetName: string; idColumn: string; textColumn: string }
export type CnasParseResult = { parse_id: string; filename: string; backend: string; cache_hit: boolean; warnings: string[]; preview: { total: number; instrument_count: number; instruments: string[]; records_preview: Array<Record<string, string>> } }
export type ReviewEvent = { status: string; note: string; reviewer: string; created_at: string }

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, init)
  if (!response.ok) {
    let message = `请求失败（${response.status}）`
    try { const body = await response.json(); message = body.detail || body.error_message || message } catch { /* response may be plain text */ }
    throw new Error(message)
  }
  return response.json() as Promise<T>
}

export const api = {
  tasks: (search = '', limit = 50, offset = 0) => request<TaskList>(`/api/v1/tasks?search=${encodeURIComponent(search)}&limit=${limit}&offset=${offset}`),
  activeTasks: () => request<TaskList>('/api/v1/tasks?active=true&limit=200'),
  verificationSettings: () => request<VerificationSettings>('/api/v1/verification-settings'),
  saveVerificationSettings: (settings: VerificationSettingsUpdate) => request<VerificationSettings>('/api/v1/verification-settings', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(settings) }),
  systemSettings: () => request<SystemSettings>('/api/v1/system-settings'),
  saveSystemSettings: (settings: SystemSettingsUpdate) => request<SystemSettings>('/api/v1/system-settings', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(settings) }),
  testLlmConnection: (payload: LlmTestRequest) => request<LlmTestResult>('/api/v1/system-settings/test-llm', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) }),
  environmentDiagnostics: () => request<EnvironmentDiagnostics>('/api/v1/system-settings/diagnostics'),
  task: (id: string) => request<Task>(`/api/v1/tasks/${id}`),
  overview: () => request<Overview>('/api/v1/overview'),
  analytics: (start: string, end: string, instrument = '') => request<Analytics>(`/api/v1/analytics?start=${encodeURIComponent(start)}&end=${encodeURIComponent(end)}&instrument=${encodeURIComponent(instrument)}`),
  report: (id: string) => request<{ report: string }>(`/api/v1/tasks/${id}/report`),
  checks: (id: string) => request<Record<string, string | null>>(`/api/v1/tasks/${id}/checks`),
  create: (file: File, settings: TaskVerificationOptions) => { const data = new FormData(); data.append('file', file); data.append('provider', settings.provider); data.append('model', settings.model); return request<{ task_id: string }>('/api/v1/tasks/verify', { method: 'POST', body: data }) },
  cancel: (id: string) => request<{ status: string }>(`/api/v1/tasks/${id}/cancel`, { method: 'POST' }),
  deleteTask: (id: string) => request<{ deleted: string[] }>(`/api/v1/tasks/${id}`, { method: 'DELETE' }),
  deleteTasks: (ids: string[]) => request<{ deleted: string[]; missing: string[] }>('/api/v1/tasks/delete', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ task_ids: ids }) }),
  review: (id: string, status: string, note: string, reviewer: string) => request<Task>(`/api/v1/tasks/${id}/review`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ status, note, reviewer }) }),
  reviews: (id: string) => request<ReviewEvent[]>(`/api/v1/tasks/${id}/reviews`),
  sync: (file: File, kbType: string, version: string, options: KnowledgeSyncOptions) => { const data = new FormData(); data.append('file', file); data.append('kb_type', kbType); if (version) data.append('kb_version', version); data.append('sheet_name', options.sheetName); data.append('id_column', options.idColumn); data.append('text_column', options.textColumn); return request<SyncResponse>('/api/v1/knowledge-base/sync', { method: 'POST', body: data }) },
  parseCnas: (file: File, forceReparse = false) => { const data = new FormData(); data.append('file', file); data.append('force_reparse', String(forceReparse)); return request<CnasParseResult>('/api/v1/knowledge-base/cnas/parse', { method: 'POST', body: data }) },
  syncCnas: (parseId: string, version: string) => request<SyncResponse>('/api/v1/knowledge-base/cnas/sync', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ parse_id: parseId, kb_version: version }) }),
  knowledgeStatus: () => request<KnowledgeStatus[]>('/api/v1/knowledge-base/status'),
  knowledgeSearch: (kbType: string, query: string) => request<KnowledgeSearch>(`/api/v1/knowledge-base/search?kb_type=${encodeURIComponent(kbType)}&query=${encodeURIComponent(query)}&limit=5`),
}

export const statusLabel: Record<TaskStatus, string> = {
  pending: '排队中', running: '核验中', completed: '已完成', failed: '执行失败', cancelled: '已取消', cancelling: '取消中',
}
export const formatDate = (value: string) => new Date(value).toLocaleString('zh-CN', { hour12: false })
