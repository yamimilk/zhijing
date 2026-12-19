<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import type { ProjectDetail, QuestionItem } from '../types'

interface SpacedItem {
  id: string
  version: number
  wrongCount: number
  streak: number
  lastWrongAt: string
  lastAt: string
  dueDate: string
  due: boolean
  intervalDays: number
}

interface SpacedErrorItem {
  id: string
  questionId: string | null
  version: number
  title: string
  submitted: string
  at: string
  mode: string
  seconds: number
}

interface SpacedResponse {
  today: string
  dueIds: string[]
  items: SpacedItem[]
  totalErrors: number
  errors: SpacedErrorItem[]
}

const props = defineProps<{ project: ProjectDetail }>()
const emit = defineEmits<{ (e: 'practice', ids: string[]): void }>()

const PAGE_SIZE = 20
const loading = ref(false)
const hasLoaded = ref(false)
const errorMsg = ref('')
const today = ref('')
const dueIds = ref<string[]>([])
const items = ref<SpacedItem[]>([])
const totalErrors = ref(0)
const errors = ref<SpacedErrorItem[]>([])
const offset = ref(0)
const planOpen = ref(false)
const historyOpen = ref(false)

let reqSeq = 0
let abortCtrl: AbortController | null = null

const MODE_LABELS: Record<string, string> = {
  practice: '普通练习',
  normal: '普通练习',
  continue: '普通练习',
  random: '随机练习',
  chapter: '章节练习',
  single: '单题练习',
  wrong: '错题复习',
  star: '收藏练习',
  spaced: '间隔复习',
  exam: '考试',
  custom: '自定义',
}

const bjFmt = new Intl.DateTimeFormat('en-CA', {
  timeZone: 'Asia/Shanghai',
  year: 'numeric',
  month: '2-digit',
  day: '2-digit',
  hour: '2-digit',
  minute: '2-digit',
  hourCycle: 'h23',
})

const questionMap = computed(() => {
  const map = new Map<string, QuestionItem>()
  for (const q of props.project.questions) map.set(q.id, q)
  return map
})

const sortedItems = computed(() => {
  const rank = new Map<string, number>()
  dueIds.value.forEach((id, idx) => rank.set(id, idx))
  return [...items.value].sort((a, b) => {
    if (a.due !== b.due) return a.due ? -1 : 1
    if (a.due) {
      const ra = rank.get(a.id)
      const rb = rank.get(b.id)
      if (ra !== undefined && rb !== undefined && ra !== rb) return ra - rb
    }
    const cmp = a.dueDate.localeCompare(b.dueDate)
    return cmp !== 0 ? cmp : b.wrongCount - a.wrongCount
  })
})

const totalPages = computed(() => Math.max(1, Math.ceil(totalErrors.value / PAGE_SIZE)))
const currentPage = computed(() => Math.min(totalPages.value, Math.floor(offset.value / PAGE_SIZE) + 1))

function resetState() {
  hasLoaded.value = false
  errorMsg.value = ''
  today.value = ''
  dueIds.value = []
  items.value = []
  totalErrors.value = 0
  errors.value = []
  offset.value = 0
}

function isStale(seq: number, pid: string, version: number): boolean {
  return seq !== reqSeq || pid !== props.project.id || version !== props.project.version
}

