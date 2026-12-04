<template>
  <section class="page" :data-module="meta.key">
    <header class="page-head">
      <div>
        <h2>{{ meta.name }}</h2>
        <p class="page-desc">{{ meta.desc }}</p>
      </div>
      <div class="page-actions">
        <button class="btn primary" data-testid="open-create" type="button" @click="openCreate">
          登记{{ meta.entity }}
        </button>
        <button class="btn" data-testid="export" type="button" @click="exportRows">
          导出{{ meta.name }}清单
        </button>
      </div>
    </header>

    <div class="stat-row">
      <article v-for="item in stats" :key="item.label" class="stat-card">
        <span class="stat-label">{{ item.label }}</span>
        <strong class="stat-value">{{ item.value }}</strong>
      </article>
    </div>

    <p class="status-legend">
      <span v-for="item in statusSummary" :key="item.status" class="legend-item">
        {{ item.status }}：{{ item.count }}
      </span>
    </p>

    <form class="filter-bar" @submit.prevent="reload">
      <label v-for="field in filterFields" :key="field" class="filter-item">
        <span>{{ field }}</span>
        <input v-model="filters[field]" :data-testid="`filter-${field}`" :placeholder="`按${field}检索`" />
      </label>
      <label v-if="remarkable" class="filter-item">
        <span>办理备注</span>
        <input v-model="actionRemark" data-testid="action-remark" placeholder="范围：甲 / 签收人：某某 / 重新核验" />
      </label>
      <button class="btn" data-testid="query" type="submit">查询</button>
      <button class="btn ghost" data-testid="reset" type="button" @click="resetFilters">重置条件</button>
    </form>

    <div class="table-scroll"><table class="data-table">
      <thead>
        <tr>
          <th v-for="column in meta.fields" :key="column">{{ column }}</th>
          <th>当前状态</th>
          <th>可执行动作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="row in rows" :key="String(row.id)" :data-testid="`row-${row.id}`" :data-status="String(row.status)" @click="openDetail(row)">
          <td v-for="column in meta.fields" :key="column">{{ row[column] ?? '—' }}</td>
          <td>{{ row.status }}</td>
          <td class="row-actions">
            <button
              v-for="action in meta.actions"
              :key="action"
              class="link"
              type="button"
              :data-testid="`action-${row.id}-${action}`"
              @click.stop="runAction(action, row)"
            >
              {{ action }}
            </button>
          </td>
        </tr>
        <tr v-if="!rows.length">
          <td :colspan="meta.fields.length + 2" class="empty-state">
            暂无{{ meta.name }}数据，可先登记{{ meta.entity }}
          </td>
        </tr>
      </tbody>
    </table></div>

    <section v-if="detail" class="detail-panel" data-testid="detail-panel">
      <header class="detail-head">
        <h3>{{ detailTitle }}</h3>
        <button class="btn ghost" type="button" data-testid="close-detail" @click="closeDetail">关闭</button>
      </header>
      <p v-if="detailLead" class="detail-lead">{{ detailLead }}</p>
      <div v-if="scopeResults.length" class="scope-grid">
        <article
          v-for="item in scopeResults"
          :key="item.范围"
          class="scope-card"
          :class="item.可受理 ? 'scope-ok' : 'scope-missing'"
          :data-testid="`scope-${item.范围}`"
          :data-scope-status="item.状态"
        >
          <span class="scope-name">{{ item.范围 }}</span>
          <span class="scope-state">{{ item.状态 }}</span>
          <p v-if="item.可受理" class="scope-evidence">
            已签收验证 #{{ item.证据?.验证ID }}（{{ item.证据?.证据版本 || '未标注版本' }}）
          </p>
          <p v-else class="scope-reason">{{ item.待补原因 || item.原因 || '待补' }}</p>
          <ul v-if="item.未能使用资料 && item.未能使用资料.length" class="scope-unused">
            <li v-for="unused in item.未能使用资料" :key="unused.验证ID">
              未使用验证 #{{ unused.验证ID }}：{{ unused.原因 }}
            </li>
          </ul>
        </article>
      </div>
      <p v-if="detailLines.length" class="detail-lines">
        <span v-for="line in detailLines" :key="line">{{ line }}</span>
      </p>
    </section>

    <div v-if="showCreate" class="modal-backdrop" data-testid="create-modal">
      <form class="modal" @submit.prevent="submitCreate">
        <h3>登记{{ meta.entity }}</h3>
        <label v-for="field in meta.fields" :key="field" class="create-field">
          <span>{{ field }}</span>
          <input v-model="createValues[field]" :data-testid="`create-${field}`" :required="meta.fields.slice(0, 3).includes(field)" />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="showCreate = false">取消</button>
          <button class="btn primary" data-testid="submit-create" type="submit" :disabled="creating">
            {{ creating ? '提交中…' : '确认登记' }}
          </button>
        </div>
      </form>
    </div>

    <footer class="page-foot">
      <span>共 {{ total }} 条{{ meta.name }}记录</span>
      <span v-if="actionMessage" class="action-text" data-testid="action-message">{{ actionMessage }}</span>
      <span v-if="errorMessage" class="error-text" data-testid="error-message">{{ errorMessage }}</span>
    </footer>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import {
  createEntry,
  downloadEntries,
  listEntries,
  loadCommissionReceipt,
  loadEnablementSummary,
  loadMethodEnablement,
  moduleMeta,
  runAction as applyAction,
} from '@/api/backend-service'
import type { EntryRow, ScopeResult } from '@/data/types'

