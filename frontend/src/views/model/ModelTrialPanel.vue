<template>
  <section class="tp-panel" data-testid="model-trial-panel">
    <div class="tp-card tp-head-card">
      <div class="tp-head-text">
        <h3>模型试算凭单 · 文本分类参数包</h3>
        <p>
          发布负责人先上传模型工件文件，对固定样例核对<strong>类别、得分与实际工件指纹</strong>，
          再凭试算凭单确认导入；同名参数包由不同团队并发试装时，只选择通过固定样例的一份。
        </p>
      </div>
      <div class="tp-head-actions">
        <span class="tp-exec-badge" :class="execution?.online ? 'is-online' : 'is-offline'" data-testid="execution-status">
          <i class="tp-dot" />
          执行侧接口{{ execution?.online ? '在线' : '断线' }}
          <em v-if="execution">{{ execution.updated_at }}</em>
        </span>
        <button
          class="btn"
          data-testid="execution-offline"
          type="button"
          :disabled="busy === 'execution' || !execution?.online"
          @click="toggleExecution(false)"
        >模拟执行侧断线</button>
        <button
          class="btn primary"
          data-testid="execution-online"
          type="button"
          :disabled="busy === 'execution' || !!execution?.online"
          @click="toggleExecution(true)"
        >恢复接口</button>
        <button class="btn" data-testid="trial-seed-demo" type="button" :disabled="busy === 'seed'" @click="seedDemo">
          载入同名演示包（A/B 两团队）
        </button>
        <button class="btn ghost" data-testid="trial-refresh" type="button" @click="reloadAll">刷新</button>
      </div>
    </div>

    <p v-if="notice" class="tp-notice" :class="notice.kind === 'ok' ? 'is-ok' : 'is-error'" role="alert" data-testid="trial-message">
      {{ notice.text }}
    </p>
    <p v-if="loadError" class="tp-notice is-error" role="alert" data-testid="trial-load-error">{{ loadError }}</p>

    <!-- 上传工件 -->
    <div class="tp-card">
      <h4 class="tp-card-title">1. 上传模型工件文件</h4>
      <form class="tp-upload-form" @submit.prevent="uploadArtifact">
        <label class="tp-field tp-file-field">
          <span>工件文件（JSON 参数包，其他文件按内容指纹兜底试算）</span>
          <input ref="fileInput" data-testid="trial-artifact-file" type="file" accept=".json,.txt,.zip,application/json" />
          <small v-if="selectedFile" class="tp-file-name">{{ selectedFile.name }}（{{ formatSize(selectedFile.size) }}）</small>
        </label>
        <label class="tp-field">
          <span>参数包名称（两份同名包填完全一致的名称）</span>
          <input
            v-model="uploadForm.package_name"
            data-testid="trial-package-name"
            list="tp-package-names"
            placeholder="例如：客服文本分类参数包"
          />
          <datalist id="tp-package-names">
            <option v-for="name in packageNames" :key="name" :value="name" />
          </datalist>
        </label>
        <label class="tp-field tp-narrow">
          <span>提交团队</span>
          <input v-model="uploadForm.team" data-testid="trial-team" placeholder="例如：星辰团队" />
        </label>
        <label class="tp-field tp-narrow">
          <span>包版本</span>
          <input v-model="uploadForm.version" data-testid="trial-version" placeholder="例如：2.4.1" />
        </label>
        <label class="tp-field tp-narrow">
          <span>发布负责人</span>
          <input v-model="ownerName" data-testid="trial-owner" />
        </label>
        <div class="tp-upload-action">
          <button class="btn primary" data-testid="trial-upload" type="submit" :disabled="busy === 'upload'">
            {{ busy === 'upload' ? '上传中…' : '上传并登记工件' }}
          </button>
        </div>
      </form>
    </div>

    <!-- 工件清单 -->
    <div class="tp-card">
      <h4 class="tp-card-title">2. 工件清单（同名包按工件 ID 与 SHA256 区分，互不覆盖）</h4>
      <div class="table-scroll">
        <table class="data-table tp-table">
          <thead>
            <tr>
              <th>工件编号</th><th>参数包名称</th><th>团队</th><th>文件</th><th>SHA256（实际工件指纹）</th>
              <th>规则</th><th>上传时间</th><th>试算范围</th><th>操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="art in artifacts" :key="art.id" :data-testid="`artifact-row-${art.id}`">
              <td class="tp-mono">{{ art.id }}</td>
              <td><strong>{{ art.package_name }}</strong><br /><span class="tp-sub">{{ art.version || '未标版本' }}{{ art.source === 'demo' ? ' · 演示' : '' }}</span></td>
              <td>{{ art.team || '—' }}</td>
              <td class="tp-ellipsis" :title="art.filename">{{ art.filename }}</td>
              <td class="tp-hash" :title="art.sha256" data-testid="artifact-hash">{{ shortHash(art.sha256) }}</td>
              <td>{{ art.inspection.rule_count }} 条<br /><span class="tp-sub">{{ art.inspection.engine_mode }}</span></td>
              <td class="tp-nowrap">{{ art.uploaded_at.slice(0, 16).replace('T', ' ') }}</td>
              <td>
                <select v-model="scopeMap[art.id]" :data-testid="`trial-scope-${art.id}`" class="tp-select">
                  <option value="ALL">全部固定样例（3 条）</option>
                  <option value="S-001">仅核心样例 S-001</option>
                  <option value="S-002">仅 S-002</option>
                  <option value="S-003">仅 S-003</option>
                </select>
              </td>
              <td class="row-actions">
                <button
                  class="btn primary tp-small-btn"
                  type="button"
                  :data-testid="`trial-run-${art.id}`"
                  :disabled="busy === `run-${art.id}`"
                  @click="runTrial(art)"
                >发起试算</button>
              </td>
            </tr>
            <tr v-if="!artifacts.length">
              <td colspan="9" class="empty-state">还没有模型工件，请先上传参数包文件，或载入同名演示包。</td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>

    <!-- 试算凭单 -->
    <div class="tp-card">
      <h4 class="tp-card-title">3. 模型试算凭单（每份同名试装独立可查，凭单号即对比重跑凭证）</h4>
      <div class="table-scroll">
        <table class="data-table tp-table">
          <thead>
            <tr>
              <th>试算凭单</th><th>同名包 / 团队</th><th>锁定工件指纹</th><th>固定样例结果</th>
              <th>结论</th><th>状态</th><th>登记模型</th><th>操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="trial in trials" :key="trial.id" :data-testid="`voucher-row-${trial.id}`" :data-status="trial.status">
              <td class="tp-mono">
                <strong :data-testid="`voucher-code-${trial.id}`">{{ trial.voucher_code }}</strong>
                <br /><span class="tp-sub">{{ trial.created_at.slice(5, 16).replace('T', ' ') }}</span>
              </td>
              <td>
                <strong>{{ trial.package_name }}</strong>
                <br /><span class="tp-sub">{{ trial.team || '未填团队' }} · {{ trial.artifact_filename }}</span>
              </td>
              <td class="tp-hash" :title="trial.artifact_sha256">{{ shortHash(trial.artifact_sha256, 10) }}</td>
              <td>
                <div v-for="r in trial.results" :key="r.sample_id" class="tp-result-line">
                  <span class="tp-mono">{{ r.sample_id }}</span>
                  <span :class="r.category_match ? 'tp-cat-ok' : 'tp-cat-bad'">{{ r.category || '无类别' }}</span>
                  <span class="tp-score">{{ r.score.toFixed(3) }}</span>
                  <span :class="r.passed ? 'tp-pass' : 'tp-fail'">{{ r.passed ? '通过' : '未过' }}</span>
                </div>
                <span v-if="!trial.results.length" class="tp-sub">等待执行侧交回证明</span>
              </td>
              <td>
                <span class="tp-badge" :class="trial.passed === true ? 'is-pass' : trial.passed === false ? 'is-fail' : 'is-pending'" data-testid="voucher-verdict">
                  {{ trial.passed === true ? '通过固定样例' : trial.passed === false ? '未通过' : '待证明' }}
                </span>
              </td>
              <td><span class="tp-status">{{ trial.status }}</span><br /><span v-if="trial.close_reason" class="tp-sub tp-close-reason" :title="trial.close_reason">已办结留档</span></td>
              <td class="tp-mono">{{ trial.registered_model_id ? `MODE-${String(trial.registered_model_id).padStart(4, '0')}` : '—' }}</td>
              <td class="row-actions tp-voucher-actions">
                <button class="link" type="button" :data-testid="`trial-detail-${trial.id}`" @click="openDetail(trial)">核对明细</button>
                <button
                  class="link"
                  type="button"
                  :data-testid="`receipt-auto-${trial.id}`"
                  :disabled="busy === `receipt-${trial.id}`"
                  @click="deliverProof(trial)"
                >{{ trial.results.length ? '补交迟到证明' : '交回试算证明' }}</button>
                <button
                  v-if="trial.status !== '已导入'"
                  class="link tp-import-link"
                  type="button"
                  :data-testid="`import-voucher-${trial.id}`"
                  :disabled="busy === `import-${trial.id}` || trial.passed !== true || trial.status === '已办结'"
                  :title="importTitle(trial)"
                  @click="doImport(trial)"
                >确认导入</button>
                <RouterLink
                  v-if="trial.status === '已导入'"
                  class="link tp-import-link"
                  :to="{ path: '/comparison', query: { voucher: trial.voucher_code } }"
                  :data-testid="`goto-comparison-${trial.id}`"
                >去对比重跑</RouterLink>
                <button
                  v-if="trial.status !== '已导入' && trial.status !== '已办结'"
                  class="link tp-close-link"
                  type="button"
                  :data-testid="`trial-close-${trial.id}`"
                  :disabled="busy === `close-${trial.id}`"
                  @click="doClose(trial)"
                >办结留档</button>
              </td>
            </tr>
            <tr v-if="!trials.length">
              <td colspan="8" class="empty-state">暂无试算凭单，对工件发起试算后会在此生成凭单。</td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>

    <!-- 执行侧模拟 + 回执归属 -->
    <div class="tp-card">
      <h4 class="tp-card-title">4. 执行侧模拟（领走工件 / 断线迟到回执 / 归属核对）</h4>
      <div class="tp-sim-grid">
        <div class="tp-sim-col">
          <p class="tp-sim-hint">
            执行侧已领走工件但未交证明时，可在此代执行侧领走作业；接口断线期间产生的回执在恢复后按凭单号归属。
          </p>
          <div class="table-scroll">
            <table class="data-table tp-table">
              <thead><tr><th>作业号</th><th>凭单</th><th>采用指纹</th><th>作业状态</th><th>操作</th></tr></thead>
              <tbody>
                <tr v-for="job in pendingJobs" :key="job.job_id" :data-testid="`job-row-${job.job_id}`">
                  <td class="tp-mono">{{ job.job_id }}</td>
                  <td class="tp-mono">{{ job.voucher_code }}</td>
                  <td class="tp-hash">{{ shortHash(job.artifact_sha256, 10) }}</td>
                  <td>{{ job.status }}{{ job.claimed_at ? ` · ${job.claimed_at.slice(11, 16)}` : '' }}</td>
                  <td>
                    <button class="btn tp-small-btn" type="button" :data-testid="`job-claim-${job.job_id}`"
                            :disabled="busy === `claim-${job.job_id}` || job.status !== 'queued'"
                            @click="claim(job)">领走工件</button>
                  </td>
                </tr>
                <tr v-if="!pendingJobs.length"><td colspan="5" class="empty-state">没有待领走的执行作业。</td></tr>
              </tbody>
            </table>
          </div>

          <form class="tp-receipt-form" @submit.prevent="submitManualReceipt">
            <h5>交回自定义结果回执</h5>
            <label class="tp-field">
              <span>归属凭单</span>
              <select v-model="receiptForm.code" data-testid="receipt-trial-select" class="tp-select">
                <option value="">请选择试算凭单</option>
                <option v-for="t in trials" :key="t.id" :value="t.voucher_code">{{ t.voucher_code }}（{{ t.team || t.package_name }}）</option>
              </select>
            </label>
            <label class="tp-field tp-narrow">
              <span>样例</span>
              <select v-model="receiptForm.sampleId" data-testid="receipt-sample" class="tp-select">
                <option v-for="s in samples" :key="s.sample_id" :value="s.sample_id">{{ s.sample_id }} {{ s.title }}</option>
              </select>
            </label>
            <label class="tp-field tp-narrow">
              <span>上报类别</span>
              <input v-model="receiptForm.category" data-testid="receipt-category" placeholder="如：售后退换" />
            </label>
            <label class="tp-field tp-narrow">
              <span>上报得分</span>
              <input v-model.number="receiptForm.score" data-testid="receipt-score" type="number" min="0" max="1" step="0.01" />
            </label>
            <label class="tp-field">
              <span>回执说明</span>
              <input v-model="receiptForm.note" data-testid="receipt-note" placeholder="如：断线恢复后迟到的通过证明" />
            </label>
            <button class="btn primary" data-testid="receipt-submit" type="submit" :disabled="busy === 'manual-receipt'">交回回执</button>
          </form>
        </div>

        <div class="tp-sim-col">
          <h5 class="tp-receipt-title">回执归属记录（{{ receipts.length }}）</h5>
          <div class="table-scroll tp-receipt-scroll">
            <table class="data-table tp-table" data-testid="receipt-table">
              <thead><tr><th>回执</th><th>归属凭单 / 试算</th><th>类型</th><th>到达时间</th><th>归属</th></tr></thead>
              <tbody>
                <tr v-for="r in receipts" :key="r.receipt_id" :data-testid="`receipt-row-${r.receipt_id}`">
                  <td class="tp-mono">{{ r.receipt_id }}</td>
                  <td class="tp-mono">
                    {{ r.voucher_code || '—' }}<br />
                    <span class="tp-sub">trial#{{ r.trial_id ?? '?' }} · {{ shortHash(r.artifact_sha256 || '', 8) }}</span>
                  </td>
                  <td><span class="tp-badge" :class="r.late ? 'is-late' : 'is-info'">{{ receiptKindLabel(r.kind) }}</span></td>
                  <td class="tp-nowrap">{{ r.arrived_at.slice(5, 16).replace('T', ' ') }}</td>
                  <td>
                    <span class="tp-badge" :class="r.correlation_status === '已归属' ? 'is-pass' : 'is-fail'"
                          :data-testid="`receipt-correlation-${r.receipt_id}`">
                      {{ r.correlation_status }}
                    </span>
                    <span v-if="r.artifact_mismatch" class="tp-warn">指纹不一致</span>
                  </td>
                </tr>
                <tr v-if="!receipts.length"><td colspan="5" class="empty-state">暂无回执。</td></tr>
              </tbody>
            </table>
          </div>
        </div>
      </div>
    </div>

    <!-- 凭单明细弹层 -->
    <div v-if="detail" class="modal-backdrop" data-testid="trial-detail-modal" @click.self="detail = null">
      <div class="modal tp-detail-modal" role="dialog" aria-modal="true">
        <div class="tp-detail-head">
          <div>
            <h3>试算凭单 {{ detail.voucher_code }}</h3>
            <p class="tp-sub">{{ detail.package_name }} · {{ detail.team }} · 工件 {{ detail.artifact_id }}</p>
          </div>
          <button class="btn" data-testid="trial-detail-close" type="button" @click="detail = null">关闭</button>
        </div>

        <div class="tp-identity">
          <div><span>实际工件文件</span><strong>{{ detail.artifact_filename }}</strong></div>
          <div><span>工件 SHA256（试算快照）</span><code :title="detail.artifact_sha256">{{ detail.artifact_sha256 }}</code></div>
          <div><span>当前状态 / 结论</span><strong>{{ detail.status }} / {{ detail.passed === null ? '待证明' : detail.passed ? '通过' : '未通过' }}</strong></div>
          <div v-if="detail.registered_model_id"><span>正式登记模型</span><strong class="tp-pass">MODE-{{ String(detail.registered_model_id).padStart(4, '0') }}</strong></div>
          <div v-if="detail.close_reason" class="tp-identity-wide"><span>办结原因</span><p class="tp-close-reason">{{ detail.close_reason }}</p></div>
        </div>

        <h5>固定样例核对（类别 / 得分 / 预期）</h5>
        <div class="table-scroll">
          <table class="data-table tp-table">
            <thead><tr><th>样例</th><th>样例文本</th><th>期望类别</th><th>试算类别</th><th>得分</th><th>标定预期分</th><th>合格线</th><th>判定</th></tr></thead>
            <tbody>
              <tr v-for="r in detail.results" :key="r.sample_id">
                <td class="tp-mono">{{ r.sample_id }}</td>
                <td class="tp-sample-text">{{ r.sample_text }}</td>
                <td>{{ r.expected_category }}</td>
                <td :class="r.category_match ? 'tp-cat-ok' : 'tp-cat-bad'"><strong>{{ r.category || '—' }}</strong></td>
                <td class="tp-score">{{ r.score.toFixed(4) }}</td>
                <td>{{ r.expected_score.toFixed(2) }}</td>
                <td>{{ r.pass_threshold.toFixed(2) }}</td>
                <td><span class="tp-badge" :class="r.passed ? 'is-pass' : 'is-fail'">{{ r.passed ? '通过' : '不通过' }}</span></td>
              </tr>
              <tr v-if="!detail.results.length"><td colspan="8" class="empty-state">执行侧尚未交回证明。</td></tr>
            </tbody>
          </table>
        </div>
        <p v-if="detail.overall_reason" class="tp-overall">总体判定：{{ detail.overall_reason }}</p>

        <h5>回执与流转记录（独立回查）</h5>
        <ul class="tp-timeline">
          <li v-for="ev in detail.events ?? []" :key="`${ev.at}-${ev.type}`">
            <time>{{ ev.at.slice(5, 16).replace('T', ' ') }}</time>
            <span class="tp-event-actor">{{ ev.actor }}</span>
            <span>{{ ev.detail }}</span>
          </li>
          <li v-if="!(detail.events ?? []).length" class="tp-sub">暂无流转记录。</li>
        </ul>

        <div class="page-actions tp-detail-actions">
          <RouterLink class="btn" :to="{ path: '/comparison', query: { voucher: detail.voucher_code } }">在对比视图重跑该凭单</RouterLink>
          <button
            v-if="detail.passed === true && detail.status !== '已导入'"
            class="btn primary"
            type="button"
            :data-testid="`detail-import-${detail.id}`"
            @click="doImport(detail)"
          >核对无误，确认导入为可用模型</button>
        </div>
      </div>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { RouterLink } from 'vue-router'

