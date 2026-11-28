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
      <button class="btn" data-testid="query" type="submit">查询</button>
      <button class="btn ghost" data-testid="reset" type="button" @click="resetFilters">重置条件</button>
    </form>

    <table class="data-table">
      <thead>
        <tr>
          <th v-for="column in meta.fields" :key="column">{{ column }}</th>
          <th>当前状态</th>
          <th>可执行动作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="row in rows" :key="String(row.id)" :data-testid="`row-${row.id}`" :data-status="String(row.status)">
          <td v-for="column in meta.fields" :key="column">{{ row[column] ?? '—' }}</td>
          <td>{{ row.status }}</td>
          <td class="row-actions">
            <button
              v-for="action in availableActions"
              :key="action"
              class="link"
              type="button"
              :data-testid="`action-${row.id}-${action}`"
              @click="runAction(action, row)"
            >
              {{ action }}
            </button>
            <button
              v-if="meta.key === 'port_call'"
              class="link"
              type="button"
              :data-testid="`action-${row.id}-申报离港`"
              @click="runAction('申报离港', row)"
            >
              申报离港
            </button>
            <button
              v-if="meta.key === 'manifest'"
              class="link"
              type="button"
              :data-testid="`detail-${row.id}`"
              @click="openDetail(row)"
            >
              查看纳入货票
            </button>
            <button
              v-if="meta.key === 'port_call'"
              class="link"
              type="button"
              :data-testid="`detail-${row.id}`"
              @click="openDetail(row)"
            >
              查看卸货核对
            </button>
          </td>
        </tr>
        <tr v-if="!rows.length">
          <td :colspan="meta.fields.length + 2" class="empty-state">
            暂无{{ meta.name }}数据，可先登记{{ meta.entity }}
          </td>
        </tr>
      </tbody>
    </table>

    <div v-if="showCreate" class="modal-backdrop" data-testid="create-modal">
      <form class="modal" @submit.prevent="submitCreate">
        <h3>登记{{ meta.entity }}</h3>
        <label v-for="field in meta.fields" :key="field" class="create-field">
          <span>{{ field }}</span>
          <input v-model="createValues[field]" :data-testid="`create-${field}`" required />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="showCreate = false">取消</button>
          <button class="btn primary" data-testid="submit-create" type="submit" :disabled="creating">
            {{ creating ? '提交中…' : '确认登记' }}
          </button>
        </div>
      </form>
    </div>

    <div v-if="detailRow" class="modal-backdrop" data-testid="detail-modal">
      <section class="modal">
        <h3>{{ detailTitle }}</h3>
        <p class="page-desc">{{ detailSummary }}</p>
        <table class="data-table">
          <thead>
            <tr>
              <th v-for="column in detailColumns" :key="column">{{ column }}</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="(item, index) in detailItems" :key="`${item.货票编号 ?? item.id ?? index}`">
              <td v-for="column in detailColumns" :key="column">{{ formatDetailCell(item[column]) }}</td>
            </tr>
            <tr v-if="!detailItems.length">
              <td :colspan="detailColumns.length" class="empty-state">暂无核对记录</td>
            </tr>
          </tbody>
        </table>
        <div class="page-actions">
          <button class="btn" type="button" data-testid="detail-close" @click="detailRow = null">关闭</button>
        </div>
      </section>
    </div>

    <div v-if="meta.key === 'port_call' && departRow" class="modal-backdrop" data-testid="depart-modal">
      <form class="modal" @submit.prevent="submitDepart">
        <h3>申报离港：{{ departRow.挂靠港口 }}</h3>
        <p class="page-desc">{{ departSummary }}</p>
        <p v-if="departChoices.length" class="page-desc">
          核对单：
          <button
            v-for="choice in departChoices"
            :key="String(choice.id)"
            class="link"
            type="button"
            :data-testid="`depart-check-${choice.id}`"
            @click="useCheck(choice)"
          >
            #{{ choice.id }}
          </button>
        </p>
        <label class="create-field">
          <span>卸货核对单编号</span>
          <input v-model="departValues.核对单编号" data-testid="depart-check-id" required />
        </label>
        <label class="create-field">
          <span>实卸件数</span>
          <input v-model="departValues.实卸件数" data-testid="depart-pieces" required />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="departRow = null">取消</button>
          <button class="btn primary" data-testid="depart-submit" type="submit" :disabled="departing">
            {{ departing ? '提交中…' : '确认申报离港' }}
          </button>
        </div>
      </form>
    </div>

    <footer class="page-foot">
      <span>共 {{ total }} 条{{ meta.name }}记录</span>
      <span v-if="errorMessage" class="error-text">{{ errorMessage }}</span>
    </footer>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'

