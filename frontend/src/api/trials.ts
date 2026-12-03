/** 模型试算凭单 / 执行侧回执 / 对比重跑 的接口封装与类型。 */
import { request } from './client'

export interface FixedSample {
  sample_id: string
  title: string
  text: string
  expected_category: string
  expected_score: number
  pass_threshold: number
}

export interface ArtifactInspection {
  ok: boolean
  kind: string
  engine_mode: string
  categories: string[]
  rule_count: number
  temperature?: number
  default_category?: string | null
  message: string
}

export interface Artifact {
  id: string
  package_name: string
  team: string
  version: string
  filename: string
  content_type: string
  size: number
  sha256: string
  storage_path?: string
  uploaded_at: string
  uploaded_by: string
  source: string
  demo_key?: string | null
  inspection: ArtifactInspection
}

export interface SampleResult {
  sample_id: string
  sample_title?: string
  sample_text?: string
  expected_category: string
  expected_score: number
  pass_threshold: number
  category: string
  score: number
  probabilities?: Record<string, number>
  category_match: boolean
  score_pass: boolean
  passed: boolean
  reasons: string[]
  evidence?: string
  engine_mode?: string
  hit_counts?: Record<string, number>
}

export interface Receipt {
  receipt_id: string
  job_id?: string | null
  voucher_code: string
  trial_id: number
  artifact_id: string
  package_name?: string
  artifact_sha256: string
  reported_artifact_sha256?: string | null
  artifact_mismatch: boolean
  proof_hash?: string | null
  kind: string
  results: SampleResult[]
  auto_compute: boolean
  late: boolean
  note: string
  arrived_at: string
  correlation_status: string
  correlation_key?: string | null
}

export interface TrialEvent {
  at: string
  actor: string
  type: string
  target?: string | null
  detail: string
}

export interface Trial {
  id: number
  voucher_code: string
  artifact_id: string
  package_name: string
  team: string
  artifact_version: string
  artifact_filename: string
  artifact_sha256: string
  artifact_size: number
  sample_ids: string[]
  owner: string
  status: string
  passed: boolean | null
  results: SampleResult[]
  overall_reason: string
  job_id: string | null
  receipt_ids: string[]
  selected: boolean
  registered_model_id: number | null
  note: string
  created_at: string
  dispatched_at: string
  picked_up_at: string | null
  completed_at: string | null
  imported_at: string | null
  closed_at: string | null
  close_reason: string | null
  reruns: unknown[]
  receipts?: Receipt[]
  events?: TrialEvent[]
  artifact?: Artifact | null
}

export interface ExecutionStatus {
  online: boolean
  updated_at: string
  note: string
}

export interface ArtifactRef {
  artifact_id: string
  filename: string
  sha256: string
  size?: number
}

export interface SideReport {
  voucher_code: string
  trial_id: number
  trial_status: string
  passed: boolean | null
  package_name: string
  team: string
  rerun_at: string
  original_artifact: ArtifactRef
  executed_artifact: ArtifactRef & { stored_on_disk: boolean }
  artifact_consistent: boolean
  results_consistent: boolean
  results: SampleResult[]
  original_results: SampleResult[]
}

export interface RerunSummary {
  samples: { sample_id: string; expected_category: string; entries: unknown[] }[]
  all_artifacts_consistent: boolean
  all_results_reproducible: boolean
}

export interface TrialComparison {
  id: number
  code: string
  name: string
  voucher_codes: string[]
  package_name: string
  created_at: string
  created_by: string
  mirror_row_id: number | null
  rerun_count: number
  last_rerun: { rerun_at: string; sides: SideReport[] } | null
  sides?: SideReport[] | null
}

export interface Registration {
  model_id: number
  model_no: string
  voucher_code: string
  trial_id: number
  package_name: string
  team: string
  artifact_id: string
  artifact_filename: string
  artifact_sha256: string
  avg_score: number
  owner: string
  registered_at: string
}

interface Envelope<T> {
  ok?: boolean
  message?: string
  [key: string]: unknown
}

async function requestJson<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await request(path, init)
  const data = (await response.json().catch(() => null)) as T & Envelope<T> | null
  if (!response.ok) {
    const message =
      (data && (data as { message?: string; detail?: string }).message) ||
      (data && (data as { detail?: string }).detail) ||
      `接口返回 ${response.status}`
    throw new Error(typeof message === 'string' ? message : `接口返回 ${response.status}`)
  }
  return data as T
}