const props = defineProps<{ moduleKey: string }>()
const meta = moduleMeta(props.moduleKey)
const rows = ref<EntryRow[]>([])
const total = ref(0)
const errorMessage = ref('')
const filters = ref<Record<string, string>>({})
const filterFields = meta.fields.slice(0, 3)
const showCreate = ref(false)
const creating = ref(false)
const createValues = ref<Record<string, string>>({})
const actionRemark = ref('')
const actionMessage = ref('')
const remarkable = computed(() => ['method', 'validation', 'enablement', 'commission'].includes(meta.key))
const detail = ref<Record<string, unknown> | null>(null)
const detailKind = ref<'method' | 'enablement' | 'commission' | null>(null)
const scopeResults = computed(() => {
  const view = detail.value?.启用核验 as { 逐范围?: ScopeResult[] } | undefined
  if (view?.逐范围) return view.逐范围
  const direct = detail.value?.逐范围 as ScopeResult[] | undefined
  return direct ?? []
})
const detailTitle = computed(() => {
  const row = detail.value ?? {}
  if (detailKind.value === 'method') return `检测方法 ${row.方法编号 ?? ''} 启用核验`
  if (detailKind.value === 'enablement') return `启用单 ${row.启用单号 ?? ''}`
  if (detailKind.value === 'commission') return `班组委托回执 ${row.委托单号 ?? ''}`
  return '核验详情'
})
const detailLead = computed(() => {
  const row = detail.value ?? {}
  const view = (row.启用核验 ?? row) as Record<string, unknown>
  const parts: string[] = []
  if (view.启用状态) parts.push(`启用状态：${view.启用状态}`)
  if (view.可受理范围 !== undefined) parts.push(`可受理范围：${view.可受理范围 || '无'}`)
  if (view.待补范围 !== undefined) parts.push(`待补范围：${view.待补范围 || '无'}`)
  if (row.受理结果) parts.push(`受理结果：${row.受理结果}`)
  if (row.回执号) parts.push(`回执号：${row.回执号}`)
  return parts.join(' ｜ ')
})
const detailLines = computed(() => {
  const row = detail.value ?? {}
  const lines: string[] = []
  const view = (row.启用核验 ?? row) as Record<string, unknown>
  const checklist = view.启用清单
  if (typeof checklist === 'string' && checklist) lines.push(`启用清单：${checklist}`)
  if (typeof view.空态 === 'boolean' && view.空态) lines.push('空态：当前没有任何范围可受理')
  if (row.初次缺项) lines.push(`初次缺项：${row.初次缺项}`)
  if (row.本次缺项) lines.push(`本次缺项：${row.本次缺项}`)
  if (row.本次证据) lines.push(`本次证据：${row.本次证据}`)
  if (row.待补原因) lines.push(`待补原因：${row.待补原因}`)
  const retries = row.重试记录 as { 说明: string }[] | undefined
  if (retries && retries.length) {
    const last = retries[retries.length - 1]
    lines.push(`交接重试：${last.说明}`)
  }
  return lines
})