import {
  claimJob,
  closeTrial,
  createTrial,
  executionStatus,
  getTrial,
  importVoucher,
  listArtifacts,
  listReceipts,
  listSamples,
  listTrials,
  seedDemoArtifacts,
  setExecutionOnline,
  submitReceipt,
  uploadArtifact as uploadArtifactApi,
  type Artifact,
  type ExecutionStatus,
  type FixedSample,
  type Receipt,
  type Trial,
} from '@/api/trials'

const artifacts = ref<Artifact[]>([])
const trials = ref<Trial[]>([])
const receipts = ref<Receipt[]>([])
const samples = ref<FixedSample[]>([])
const execution = ref<ExecutionStatus | null>(null)
const detail = ref<Trial | null>(null)
const notice = ref<{ kind: 'ok' | 'error'; text: string } | null>(null)
const loadError = ref('')
const busy = ref('')
// 导入会在 model 模块新增正式登记行，通知外层共享表格刷新。
const emit = defineEmits<{ (event: 'imported', code: string): void }>()
const fileInput = ref<HTMLInputElement | null>(null)
const selectedFile = ref<File | null>(null)
const ownerName = ref('发布负责人')
const scopeMap = ref<Record<string, string>>({})
const uploadForm = ref({ package_name: '', team: '', version: '' })
const receiptForm = ref({ code: '', sampleId: 'S-001', category: '', score: 0.9, note: '' })