async function fetchSpaced(targetOffset: number, allowClampRetry = true) {
  const pid = props.project.id
  const version = props.project.version
  if (!pid) {
    resetState()
    return
  }
  const safeOffset = Math.max(0, Math.floor(targetOffset))
  const seq = ++reqSeq
  abortCtrl?.abort()
  const ctrl = new AbortController()
  abortCtrl = ctrl
  loading.value = true
  errorMsg.value = ''

  try {
    const url = `/api/projects/${encodeURIComponent(pid)}/spaced?limit=${PAGE_SIZE}&offset=${safeOffset}`
    const res = await fetch(url, {
      credentials: 'same-origin',
      headers: { Accept: 'application/json' },
      signal: ctrl.signal,
    })
    const text = await res.text()
    if (isStale(seq, pid, version)) return

    let parsed: unknown = null
    if (text) {
      try {
        parsed = JSON.parse(text)
      } catch {
        parsed = null
      }
    }

    if (!res.ok) {
      const errObj = parsed && typeof parsed === 'object' ? (parsed as { error?: unknown }) : null
      const msg = typeof errObj?.error === 'string' && errObj.error.trim()
        ? errObj.error.trim()
        : `加载失败 (${res.status})`
      throw new Error(msg)
    }
    if (!parsed || typeof parsed !== 'object') throw new Error('接口返回格式异常')

    const body = parsed as Partial<SpacedResponse>
    const nextTotal = typeof body.totalErrors === 'number' && body.totalErrors >= 0 ? body.totalErrors : 0
    const nextErrors = Array.isArray(body.errors) ? body.errors : []

    if (allowClampRetry && safeOffset > 0 && nextErrors.length === 0 && nextTotal > 0 && safeOffset >= nextTotal) {
      await fetchSpaced(Math.floor((nextTotal - 1) / PAGE_SIZE) * PAGE_SIZE, false)
      return
    }

    today.value = typeof body.today === 'string' ? body.today : ''
    dueIds.value = Array.isArray(body.dueIds)
      ? body.dueIds.filter((id): id is string => typeof id === 'string')
      : []
    items.value = Array.isArray(body.items) ? body.items : []
    if (items.value.some(item => questionMap.value.get(item.id)?.version !== item.version)) {
      resetState()
      throw new Error('题库已更新，请重新打开当前项目')
    }
    totalErrors.value = nextTotal
    errors.value = nextErrors
    offset.value = safeOffset
    hasLoaded.value = true
  } catch (err) {
    if (isStale(seq, pid, version)) return
    if (err instanceof DOMException && err.name === 'AbortError') return
    errorMsg.value = err instanceof Error && err.message ? err.message : '网络异常，请稍后重试'
  } finally {
    if (!isStale(seq, pid, version)) loading.value = false
  }
}

watch(
  () => `${props.project.id}::${props.project.version}`,
  () => {
    abortCtrl?.abort()
    resetState()
    void fetchSpaced(0)
  },
  { immediate: true }
)

// A review page can stay open across Beijing midnight or a background tab switch.
let rollover: number | undefined
function checkDay() {
  if (!loading.value && today.value && formatBeijingTime(new Date().toISOString()).slice(0, 10) !== today.value) {
    refresh()
  }
}

onMounted(() => {
  rollover = window.setInterval(checkDay, 60_000)
  window.addEventListener('focus', checkDay)
})

onBeforeUnmount(() => {
  window.clearInterval(rollover)
  window.removeEventListener('focus', checkDay)
  reqSeq += 1
  abortCtrl?.abort()
})

function refresh() {
  void fetchSpaced(offset.value)
}

function goPage(nextOffset: number) {
  const clamped = Math.max(0, nextOffset)
  if (clamped === offset.value || loading.value) return
  void fetchSpaced(clamped)
}

function startDueReview() {
  if (loading.value || dueIds.value.length === 0) return
  emit('practice', [...dueIds.value])
}

function practiceOne(questionId: string) {
  if (questionId) emit('practice', [questionId])
}

function getQuestionSnippet(id: string): string {
  const q = questionMap.value.get(id)
  if (!q) return `题目 ${id.slice(0, 8)}`
  const before = q.before.trim().slice(-32)
  const after = q.after.trim().slice(0, 32)
  const text = `${before} ____ ${after}`
  const compact = text.replace(/\s+/g, ' ').trim()
  if (!compact) return `题目 ${id.slice(0, 8)}`
  return compact.length > 72 ? `${compact.slice(0, 72)}…` : compact
}

function formatMode(mode: string): string {
  return MODE_LABELS[mode.trim().toLowerCase()] || mode || '未知来源'
}