const stats = computed(() => {
  const progress = (row: EntryRow, value: string | undefined) =>
    meta.progressField ? String(row[meta.progressField] ?? '') === value : false
  return [
    { label: meta.metrics[0], value: total.value },
    {
      label: meta.metrics[1],
      value: rows.value.filter((row) =>
        progress(row, meta.pendingStatus) || (!meta.progressField && row.status === meta.statuses[1])).length,
    },
    {
      label: meta.metrics[2],
      value: rows.value.filter((row) =>
        progress(row, meta.doneStatus) ||
        (!meta.progressField && row.status === (meta.statuses.includes('已确认') ? '已确认' : meta.statuses[meta.statuses.length - 1]))).length,
    },
  ]
})
const statusSummary = computed(() =>
  meta.statuses.map((status) => ({
    status,
    count: rows.value.filter((row) => String(row.status) === status).length,
  })),
)

function resetFilters() {
  filters.value = {}
  void reload()
}

async function exportRows() {
  errorMessage.value = ''
  try {
    await downloadEntries(meta.key, filters.value)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '导出失败'
  }
}

function openCreate() {
  createValues.value = Object.fromEntries(meta.fields.map((field) => [field, '']))
  errorMessage.value = ''
  showCreate.value = true
}

async function submitCreate() {
  creating.value = true
  errorMessage.value = ''
  try {
    const result = await createEntry(meta.key, createValues.value)
    if (!result.ok) throw new Error(result.message)
    showCreate.value = false
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '登记失败'
  } finally {
    creating.value = false
  }
}

async function openDetail(row: EntryRow) {
  errorMessage.value = ''
  try {
    if (meta.key === 'method') {
      detail.value = await loadMethodEnablement(Number(row.id))
      detailKind.value = 'method'
    } else if (meta.key === 'enablement') {
      const summary = await loadEnablementSummary(Number(row.id))
      detail.value = { ...summary.启用单, 初次缺项: summary.初次缺项,
        本次缺项: summary.本次缺项, 本次证据: summary.本次证据,
        逐范围: summary.逐范围 }
      detailKind.value = 'enablement'
    } else if (meta.key === 'commission') {
      detail.value = await loadCommissionReceipt(Number(row.id))
      detailKind.value = 'commission'
    } else {
      return
    }
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '核验详情读取失败'
  }
}

function closeDetail() {
  detail.value = null
  detailKind.value = null
}

async function runAction(action: string, row: EntryRow) {
  errorMessage.value = ''
  actionMessage.value = ''
  try {
    const result = await applyAction(meta.key, Number(row.id), action, actionRemark.value || undefined)
    if (!result.ok) throw new Error(result.message)
    actionMessage.value = result.message
    await reload()
    if (detail.value) await openDetail({ ...row, id: row.id })
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '操作失败'
  } finally {
    actionRemark.value = ''
  }
}

let requestNumber = 0
async function reload() {
  const current = ++requestNumber
  errorMessage.value = ''
  try {
    const payload = await listEntries(meta.key, filters.value)
    if (current !== requestNumber) return
    rows.value = payload.items
    total.value = payload.total
  } catch (error) {
    if (current === requestNumber) errorMessage.value = error instanceof Error ? error.message : '业务列表读取失败'
  }
}

onMounted(reload)
</script>
