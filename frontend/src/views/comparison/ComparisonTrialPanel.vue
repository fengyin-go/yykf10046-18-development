<template>
  <section class="cp-panel" data-testid="comparison-trial-panel">
    <div class="cp-card cp-head-card">
      <div>
        <h3>试算凭单对比 · 重跑实际工件</h3>
        <p>
          用模型导入时给出的试算凭单调用磁盘上的实际工件重跑固定样例；每侧报告同时给出
          <strong>凭单快照指纹</strong>与<strong>执行端实际采用工件指纹</strong>，可逐侧对证。
          接口恢复后，迟到回执归属可在模型版本页「回执归属记录」中按凭单核对。
        </p>
      </div>
      <button class="btn ghost" data-testid="cmp-refresh" type="button" @click="reload">刷新对比</button>
    </div>

    <p v-if="notice" class="cp-notice" :class="notice.kind === 'ok' ? 'is-ok' : 'is-error'" role="alert" data-testid="cmp-message">
      {{ notice.text }}
    </p>
    <p v-if="loadError" class="cp-notice is-error" role="alert">{{ loadError }}</p>

    <!-- 建立对比 / 按凭单直接重跑 -->
    <div class="cp-card">
      <h4 class="cp-card-title">选择两份同名试装凭单</h4>
      <form class="cp-create-form" @submit.prevent="submitCreate">
        <label class="cp-field">
          <span>对比名称（可留空）</span>
          <input v-model="createForm.name" data-testid="cmp-name" placeholder="例如：同名参数包 A/B 试算对比" />
        </label>
        <label class="cp-field">
          <span>凭单 A</span>
          <input v-model="createForm.a" data-testid="cmp-input-a" placeholder="TV-日期-xxxxxx" />
        </label>
        <label class="cp-field">
          <span>凭单 B</span>
          <input v-model="createForm.b" data-testid="cmp-input-b" placeholder="TV-日期-xxxxxx" />
        </label>
        <div class="cp-form-actions">
          <button class="btn primary" data-testid="cmp-create" type="submit" :disabled="busy === 'create'">
            {{ busy === 'create' ? '建立中…' : '建立对比并保存' }}
          </button>
          <button class="btn" data-testid="cmp-rerun-inputs" type="button" :disabled="busy === 'rerun-inputs'" @click="rerunInputs">
            直接重跑两侧凭单
          </button>
        </div>
      </form>
      <p v-if="initialVoucher" class="cp-query-hint" data-testid="cmp-query-hint">
        已从模型导入页带入凭单 <code>{{ initialVoucher }}</code>，正在调用其实际工件…
      </p>
    </div>

    <!-- 已保存对比 -->
    <div class="cp-card">
      <h4 class="cp-card-title">已保存的试算对比（{{ comparisons.length }}）</h4>
      <div class="cp-comp-list">
        <article v-for="comp in comparisons" :key="comp.id" class="cp-comp-item" :data-testid="`cmp-item-${comp.id}`">
          <div class="cp-comp-main">
            <strong>{{ comp.name }}</strong>
            <span class="cp-mono">{{ comp.code }}</span>
            <span class="cp-sub">凭单：{{ comp.voucher_codes.join(' vs ') }} · 重跑 {{ comp.rerun_count }} 次</span>
          </div>
          <div class="cp-comp-actions">
            <button class="btn primary cp-small" type="button" :data-testid="`cmp-rerun-${comp.id}`"
                    :disabled="busy === `rerun-${comp.id}`" @click="handleRerun(comp)">
              {{ busy === `rerun-${comp.id}` ? '重跑中…' : '重跑凭单' }}
            </button>
            <button class="btn cp-small" type="button" :data-testid="`cmp-view-${comp.id}`" @click="showSavedReport(comp)">
              查看最近报告
            </button>
          </div>
        </article>
        <p v-if="!comparisons.length" class="cp-empty">还没有试算对比。先在模型版本页对两份同名包发起试算，再把两条凭单号填入上方。</p>
      </div>
    </div>

    <!-- 重跑报告 -->
    <div v-if="report" class="cp-card cp-report" data-testid="cmp-report">
      <div class="cp-report-head">
        <h4 class="cp-card-title">
          重跑报告
          <span class="cp-sub">时间 {{ report.rerun_at }}</span>
        </h4>
        <span class="cp-badge" :class="report.summary?.all_artifacts_consistent ? 'is-pass' : 'is-fail'" data-testid="cmp-consistency">
          {{ report.summary?.all_artifacts_consistent ? '两侧工件指纹均与凭单一致' : '存在工件指纹不一致' }}
        </span>
      </div>

      <div class="cp-sides">
        <article v-for="side in report.sides" :key="side.voucher_code" class="cp-side"
                 :data-testid="`cmp-side-${side.voucher_code}`">
          <header class="cp-side-head">
            <div>
              <strong class="cp-mono cp-voucher">{{ side.voucher_code }}</strong>
              <span class="cp-side-team">{{ side.team || '未填团队' }}</span>
            </div>
            <span class="cp-badge" :class="side.passed === true ? 'is-pass' : side.passed === false ? 'is-fail' : 'is-pending'">
              {{ side.passed === true ? '通过固定样例' : side.passed === false ? '未通过' : '无结论' }}
            </span>
          </header>

          <div class="cp-artifact-box" :class="side.artifact_consistent ? 'is-ok' : 'is-bad'">
            <div class="cp-artifact-row">
              <span>凭单快照工件</span>
              <code>{{ side.original_artifact.artifact_id }} · {{ side.original_artifact.filename }}</code>
              <code class="cp-hash" :title="side.original_artifact.sha256">{{ side.original_artifact.sha256 }}</code>
            </div>
            <div class="cp-artifact-row">
              <span>重跑实际采用工件</span>
              <code>{{ side.executed_artifact.artifact_id }} · {{ side.executed_artifact.filename }} · {{ formatSize(side.executed_artifact.size ?? 0) }}</code>
              <code class="cp-hash" :title="side.executed_artifact.sha256">{{ side.executed_artifact.sha256 }}</code>
            </div>
            <div class="cp-check-line">
              <span :class="side.artifact_consistent ? 'cp-ok-text' : 'cp-bad-text'" data-testid="cmp-artifact-match">
                {{ side.artifact_consistent ? '✓ 工件一致：试算 / 检查 / 登记的是同一份字节' : '✗ 工件不一致：实际执行端采用了不同工件' }}
              </span>
              <span :class="side.results_consistent ? 'cp-ok-text' : 'cp-bad-text'">
                {{ side.results_consistent ? '✓ 重跑类别与得分可复现' : '✗ 重跑结果与原回执不一致' }}
              </span>
            </div>
          </div>

          <div class="table-scroll">
            <table class="data-table cp-table">
              <thead>
                <tr><th>样例</th><th>期望类别</th><th>重跑类别</th><th>重跑得分</th><th>原回执得分</th><th>判定</th></tr>
              </thead>
              <tbody>
                <tr v-for="(r, idx) in side.results" :key="r.sample_id">
                  <td class="cp-mono">{{ r.sample_id }}</td>
                  <td>{{ r.expected_category }}</td>
                  <td :class="r.category_match ? 'cp-cat-ok' : 'cp-cat-bad'"><strong>{{ r.category || '—' }}</strong></td>
                  <td class="cp-score">{{ r.score.toFixed(4) }}</td>
                  <td class="cp-score">{{ (side.original_results[idx]?.score ?? 0).toFixed(4) }}</td>
                  <td><span class="cp-badge" :class="r.passed ? 'is-pass' : 'is-fail'">{{ r.passed ? '通过' : '不通过' }}</span></td>
                </tr>
              </tbody>
            </table>
          </div>
        </article>
      </div>
    </div>
  </section>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'