import {
  createEntry,
  downloadEntries,
  getEntry,
  listEntries,
  moduleMeta,
  runAction as applyAction,
} from '@/api/backend-service'
import type { EntryRow } from '@/data/types'

const props = defineProps<{ moduleKey: string }>()
const meta = computed(() => moduleMeta(props.moduleKey))
// 港口挂靠的核对单相关动作由弹窗承载，行内不再直接触发
const availableActions = computed(() =>
  meta.value.actions.filter((action) => !(meta.value.key === 'port_call' && action === '申报离港')),
)
const rows = ref<EntryRow[]>([])
const total = ref(0)
const errorMessage = ref('')
const filters = ref<Record<string, string>>({})
const filterFields = computed(() => meta.value.fields.slice(0, 3))
const showCreate = ref(false)
const creating = ref(false)
const createValues = ref<Record<string, string>>({})
const detailRow = ref<EntryRow | null>(null)
const departRow = ref<EntryRow | null>(null)
const departing = ref(false)
const departValues = ref<Record<string, string>>({ 核对单编号: '', 实卸件数: '' })
const stats = computed(() => [
  { label: meta.value.metrics[0], value: total.value },
  { label: meta.value.metrics[1], value: rows.value.filter((row) => row.status === meta.value.statuses[1]).length },
  {
    label: meta.value.metrics[2],
    value: rows.value.filter((row) => row.status === meta.value.statuses[meta.value.statuses.length - 1]).length,
  },
])
const statusSummary = computed(() =>
  meta.value.statuses.map((status) => ({
    status,
    count: rows.value.filter((row) => String(row.status) === status).length,
  })),
)

const detailTitle = computed(() => {
  if (meta.value.key === 'manifest') return `舱单 ${detailRow.value?.id ?? ''} 纳入的货票`
  return `挂靠 ${detailRow.value?.id ?? ''} 的卸货核对`
})
const detailColumns = computed(() => {
  if (meta.value.key === 'manifest') return ['货票编号', '货物品名', '托运方', '件数', '总吨数', '纳入时状态']
  return ['货票编号', '货物品名', '件数', '舱单纳入']
})
const detailItems = computed<Record<string, unknown>[]>(() => {
  const row = detailRow.value
  if (!row) return []
  if (meta.value.key === 'manifest') {
    const bills = row['纳入货票']
    return Array.isArray(bills) ? (bills as Record<string, unknown>[]) : []
  }
  const checks = row['卸货核对单']
  if (!Array.isArray(checks) || !checks.length) return []
  const latest = checks[checks.length - 1] as Record<string, unknown>
  const details = latest['核对明细']
  return Array.isArray(details) ? (details as Record<string, unknown>[]) : []
})
const detailSummary = computed(() => {
  const row = detailRow.value
  if (!row) return ''
  if (meta.value.key === 'manifest') {
    const parts: string[] = []
    if (row['纳入件数'] !== undefined) parts.push(`纳入件数 ${String(row['纳入件数'])}`)
    if (row['纳入吨位'] !== undefined) parts.push(`纳入吨位 ${String(row['纳入吨位'])}`)
    if (row['依据抓取时间']) parts.push(`依据抓取于 ${String(row['依据抓取时间'])}`)
    return parts.join('；') || '该舱单尚未签发，暂无纳入依据'
  }
  const checks = row['卸货核对单']
  if (!Array.isArray(checks) || !checks.length) return '尚未生成卸货核对单'
  const latest = checks[checks.length - 1] as Record<string, unknown>
  return String(latest['核对依据'] ?? '')
})