function formatSubmitted(err: SpacedErrorItem): string {
  const submitted = err.submitted
  const kind = err.questionId ? questionMap.value.get(err.questionId)?.kind : null
  if (kind === 'card' && submitted === '__again__') return '还没记住'
  if (kind === 'multi' && submitted) {
    try {
      const choices = JSON.parse(submitted)
      if (Array.isArray(choices)) return choices.join('、') || '（未作答）'
    } catch { /* Keep unrecognized submissions verbatim. */ }
  }
  return submitted.trim() ? submitted : '（未作答）'
}

function formatBeijingTime(iso: string): string {
  if (!iso) return '-'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  const map: Record<string, string> = {}
  for (const p of bjFmt.formatToParts(d)) map[p.type] = p.value
  const hour = map.hour === '24' ? '00' : map.hour
  return `${map.year}-${map.month}-${map.day} ${hour}:${map.minute}`
}

function formatSeconds(seconds: number): string {
  if (seconds < 60) return `${seconds}秒`
  const min = Math.floor(seconds / 60)
  const sec = seconds % 60
  return sec ? `${min}分${sec}秒` : `${min}分`
}
</script>

<template>
  <section class="sp-panel" aria-label="间隔复习">
    <div class="sp-head">
      <div class="sp-head-left">
        <h3 class="sp-title">间隔复习</h3>
        <span v-if="hasLoaded && dueIds.length > 0" class="sp-badge sp-badge-due">到期 {{ dueIds.length }}</span>
        <span v-else-if="hasLoaded && items.length > 0" class="sp-badge sp-badge-ok">今日已清</span>
      </div>
      <button type="button" class="sp-ghost-btn" :disabled="loading" @click="refresh">
        {{ loading ? '加载中…' : '刷新' }}
      </button>
    </div>

    <div v-if="errorMsg" class="sp-error" role="alert">
      <span class="sp-error-text">{{ errorMsg }}</span>
      <button type="button" class="sp-retry-btn" :disabled="loading" @click="refresh">重试</button>
    </div>

    <div v-if="loading && !hasLoaded" class="sp-state">正在加载间隔复习计划…</div>

    <template v-else-if="hasLoaded && !errorMsg">
      <div v-if="items.length === 0 && totalErrors === 0" class="sp-empty">
        暂无错题。答错后可立即重练，连对后依次间隔 1、3、7、14、30 天。
      </div>

      <template v-else>
        <div class="sp-hero">
          <div class="sp-summary">
            <div class="sp-due-row">
              <span class="sp-due-num" :class="{ 'is-zero': dueIds.length === 0 }">{{ dueIds.length }}</span>
              <span class="sp-due-unit">题已到期</span>
            </div>
            <div class="sp-sub-meta">
              <span>计划 {{ items.length }} 题</span>
              <span>错题 {{ totalErrors }} 次</span>
              <span v-if="today">{{ today }}</span>
            </div>
          </div>
          <button type="button" class="sp-primary-btn" :disabled="loading || dueIds.length === 0" @click="startDueReview">
            {{ dueIds.length > 0 ? `开始到期复习 (${dueIds.length})` : '今日暂无到期' }}
          </button>
        </div>

        <div class="sp-section">
          <button type="button" class="sp-toggle" :aria-expanded="planOpen" @click="planOpen = !planOpen">
            <span class="sp-toggle-left"><span>复习计划</span><span class="sp-count">{{ items.length }}</span></span>
            <span class="sp-arrow" :class="{ open: planOpen }" aria-hidden="true">▾</span>
          </button>
          <div v-if="planOpen" class="sp-body">
            <div v-if="sortedItems.length === 0" class="sp-empty-inline">当前版本暂无复习计划</div>
            <ul v-else class="sp-list">
              <li v-for="item in sortedItems" :key="item.id" class="sp-item">
                <div class="sp-item-top">
                  <p class="sp-stem">{{ getQuestionSnippet(item.id) }}</p>
                  <button type="button" class="sp-mini-btn" @click="practiceOne(item.id)">练习</button>
                </div>
                <div class="sp-meta">
                  <span class="sp-chip" :class="item.due ? 'sp-chip-due' : 'sp-chip-wait'">
                    {{ item.due ? '已到期' : '计划中' }}
                  </span>
                  <span>累计错 {{ item.wrongCount }} 次</span>
                  <span>连对 {{ item.streak }} 次</span>
                  <span>下次 {{ item.dueDate || '-' }}</span>
                </div>
              </li>
            </ul>
          </div>
        </div>

        <div class="sp-section">
          <button type="button" class="sp-toggle" :aria-expanded="historyOpen" @click="historyOpen = !historyOpen">
            <span class="sp-toggle-left"><span>错题历史</span><span class="sp-count">{{ totalErrors }}</span></span>
            <span class="sp-arrow" :class="{ open: historyOpen }" aria-hidden="true">▾</span>
          </button>
          <div v-if="historyOpen" class="sp-body">
            <div v-if="errors.length === 0" class="sp-empty-inline">暂无错题历史记录</div>
            <ul v-else class="sp-list">
              <li v-for="err in errors" :key="err.id" class="sp-item">
                <div class="sp-item-top">
                  <p class="sp-stem">{{ err.questionId ? getQuestionSnippet(err.questionId) : err.title }}</p>
                  <button v-if="err.questionId" type="button" class="sp-mini-btn" @click="practiceOne(err.questionId)">练习</button>
                  <span v-else class="sp-disabled-tag">不可练</span>
                </div>
                <div class="sp-submitted">
                  <span class="sp-sub-label">当时作答</span><span class="sp-sub-text">{{ formatSubmitted(err) }}</span>
                </div>
                <div class="sp-meta">
                  <span class="sp-chip sp-chip-mode">{{ formatMode(err.mode) }}</span>
                  <span>{{ formatBeijingTime(err.at) }}</span>
                  <span v-if="err.seconds > 0">{{ formatSeconds(err.seconds) }}</span>
                  <span>v{{ err.version }}</span>
                </div>
              </li>
            </ul>
            <div v-if="totalErrors > PAGE_SIZE" class="sp-pager">
              <button type="button" class="sp-page-btn" :disabled="loading || offset <= 0" @click="goPage(offset - PAGE_SIZE)">上一页</button>
              <span class="sp-page-info">{{ currentPage }} / {{ totalPages }}</span>
              <button type="button" class="sp-page-btn" :disabled="loading || offset + PAGE_SIZE >= totalErrors" @click="goPage(offset + PAGE_SIZE)">下一页</button>
            </div>
          </div>
        </div>
      </template>
    </template>
  </section>