import {
  createComparison,
  listComparisons,
  rerunComparison,
  rerunVouchers,
  type SideReport,
  type TrialComparison,
  type RerunSummary,
} from '@/api/trials'

const props = defineProps<{ initialVoucher?: string }>()
// 建立对比会在 comparison 模块写入镜像记录，通知外层共享表格刷新。
const emit = defineEmits<{ (event: 'changed'): void }>()

interface RerunReport {
  rerun_at: string
  sides: SideReport[]
  summary?: RerunSummary
}

const comparisons = ref<TrialComparison[]>([])
const report = ref<RerunReport | null>(null)
const notice = ref<{ kind: 'ok' | 'error'; text: string } | null>(null)
const loadError = ref('')
const busy = ref('')
const createForm = ref({ name: '', a: props.initialVoucher || '', b: '' })

function formatSize(size: number): string {
  if (size < 1024) return `${size} B`
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`
  return `${(size / 1024 / 1024).toFixed(2)} MB`
}

function showNotice(kind: 'ok' | 'error', text: string) {
  notice.value = { kind, text }
}

async function reload() {
  loadError.value = ''
  try {
    const result = await listComparisons()
    comparisons.value = result.items
  } catch (error) {
    loadError.value = error instanceof Error ? error.message : '对比列表读取失败'
  }
}

async function submitCreate() {
  const codes = [createForm.value.a.trim(), createForm.value.b.trim()].filter(Boolean)
  if (codes.length < 2) {
    showNotice('error', '请填写两条不同的试算凭单号（同名包的两份试装各一条）')
    return
  }
  busy.value = 'create'
  notice.value = null
  try {
    const result = await createComparison(createForm.value.name.trim(), codes)
    showNotice('ok', `对比 ${result.comparison.code} 已建立，正在重跑凭单…`)
    await reload()
    emit('changed')
    await runReport(() => rerunComparison(result.comparison.id), `rerun-${result.comparison.id}`)
  } catch (error) {
    showNotice('error', error instanceof Error ? error.message : '建立对比失败')
  } finally {
    busy.value = ''
  }
}

async function rerunInputs() {
  const codes = [createForm.value.a.trim(), createForm.value.b.trim()].filter(Boolean)
  if (codes.length < 1) {
    showNotice('error', '请至少填写一条试算凭单号')
    return
  }
  busy.value = 'rerun-inputs'
  notice.value = null
  try {
    const result = await rerunVouchers(codes)
    report.value = { rerun_at: result.rerun_at, sides: result.sides, summary: result.summary }
    showNotice('ok', `已按 ${codes.length} 条凭单重跑实际工件`)
  } catch (error) {
    showNotice('error', error instanceof Error ? error.message : '凭单重跑失败')
  } finally {
    busy.value = ''
  }
}

async function handleRerun(comp: TrialComparison) {
  busy.value = `rerun-${comp.id}`
  notice.value = null
  try {
    await runReport(() => rerunComparison(comp.id), `rerun-${comp.id}`)
    await reload()
  } catch (error) {
    showNotice('error', error instanceof Error ? error.message : '对比重跑失败')
  } finally {
    busy.value = ''
  }
}

async function runReport(call: () => Promise<{ rerun_at?: string; sides: SideReport[]; summary?: RerunSummary }>, busyKey: string) {
  busy.value = busyKey
  const result = await call()
  report.value = {
    rerun_at: result.rerun_at || new Date().toISOString().replace('T', ' ').slice(0, 19),
    sides: result.sides,
    summary: result.summary,
  }
}

function showSavedReport(comp: TrialComparison) {
  if (comp.last_rerun) {
    report.value = { rerun_at: comp.last_rerun.rerun_at, sides: comp.last_rerun.sides }
  } else {
    void handleRerun(comp)
  }
}

async function runInitialVoucher() {
  const voucher = props.initialVoucher?.trim()
  if (!voucher) return
  busy.value = 'rerun-inputs'
  try {
    const result = await rerunVouchers([voucher])
    report.value = { rerun_at: result.rerun_at, sides: result.sides, summary: result.summary }
  } catch (error) {
    loadError.value = error instanceof Error ? error.message : '带入凭单重跑失败'
  } finally {
    busy.value = ''
  }
}

onMounted(async () => {
  await reload()
  await runInitialVoucher()
})
</script>

<style scoped>
.cp-panel { display: flex; flex-direction: column; gap: 14px; margin: 16px 0 22px; }
.cp-card { background: #fff; border: 1px solid var(--border, #cfdbd5); border-radius: 12px; padding: 16px 18px; }
.cp-head-card { display: flex; justify-content: space-between; gap: 16px; align-items: flex-start; flex-wrap: wrap; border-left: 4px solid #175849; }
.cp-head-card h3 { margin: 0 0 6px; font-size: 18px; color: #163e32; }
.cp-head-card p { margin: 0; max-width: 820px; color: #50665e; font-size: 13px; line-height: 1.7; }
.cp-notice { margin: 0; padding: 10px 14px; border-radius: 8px; font-size: 13px; }
.cp-notice.is-ok { background: #ecfdf3; border: 1px solid #86efac; color: #166534; }
.cp-notice.is-error { background: #fef3f2; border: 1px solid #fda29b; color: #b42318; }
.cp-card-title { margin: 0 0 12px; font-size: 15px; color: #163e32; }
.cp-create-form { display: grid; grid-template-columns: 1.4fr 1fr 1fr auto; gap: 12px; align-items: end; }
.cp-field { display: flex; flex-direction: column; gap: 5px; font-size: 12px; color: #50665e; min-width: 0; }
.cp-field input { font: inherit; padding: 8px 10px; border: 1px solid #9eafa4; border-radius: 6px; min-width: 0; width: 100%; }
.cp-form-actions { display: flex; gap: 8px; }
.cp-query-hint { margin: 10px 0 0; font-size: 12.5px; color: #175849; }
.cp-query-hint code, .cp-mono, .cp-hash { font-family: 'IBM Plex Mono', ui-monospace, monospace; font-size: 11.5px; }
.cp-comp-list { display: flex; flex-direction: column; gap: 8px; }
.cp-comp-item { display: flex; justify-content: space-between; gap: 12px; align-items: center; border: 1px solid #e2e8e4; border-radius: 10px; padding: 10px 14px; background: #fbfdfc; flex-wrap: wrap; }
.cp-comp-main { display: flex; flex-direction: column; gap: 2px; min-width: 0; }
.cp-comp-main strong { font-size: 14px; color: #163e32; }
.cp-comp-actions { display: flex; gap: 8px; }
.cp-small { min-height: 32px; padding: 4px 12px; font-size: 12.5px; }
.cp-sub { color: #7a8a82; font-size: 11.5px; }
.cp-empty { color: #7a8a82; font-size: 13px; margin: 4px 0; }
.cp-report-head { display: flex; justify-content: space-between; align-items: center; gap: 12px; flex-wrap: wrap; }
.cp-report-head .cp-card-title { display: flex; gap: 10px; align-items: baseline; margin-bottom: 0; }
.cp-badge { display: inline-block; padding: 3px 10px; border-radius: 999px; font-size: 12px; font-weight: 700; border: 1px solid transparent; white-space: nowrap; }
.cp-badge.is-pass { background: #ecfdf3; color: #166534; border-color: #86efac; }
.cp-badge.is-fail { background: #fef3f2; color: #b42318; border-color: #fda29b; }
.cp-badge.is-pending { background: #f1f5f9; color: #475569; border-color: #cbd5e1; }
.cp-sides { display: grid; grid-template-columns: repeat(auto-fit, minmax(420px, 1fr)); gap: 14px; margin-top: 14px; }
.cp-side { border: 1px solid var(--border, #cfdbd5); border-radius: 12px; padding: 14px; background: #fcfdfc; min-width: 0; }
.cp-side-head { display: flex; justify-content: space-between; gap: 10px; align-items: flex-start; margin-bottom: 10px; }
.cp-voucher { font-size: 14px; color: #163e32; word-break: break-all; }
.cp-side-team { display: block; font-size: 12px; color: #50665e; margin-top: 2px; }
.cp-artifact-box { border-radius: 10px; padding: 10px 12px; margin-bottom: 12px; border: 1px solid; }
.cp-artifact-box.is-ok { background: #f4fbf6; border-color: #86efac; }
.cp-artifact-box.is-bad { background: #fef3f2; border-color: #fda29b; }
.cp-artifact-row { display: flex; flex-direction: column; gap: 2px; margin-bottom: 8px; font-size: 12px; }
.cp-artifact-row > span { color: #50665e; }
.cp-artifact-row code { word-break: break-all; color: #1f2937; }
.cp-hash { color: #475569; }
.cp-check-line { display: flex; flex-direction: column; gap: 3px; font-size: 12px; font-weight: 700; }
.cp-ok-text { color: #166534; }
.cp-bad-text { color: #b42318; }
.cp-table th { white-space: nowrap; }
.cp-table td { font-size: 12.5px; }
.cp-score { font-family: 'IBM Plex Mono', monospace; font-weight: 700; }
.cp-cat-ok { color: #166534; font-weight: 700; }
.cp-cat-bad { color: #b42318; font-weight: 700; }
@media (max-width: 900px) {
  .cp-create-form { grid-template-columns: 1fr 1fr; }
  .cp-form-actions { grid-column: 1 / -1; }
}
@media (max-width: 600px) {
  .cp-create-form { grid-template-columns: 1fr; }
  .cp-sides { grid-template-columns: 1fr; }
}
</style>