const packageNames = computed(() => Array.from(new Set(artifacts.value.map((a) => a.package_name))).filter(Boolean))

const pendingJobs = computed(() =>
  trials.value
    .filter((t) => t.status === '已派单' || t.status === '已领走')
    .map((t) => ({
      job_id: t.job_id || `JOB-${t.id}`,
      voucher_code: t.voucher_code,
      artifact_sha256: t.artifact_sha256,
      status: t.status === '已领走' ? 'claimed' : 'queued',
      claimed_at: t.picked_up_at,
      trialId: t.id,
    })),
)

function shortHash(value: string | null | undefined, length = 12): string {
  if (!value) return '—'
  return value.length > length + 2 ? `${value.slice(0, length)}…${value.slice(-4)}` : value
}

function formatSize(size: number): string {
  if (size < 1024) return `${size} B`
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`
  return `${(size / 1024 / 1024).toFixed(2)} MB`
}

function receiptKindLabel(kind: string): string {
  const map: Record<string, string> = {
    trial_result: '试算结果',
    passing_proof: '通过证明',
    late_replay: '迟到回执',
    unmatched: '未匹配回执',
  }
  return map[kind] || kind
}

function importTitle(trial: Trial): string {
  if (trial.status === '已办结') return '该凭单已办结（同名包已有入选凭单或负责人未选择），不能登记'
  if (trial.passed !== true) return '凭单未通过固定样例，不能导入'
  return '把通过核对的工件登记为可用模型'
}

function showNotice(kind: 'ok' | 'error', text: string) {
  notice.value = { kind, text }
}

async function reloadAll() {
  loadError.value = ''
  try {
    const [art, tr, rc, ex, sm] = await Promise.all([
      listArtifacts(),
      listTrials(),
      listReceipts(),
      executionStatus(),
      samples.value.length ? Promise.resolve({ items: samples.value }) : listSamples(),
    ])
    artifacts.value = art.items
    trials.value = tr.items
    receipts.value = rc.items
    execution.value = ex
    if (!samples.value.length) samples.value = sm.items
    for (const artItem of art.items) {
      if (!scopeMap.value[artItem.id]) scopeMap.value[artItem.id] = 'ALL'
    }
    if (detail.value) {
      const fresh = trials.value.find((t) => t.id === detail.value?.id)
      if (fresh) detail.value = await getTrial(fresh.voucher_code).then((r) => r.trial).catch(() => fresh)
    }
  } catch (error) {
    loadError.value = error instanceof Error ? error.message : '试算数据读取失败'
  }
}

function onFileChange() {
  selectedFile.value = fileInput.value?.files?.[0] ?? null
}

async function uploadArtifact() {
  notice.value = null
  const file = selectedFile.value || fileInput.value?.files?.[0]
  if (!file) {
    showNotice('error', '请先选择模型工件文件')
    return
  }
  if (!uploadForm.value.package_name.trim()) {
    showNotice('error', '请填写参数包名称；两份同名包必须填写完全一致的名称')
    return
  }
  busy.value = 'upload'
  try {
    const form = new FormData()
    form.append('file', file)
    form.append('package_name', uploadForm.value.package_name.trim())
    form.append('team', uploadForm.value.team.trim())
    form.append('version', uploadForm.value.version.trim())
    form.append('uploaded_by', ownerName.value || '发布负责人')
    const result = await uploadArtifactApi(form)
    showNotice('ok', `${result.message}；指纹 ${shortHash(result.artifact.sha256, 16)}`)
    selectedFile.value = null
    if (fileInput.value) fileInput.value.value = ''
    await reloadAll()
  } catch (error) {
    showNotice('error', error instanceof Error ? error.message : '工件上传失败')
  } finally {
    busy.value = ''
  }
}

async function seedDemo() {
  busy.value = 'seed'
  notice.value = null
  try {
    const result = await seedDemoArtifacts()
    showNotice('ok', result.created.length ? `已载入 ${result.created.length} 份同名演示参数包` : '同名演示参数包已存在，直接使用')
    await reloadAll()
  } catch (error) {
    showNotice('error', error instanceof Error ? error.message : '演示包载入失败')
  } finally {
    busy.value = ''
  }
}

async function toggleExecution(online: boolean) {
  busy.value = 'execution'
  try {
    const result = await setExecutionOnline(online, online ? '页面恢复执行侧接口' : '页面模拟执行侧断线')
    execution.value = result.execution
    showNotice('ok', online ? '执行侧接口已恢复，迟到回执可以交回并归属' : '执行侧已模拟断线，新试算将等待执行侧交证')
  } catch (error) {
    showNotice('error', error instanceof Error ? error.message : '执行侧控制失败')
  } finally {
    busy.value = ''
  }
}

async function runTrial(art: Artifact) {
  const scope = scopeMap.value[art.id] || 'ALL'
  const sampleIds = scope === 'ALL' ? null : [scope]
  busy.value = `run-${art.id}`
  notice.value = null
  try {
    const result = await createTrial(art.id, sampleIds, true)
    const t = result.trial
    const summary = t.results.map((r) => `${r.sample_id}:${r.category} ${r.score.toFixed(2)}`).join('；')
    showNotice('ok', `凭单 ${t.voucher_code} 已生成${t.results.length ? `，试算结果：${summary}` : '，等待执行侧交回证明'}`)
    await reloadAll()
  } catch (error) {
    showNotice('error', error instanceof Error ? error.message : '发起试算失败')
  } finally {
    busy.value = ''
  }
}

async function openDetail(trial: Trial) {
  try {
    const result = await getTrial(trial.voucher_code)
    detail.value = result.trial
  } catch {
    detail.value = trial
  }
}

async function deliverProof(trial: Trial) {
  busy.value = `receipt-${trial.id}`
  notice.value = null
  try {
    const result = await submitReceipt({
      voucher_code: trial.voucher_code,
      auto_compute: true,
      late: trial.results.length > 0,
      kind: trial.results.length ? 'late_replay' : undefined,
      note: '页面模拟执行侧交回试算证明（按凭单锁定的实际工件计算）',
    })
    showNotice(
      result.matched ? 'ok' : 'error',
      result.matched
        ? `回执 ${result.receipt.receipt_id} 已归属凭单 ${trial.voucher_code}，结论：${result.trial?.passed ? '通过固定样例' : '未通过'}`
        : '回执未能归属到任何试算',
    )
    await reloadAll()
    if (detail.value?.voucher_code === trial.voucher_code) await openDetail(trial)
  } catch (error) {
    showNotice('error', error instanceof Error ? error.message : '回执交回失败')
  } finally {
    busy.value = ''
  }
}

async function claim(job: { job_id: string }) {
  busy.value = `claim-${job.job_id}`
  try {
    await claimJob(job.job_id)
    showNotice('ok', `执行侧已领走作业 ${job.job_id}，工件指纹已随作业锁定`)
    await reloadAll()
  } catch (error) {
    showNotice('error', error instanceof Error ? error.message : '领走作业失败')
  } finally {
    busy.value = ''
  }
}

async function submitManualReceipt() {
  if (!receiptForm.value.code) {
    showNotice('error', '请选择回执归属的试算凭单')
    return
  }
  if (!receiptForm.value.category.trim()) {
    showNotice('error', '请填写上报类别，或使用每行的「交回试算证明」由引擎按工件计算')
    return
  }
  busy.value = 'manual-receipt'
  try {
    const result = await submitReceipt({
      voucher_code: receiptForm.value.code,
      results: [{
        sample_id: receiptForm.value.sampleId,
        category: receiptForm.value.category.trim(),
        score: Number(receiptForm.value.score),
      }],
      note: receiptForm.value.note || '页面手工交回执行侧回执',
    })
    showNotice(result.matched ? 'ok' : 'error',
      result.matched ? `自定义回执已归属 ${receiptForm.value.code}` : '自定义回执未能归属')
    receiptForm.value.note = ''
    await reloadAll()
  } catch (error) {
    showNotice('error', error instanceof Error ? error.message : '回执提交失败')
  } finally {
    busy.value = ''
  }
}

async function doClose(trial: Trial) {
  busy.value = `close-${trial.id}`
  try {
    const result = await closeTrial(trial.voucher_code, '发布负责人在同名包中未选择该试算，办结留档')
    showNotice('ok', `凭单 ${result.trial.voucher_code} 已办结，数据保留可独立回查`)
    await reloadAll()
  } catch (error) {
    showNotice('error', error instanceof Error ? error.message : '办结失败')
  } finally {
    busy.value = ''
  }
}

async function doImport(trial: Trial) {
  busy.value = `import-${trial.id}`
  notice.value = null
  try {
    const result = await importVoucher(trial.voucher_code, { 负责人: ownerName.value || '发布负责人' })
    const model = result.model_entry
    showNotice(
      'ok',
      `${result.message}${model ? `；登记编号 ${model['登记编号']}，工件指纹 ${shortHash(String(model['工件SHA256']), 16)}` : ''}`,
    )
    detail.value = null
    await reloadAll()
    emit('imported', trial.voucher_code)
  } catch (error) {
    showNotice('error', error instanceof Error ? error.message : '确认导入失败')
    await reloadAll()
  } finally {
    busy.value = ''
  }
}

onMounted(() => {
  fileInput.value?.addEventListener('change', onFileChange)
  void reloadAll()
})
</script>

<style scoped>
.tp-panel { display: flex; flex-direction: column; gap: 14px; margin: 16px 0 22px; }
.tp-card { background: #fff; border: 1px solid var(--border, #cfdbd5); border-radius: 12px; padding: 16px 18px; }
.tp-head-card { display: flex; justify-content: space-between; gap: 18px; align-items: flex-start; flex-wrap: wrap; border-left: 4px solid #175849; }
.tp-head-text h3 { margin: 0 0 6px; font-size: 18px; color: #163e32; }
.tp-head-text p { margin: 0; max-width: 760px; color: #50665e; font-size: 13px; line-height: 1.7; }
.tp-head-actions { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
.tp-exec-badge { display: inline-flex; align-items: center; gap: 6px; font-size: 12px; font-weight: 700; padding: 6px 10px; border-radius: 999px; border: 1px solid; }
.tp-exec-badge em { font-style: normal; font-weight: 400; opacity: 0.75; }
.tp-exec-badge.is-online { color: #166534; background: #ecfdf3; border-color: #86efac; }
.tp-exec-badge.is-offline { color: #b42318; background: #fef3f2; border-color: #fda29b; }
.tp-dot { width: 8px; height: 8px; border-radius: 50%; background: currentColor; display: inline-block; }
.tp-notice { margin: 0; padding: 10px 14px; border-radius: 8px; font-size: 13px; line-height: 1.6; }
.tp-notice.is-ok { background: #ecfdf3; border: 1px solid #86efac; color: #166534; }
.tp-notice.is-error { background: #fef3f2; border: 1px solid #fda29b; color: #b42318; }
.tp-card-title { margin: 0 0 12px; font-size: 15px; color: #163e32; }
.tp-upload-form { display: grid; grid-template-columns: 2fr 1.6fr 1fr 0.9fr 0.9fr auto; gap: 12px; align-items: end; }
.tp-field { display: flex; flex-direction: column; gap: 5px; font-size: 12px; color: #50665e; min-width: 0; }
.tp-field input, .tp-field select, .tp-select { font: inherit; padding: 8px 10px; border: 1px solid #9eafa4; border-radius: 6px; background: #fff; min-width: 0; width: 100%; }
.tp-file-field input[type='file'] { padding: 6px; font-size: 12px; }
.tp-file-name { color: #175849; word-break: break-all; }
.tp-upload-action { display: flex; align-items: flex-end; }
.tp-table th { white-space: nowrap; }
.tp-table td { font-size: 12.5px; vertical-align: top; }
.tp-mono, .tp-hash, code { font-family: 'IBM Plex Mono', ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 11.5px; }
.tp-hash { color: #475569; white-space: nowrap; }
.tp-ellipsis { max-width: 180px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.tp-nowrap { white-space: nowrap; }
.tp-sub { color: #7a8a82; font-size: 11.5px; }
.tp-small-btn { min-height: 32px; padding: 4px 10px; font-size: 12px; }
.tp-result-line { display: flex; gap: 6px; align-items: center; font-size: 12px; white-space: nowrap; margin-bottom: 2px; }
.tp-score { font-family: 'IBM Plex Mono', monospace; font-weight: 700; }
.tp-cat-ok { color: #166534; font-weight: 700; }
.tp-cat-bad { color: #b42318; font-weight: 700; }
.tp-pass { color: #166534; font-weight: 700; }
.tp-fail { color: #b42318; font-weight: 700; }
.tp-badge { display: inline-block; padding: 2px 8px; border-radius: 999px; font-size: 11.5px; font-weight: 700; white-space: nowrap; border: 1px solid transparent; }
.tp-badge.is-pass { background: #ecfdf3; color: #166534; border-color: #86efac; }
.tp-badge.is-fail { background: #fef3f2; color: #b42318; border-color: #fda29b; }
.tp-badge.is-pending { background: #f1f5f9; color: #475569; border-color: #cbd5e1; }
.tp-badge.is-late { background: #fff7ed; color: #9a3412; border-color: #fdba74; }
.tp-badge.is-info { background: #eff6ff; color: #1d4ed8; border-color: #93c5fd; }
.tp-status { font-weight: 700; color: #344e40; white-space: nowrap; }
.tp-close-reason { max-width: 260px; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
.tp-voucher-actions { flex-direction: column; align-items: flex-start; gap: 4px; }
.tp-import-link { font-weight: 700; }
.tp-close-link { color: #9a3412; }
.tp-warn { display: block; color: #b42318; font-size: 11px; font-weight: 700; }
.tp-sim-grid { display: grid; grid-template-columns: minmax(0, 1.25fr) minmax(0, 1fr); gap: 18px; }
.tp-sim-hint { margin: 0 0 10px; font-size: 12.5px; color: #50665e; line-height: 1.7; }
.tp-receipt-form { margin-top: 14px; display: grid; grid-template-columns: 2fr 1fr 1fr 1fr; gap: 10px; align-items: end; padding: 12px; background: #f6f9f7; border: 1px dashed #9eafa4; border-radius: 10px; }
.tp-receipt-form h5 { grid-column: 1 / -1; margin: 0; font-size: 13px; color: #163e32; }
.tp-receipt-form .tp-field:nth-of-type(5) { grid-column: auto; }
.tp-receipt-title { margin: 0 0 10px; font-size: 13px; color: #163e32; }
.tp-receipt-scroll { max-height: 420px; }
.tp-detail-modal { width: min(980px, 100%); }
.tp-detail-head { display: flex; justify-content: space-between; gap: 12px; align-items: flex-start; }
.tp-detail-head h3 { margin: 0 0 4px; font-size: 19px; }
.tp-identity { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px; margin: 14px 0; padding: 12px; background: #f6f9f7; border: 1px solid var(--border, #cfdbd5); border-radius: 10px; }
.tp-identity > div { display: flex; flex-direction: column; gap: 3px; min-width: 0; }
.tp-identity span { font-size: 11.5px; color: #50665e; }
.tp-identity strong, .tp-identity code { word-break: break-all; }
.tp-identity-wide { grid-column: 1 / -1; }
.tp-sample-text { max-width: 260px; color: #334155; }
.tp-overall { font-size: 13px; color: #344e40; background: #e6ede7; border-radius: 8px; padding: 8px 12px; }
.tp-timeline { list-style: none; margin: 8px 0 0; padding: 0; max-height: 220px; overflow-y: auto; border: 1px solid var(--border, #cfdbd5); border-radius: 8px; }
.tp-timeline li { display: grid; grid-template-columns: 86px 92px 1fr; gap: 8px; padding: 7px 10px; border-bottom: 1px solid #eef2ef; font-size: 12.5px; line-height: 1.6; }
.tp-timeline time { color: #7a8a82; font-family: monospace; }
.tp-event-actor { color: #175849; font-weight: 700; }
.tp-detail-actions { margin-top: 16px; justify-content: flex-end; }
@media (max-width: 1100px) {
  .tp-upload-form { grid-template-columns: 1fr 1fr; }
  .tp-sim-grid { grid-template-columns: 1fr; }
  .tp-receipt-form { grid-template-columns: 1fr 1fr; }
}
@media (max-width: 640px) {
  .tp-upload-form, .tp-receipt-form, .tp-identity { grid-template-columns: 1fr; }
  .tp-timeline li { grid-template-columns: 1fr; gap: 2px; }
}
</style>