</template>

<style scoped>
.sp-panel, .sp-panel * { box-sizing: border-box; }
.sp-panel { background: #fff; border: 1px solid #e2e8f0; border-radius: 12px; padding: 12px; margin-bottom: 12px; color: #0f172a; box-shadow: 0 1px 2px rgba(15, 23, 42, 0.04); font-size: 13px; line-height: 1.45; }
.sp-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.sp-head-left { display: flex; align-items: center; gap: 6px; min-width: 0; flex-wrap: wrap; }
.sp-title { margin: 0; font-size: 15px; font-weight: 600; color: #0f172a; }
.sp-badge { padding: 2px 7px; border-radius: 999px; font-size: 11px; font-weight: 600; white-space: nowrap; }
.sp-badge-due { background: #fef2f2; color: #dc2626; border: 1px solid #fecaca; }
.sp-badge-ok { background: #ecfdf5; color: #059669; border: 1px solid #a7f3d0; }
.sp-ghost-btn, .sp-retry-btn, .sp-mini-btn, .sp-page-btn { border: 1px solid #cbd5e1; background: #fff; color: #334155; border-radius: 7px; cursor: pointer; font-size: 12px; line-height: 1.2; white-space: nowrap; }
.sp-ghost-btn { padding: 4px 9px; }
.sp-ghost-btn:disabled, .sp-retry-btn:disabled, .sp-page-btn:disabled { opacity: 0.5; cursor: not-allowed; }
.sp-error { margin-top: 8px; padding: 8px 10px; border-radius: 8px; background: #fef2f2; border: 1px solid #fecaca; color: #b91c1c; display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.sp-error-text { min-width: 0; overflow-wrap: anywhere; font-size: 12px; }
.sp-retry-btn { padding: 4px 8px; border-color: #fca5a5; color: #b91c1c; flex-shrink: 0; }
.sp-state, .sp-empty, .sp-empty-inline { margin-top: 8px; padding: 10px; border-radius: 8px; background: #f8fafc; color: #64748b; font-size: 12px; text-align: center; }
.sp-empty-inline { margin-top: 0; }
.sp-hero { margin-top: 10px; padding: 10px; border-radius: 10px; background: linear-gradient(135deg, #f8fafc 0%, #eff6ff 100%); border: 1px solid #dbeafe; display: flex; flex-direction: column; gap: 10px; }
.sp-summary { display: flex; flex-direction: column; gap: 4px; min-width: 0; }
.sp-due-row { display: flex; align-items: baseline; gap: 5px; }
.sp-due-num { font-size: 24px; font-weight: 700; line-height: 1; color: #2563eb; }
.sp-due-num.is-zero { color: #059669; }
.sp-due-unit { font-size: 13px; color: #334155; font-weight: 500; }
.sp-sub-meta { display: flex; flex-wrap: wrap; gap: 4px 10px; font-size: 11px; color: #64748b; }
.sp-primary-btn { width: 100%; padding: 9px 12px; border: none; border-radius: 8px; background: #2563eb; color: #fff; font-size: 13px; font-weight: 600; cursor: pointer; }
.sp-primary-btn:disabled { background: #cbd5e1; color: #64748b; cursor: not-allowed; }
.sp-section { margin-top: 10px; border-top: 1px solid #f1f5f9; padding-top: 8px; }
.sp-toggle { width: 100%; padding: 4px 2px; border: none; background: transparent; color: #0f172a; display: flex; align-items: center; justify-content: space-between; font-size: 13px; font-weight: 600; cursor: pointer; }
.sp-toggle-left { display: flex; align-items: center; gap: 6px; }
.sp-count { padding: 1px 6px; border-radius: 999px; background: #f1f5f9; color: #475569; font-size: 11px; font-weight: 600; }
.sp-arrow { color: #64748b; transition: transform 0.16s ease; display: inline-block; }
.sp-arrow.open { transform: rotate(180deg); }
.sp-body { margin-top: 8px; }
.sp-list { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 7px; }
.sp-item { padding: 8px 9px; border-radius: 8px; background: #f8fafc; border: 1px solid #e2e8f0; display: flex; flex-direction: column; gap: 5px; }
.sp-item-top { display: flex; align-items: flex-start; justify-content: space-between; gap: 8px; }
.sp-stem { margin: 0; min-width: 0; flex: 1; font-size: 12.5px; color: #0f172a; overflow-wrap: anywhere; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
.sp-mini-btn { padding: 3px 8px; flex-shrink: 0; color: #2563eb; border-color: #bfdbfe; background: #eff6ff; }
.sp-disabled-tag { padding: 2px 6px; border-radius: 6px; background: #e2e8f0; color: #64748b; font-size: 11px; white-space: nowrap; flex-shrink: 0; }
.sp-submitted { padding: 4px 7px; border-radius: 6px; background: #fff; border: 1px dashed #cbd5e1; font-size: 12px; color: #334155; overflow-wrap: anywhere; }
.sp-sub-label { color: #64748b; margin-right: 6px; }
.sp-sub-text { color: #b91c1c; font-weight: 500; }
.sp-meta { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 8px; font-size: 11px; color: #64748b; }
.sp-chip { padding: 1px 6px; border-radius: 5px; font-weight: 600; font-size: 10.5px; }
.sp-chip-due { background: #fee2e2; color: #b91c1c; }
.sp-chip-wait { background: #e0f2fe; color: #0369a1; }
.sp-chip-mode { background: #ede9fe; color: #5b21b6; }
.sp-pager { margin-top: 8px; display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.sp-page-btn { padding: 4px 10px; }
.sp-page-info { font-size: 12px; color: #475569; font-variant-numeric: tabular-nums; }
@media (min-width: 480px) {
  .sp-hero { flex-direction: row; align-items: center; justify-content: space-between; }
  .sp-primary-btn { width: auto; min-width: 148px; }
}
</style>