function formatDetailCell(value: unknown): string {
  if (value === null || value === undefined || value === '') return '—'
  if (typeof value === 'boolean') return value ? '是' : '否'
  return String(value)
}

function resetFilters() {
  filters.value = {}
  void reload()
}

async function exportRows() {
  errorMessage.value = ''
  try {
    await downloadEntries(meta.value.key, filters.value)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '导出失败'
  }
}

function openCreate() {
  createValues.value = Object.fromEntries(meta.value.fields.map((field) => [field, '']))
  errorMessage.value = ''
  showCreate.value = true
}

async function submitCreate() {
  creating.value = true
  errorMessage.value = ''
  try {
    const result = await createEntry(meta.value.key, createValues.value)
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
    detailRow.value = await getEntry(meta.value.key, Number(row.id))
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '详情读取失败'
  }
}

function openDepart(row: EntryRow) {
  departRow.value = row
  const checks = row['卸货核对单']
  const latest = Array.isArray(checks) && checks.length
    ? (checks[checks.length - 1] as Record<string, unknown>)
    : undefined
  departValues.value = {
    核对单编号: latest ? String(latest['id'] ?? '') : '',
    实卸件数: latest ? String(latest['实卸件数'] ?? '') : '',
  }
  errorMessage.value = ''
}

const departSummary = computed(() => {
  const row = departRow.value
  if (!row) return ''
  const checks = row['卸货核对单']
  if (!Array.isArray(checks) || !checks.length) {
    return '尚未生成卸货核对单，请先核对卸货回执'
  }
  const latest = checks[checks.length - 1] as Record<string, unknown>
  return `${String(latest['核对依据'] ?? '')}（核对单 ${String(latest['id'] ?? '')}）`
})
const departChoices = computed<Record<string, unknown>[]>(() => {
  const checks = departRow.value?.['卸货核对单']
  return Array.isArray(checks) ? (checks as Record<string, unknown>[]) : []
})

function useCheck(check: Record<string, unknown>) {
  departValues.value = {
    核对单编号: String(check['id'] ?? ''),
    实卸件数: String(check['实卸件数'] ?? ''),
  }
}

async function submitDepart() {
  if (!departRow.value) return
  departing.value = true
  errorMessage.value = ''
  try {
    const result = await applyAction(
      meta.value.key,
      Number(departRow.value.id),
      '申报离港',
      { 核对单编号: departValues.value.核对单编号, 实卸件数: departValues.value.实卸件数 },
    )
    if (!result.ok) throw new Error(result.message)
    departRow.value = null
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '申报离港失败'
  } finally {
    departing.value = false
  }
}

async function runAction(action: string, row: EntryRow) {
  if (meta.value.key === 'port_call' && action === '申报离港') {
    openDepart(row)
    return
  }
  errorMessage.value = ''
  try {
    const result = await applyAction(meta.value.key, Number(row.id), action)
    if (!result.ok) throw new Error(result.message)
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '操作失败'
  }
}

async function reload() {
  errorMessage.value = ''
  try {
    const payload = await listEntries(meta.value.key, filters.value)
    rows.value = payload.items
    total.value = payload.total
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '业务列表读取失败'
  }
}

watch(() => props.moduleKey, () => {
  filters.value = {}
  detailRow.value = null
  departRow.value = null
  showCreate.value = false
  void reload()
})

onMounted(reload)
</script>