function post<T>(path: string, body: unknown): Promise<T> {
  return requestJson<T>(path, { method: 'POST', body: JSON.stringify(body ?? {}) })
}

export function listSamples(): Promise<{ items: FixedSample[]; total: number }> {
  return requestJson('/api/model/trial-samples')
}

export function listArtifacts(packageName = ''): Promise<{ items: Artifact[]; total: number }> {
  const query = packageName ? `?package_name=${encodeURIComponent(packageName)}` : ''
  return requestJson(`/api/model/trial-artifacts${query}`)
}

export function uploadArtifact(form: FormData): Promise<{ ok: boolean; artifact: Artifact; message: string }> {
  // 不要带 JSON Content-Type，浏览器会自动补 multipart boundary。
  return requestJson('/api/model/trial-artifacts', { method: 'POST', body: form, headers: {} })
}

export function seedDemoArtifacts(): Promise<{ ok: boolean; created: string[]; artifacts: Artifact[] }> {
  return post('/api/model/trial-artifacts/seed-demo', {})
}

export function executionStatus(): Promise<ExecutionStatus> {
  return requestJson('/api/model/execution/status')
}

export function setExecutionOnline(online: boolean, reason = ''): Promise<{ ok: boolean; execution: ExecutionStatus }> {
  return post('/api/model/execution/control', { online, reason })
}

export function createTrial(
  artifactId: string,
  sampleIds: string[] | null = null,
  autoDeliver = true,
): Promise<{ ok: boolean; trial: Trial; voucher_code: string; message: string }> {
  return post('/api/model/trials', { artifact_id: artifactId, sample_ids: sampleIds, auto_deliver: autoDeliver })
}

export function listTrials(): Promise<{ items: Trial[]; total: number }> {
  return requestJson('/api/model/trials')
}

export function getTrial(codeOrId: string | number): Promise<{ trial: Trial }> {
  return requestJson(`/api/model/trials/${encodeURIComponent(String(codeOrId))}`)
}

export function claimJob(jobId: string): Promise<{ ok: boolean; job: Record<string, unknown>; trial: Trial | null }> {
  return post(`/api/model/execution/jobs/${encodeURIComponent(jobId)}/claim`, {})
}

export interface ReceiptInput {
  voucher_code?: string
  trial_id?: number | string
  job_id?: string
  artifact_sha256?: string
  kind?: string
  late?: boolean
  note?: string
  auto_compute?: boolean
  results?: { sample_id: string; category: string; score: number }[]
}

export function submitReceipt(input: ReceiptInput): Promise<{
  ok: boolean
  matched: boolean
  receipt: Receipt
  trial: Trial | null
  correlation: Record<string, unknown>
}> {
  return post('/api/model/execution/receipts', input)
}

export function listReceipts(): Promise<{ items: Receipt[]; total: number }> {
  return requestJson('/api/model/receipts')
}

export function closeTrial(code: string, reason = ''): Promise<{ ok: boolean; trial: Trial; message: string }> {
  return post(`/api/model/trials/${encodeURIComponent(code)}/close`, { reason })
}

export interface ImportResult {
  ok: boolean
  already_registered?: boolean
  message: string
  trial: Trial
  model_entry: Record<string, string | number | boolean> | null
  registration: Registration | null
}

export function importVoucher(code: string, body: { 负责人?: string; 版本号?: string } = {}): Promise<ImportResult> {
  return post(`/api/model/vouchers/${encodeURIComponent(code)}/import`, body)
}

export function listRegistrations(): Promise<{ items: Registration[]; total: number }> {
  return requestJson('/api/model/trial-registrations')
}

export function listComparisons(): Promise<{ items: TrialComparison[]; total: number }> {
  return requestJson('/api/comparison/trial-comparisons')
}

export function createComparison(name: string, voucherCodes: string[]): Promise<{ ok: boolean; comparison: TrialComparison; message: string }> {
  return post('/api/comparison/trial-comparisons', { name, voucher_codes: voucherCodes })
}

export function rerunComparison(id: number | string): Promise<{
  ok: boolean
  comparison: TrialComparison
  sides: SideReport[]
  summary: RerunSummary
}> {
  return post(`/api/comparison/trial-comparisons/${encodeURIComponent(String(id))}/rerun`, {})
}

export function rerunVouchers(codes: string[]): Promise<{ ok: boolean; rerun_at: string; sides: SideReport[]; summary: RerunSummary }> {
  return post('/api/comparison/trial-rerun', { voucher_codes: codes })
}
