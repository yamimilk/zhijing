<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import type { ProjectDetail } from '../types'

interface HistoryDay {
  date: string
  total: number
  correct: number
  seconds: number
}

interface HistoryPoint {
  title: string
  total: number
  correct: number
  seconds: number
}

interface HistoryAttempt {
  title: string
  at: string
  seconds: number
  correct: boolean
  mode: string
  submitted: string
}

interface HistoryResponse {
  days: HistoryDay[]
  points: HistoryPoint[]
  attempts: HistoryAttempt[]
}

type SectionView = 'all' | 'trend' | 'points' | 'attempts'
type DayRange = '7' | '14' | 'all'
type PointSort = 'weak' | 'volume' | 'time'
type AttemptFilter = 'all' | 'wrong' | 'correct'

const props = defineProps<{
  project: ProjectDetail
}>()

const MODE_LABELS: Record<string, string> = {
  exam: '模拟考',
  custom: '自定义',
  continue: '顺序练习',
  random: '随机练习',
  wrong: '错题回顾',
  star: '收藏练习',
  chapter: '章节练习',
  single: '单题练习',
  practice: '练习',
}

const loading = ref(false)
const errorMessage = ref('')
const days = ref<HistoryDay[]>([])
const points = ref<HistoryPoint[]>([])
const attempts = ref<HistoryAttempt[]>([])

const activeSection = ref<SectionView>('all')
const dayRange = ref<DayRange>('14')
const selectedDate = ref<string>('')
const showDayTable = ref(false)

const pointSort = ref<PointSort>('weak')
const showAllPoints = ref(false)

const attemptFilter = ref<AttemptFilter>('all')
const attemptLimit = ref(20)

let requestSeq = 0

function safeNum(val: unknown): number {
  const n = Number(val)
  return Number.isFinite(n) && n >= 0 ? n : 0
}

function calcRate(correct: number, total: number): number {
  if (total <= 0) return 0
  return Math.min(100, Math.max(0, Math.round((correct / total) * 100)))
}

function rateLevel(rate: number, total: number): 'good' | 'mid' | 'low' | 'none' {
  if (total <= 0) return 'none'
  if (rate >= 80) return 'good'
  if (rate >= 60) return 'mid'
  return 'low'
}

function formatDuration(seconds: number): string {
  const s = Math.max(0, Math.round(seconds))
  if (s < 60) return `${s}秒`
  const h = Math.floor(s / 3600)
  const m = Math.floor((s % 3600) / 60)
  const remS = s % 60
  if (h > 0) {
    return m > 0 ? `${h}时${m}分` : `${h}小时`
  }
  return remS > 0 ? `${m}分${remS}秒` : `${m}分钟`
}

function formatShortDate(dateStr: string): string {
  const match = dateStr.match(/^(\d{4})-(\d{2})-(\d{2})/)
  if (match && match[2] && match[3]) {
    return `${match[2]}/${match[3]}`
  }
  return dateStr.slice(-5)
}

function formatDateTime(raw: string): string {
  if (!raw) return '--'
  const ts = Date.parse(raw)
  if (Number.isNaN(ts)) return raw
  const d = new Date(ts)
  const now = new Date()
  const pad = (v: number) => String(v).padStart(2, '0')
  const md = `${pad(d.getMonth() + 1)}-${pad(d.getDate())}`
  const hm = `${pad(d.getHours())}:${pad(d.getMinutes())}`
  if (d.getFullYear() !== now.getFullYear()) {
    return `${d.getFullYear()}-${md} ${hm}`
  }
  return `${md} ${hm}`
}

function formatMode(mode: string): string {
  if (!mode) return '练习'
  return MODE_LABELS[mode] ?? mode
}

function formatSubmitted(raw: string): string {
  if (!raw || !raw.trim()) return '未作答'
  const trimmed = raw.trim()
  if (trimmed.startsWith('[') && trimmed.endsWith(']')) {
    try {
      const parsed: unknown = JSON.parse(trimmed)
      if (Array.isArray(parsed)) {
        const parts = parsed.map((x) => String(x)).filter((x) => x.length > 0)
        return parts.length > 0 ? parts.join('、') : '未作答'
      }
    } catch {
      // Fall through to raw string
    }
  }
  return raw
}

async function extractError(res: Response, fallback: string): Promise<string> {
  try {
    const text = await res.text()
    if (text) {
      const data = JSON.parse(text) as { error?: unknown }
      if (typeof data.error === 'string' && data.error.trim()) {
        return data.error.trim()
      }
    }
  } catch {
    // Ignore parse error
  }
  return `${fallback}（HTTP ${res.status}）`
}

const sortedDays = computed(() =>
  [...days.value].sort((a, b) => a.date.localeCompare(b.date)),
)

const visibleDays = computed(() => {
  const list = sortedDays.value
  if (dayRange.value === '7') return list.slice(-7)
  if (dayRange.value === '14') return list.slice(-14)
  return list
})

const maxDayTotal = computed(() => {
  let m = 1
  for (const d of visibleDays.value) {
    if (d.total > m) m = d.total
  }
  return m
})

const selectedDay = computed<HistoryDay | null>(() => {
  const list = visibleDays.value
  if (list.length === 0) return null
  return list.find((d) => d.date === selectedDate.value) ?? list[list.length - 1] ?? null
})

const trendPolylinePoints = computed(() => {
  const list = visibleDays.value
  if (list.length < 2) return ''
  const width = 280
  const height = 56
  const padX = 10
  const padY = 8
  const innerW = width - padX * 2
  const innerH = height - padY * 2

  return list
    .map((d, idx) => {
      const x = padX + (idx / (list.length - 1)) * innerW
      const rate = calcRate(d.correct, d.total)
      const y = padY + innerH - (rate / 100) * innerH
      return `${x.toFixed(1)},${y.toFixed(1)}`
    })
    .join(' ')
})

const trendDots = computed(() => {
  const list = visibleDays.value
  if (list.length === 0) return []
  const width = 280
  const height = 56
  const padX = 10
  const padY = 8
  const innerW = width - padX * 2
  const innerH = height - padY * 2

  return list.map((d, idx) => {
    const x =
      list.length === 1 ? width / 2 : padX + (idx / (list.length - 1)) * innerW
    const rate = calcRate(d.correct, d.total)
    const y = padY + innerH - (rate / 100) * innerH
    return {
      date: d.date,
      x: Number(x.toFixed(1)),
      y: Number(y.toFixed(1)),
      rate,
    }
  })
})

const summaryStats = computed(() => {
  if (days.value.length > 0) {
    let total = 0
    let correct = 0
    let seconds = 0
    for (const d of days.value) {
      total += d.total
      correct += d.correct
      seconds += d.seconds
    }
    return {
      total,
      correct,
      rate: calcRate(correct, total),
      seconds,
      activeDays: days.value.filter((d) => d.total > 0).length || days.value.length,
    }
  }
  let total = attempts.value.length
  let correct = 0
  let seconds = 0
  for (const a of attempts.value) {
    if (a.correct) correct += 1
    seconds += a.seconds
  }
  return {
    total,
    correct,
    rate: calcRate(correct, total),
    seconds,
    activeDays: 0,
  }
})

const sortedPoints = computed(() => {
  const list = [...points.value]
  list.sort((a, b) => {
    if (pointSort.value === 'volume') {
      if (b.total !== a.total) return b.total - a.total
      return calcRate(a.correct, a.total) - calcRate(b.correct, b.total)
    }
    if (pointSort.value === 'time') {
      if (b.seconds !== a.seconds) return b.seconds - a.seconds
      return b.total - a.total
    }
    // 'weak': lowest accuracy first; tie-break by higher practice volume
    const rateA = a.total > 0 ? a.correct / a.total : 1
    const rateB = b.total > 0 ? b.correct / b.total : 1
    if (rateA !== rateB) return rateA - rateB
    return b.total - a.total
  })
  return list
})

const visiblePoints = computed(() => {
  if (showAllPoints.value || sortedPoints.value.length <= 8) {
    return sortedPoints.value
  }
  return sortedPoints.value.slice(0, 8)
})

const wrongAttemptCount = computed(() =>
  attempts.value.filter((a) => !a.correct).length,
)

const correctAttemptCount = computed(() =>
  attempts.value.filter((a) => a.correct).length,
)

const filteredAttempts = computed(() => {
  if (attemptFilter.value === 'wrong') {
    return attempts.value.filter((a) => !a.correct)
  }
  if (attemptFilter.value === 'correct') {
    return attempts.value.filter((a) => a.correct)
  }
  return attempts.value
})

const visibleAttempts = computed(() =>
  filteredAttempts.value.slice(0, attemptLimit.value),
)

const remainingAttempts = computed(() =>
  Math.max(0, filteredAttempts.value.length - visibleAttempts.value.length),
)

function barHeightPct(val: number): string {
  if (val <= 0) return '4%'
  const pct = Math.max(10, Math.round((val / maxDayTotal.value) * 100))
  return `${pct}%`
}

function correctRatioPct(day: HistoryDay): string {
  if (day.total <= 0) return '0%'
  return `${calcRate(day.correct, day.total)}%`
}

async function loadHistory(): Promise<void> {
  const seq = ++requestSeq
  const pid = props.project.id
  loading.value = true
  errorMessage.value = ''

  try {
    const res = await fetch(`/api/projects/${encodeURIComponent(pid)}/history`, {
      method: 'GET',
      credentials: 'same-origin',
    })
    if (seq !== requestSeq) return
    if (!res.ok) {
      errorMessage.value = await extractError(res, '加载学习历史失败')
      return
    }
    const raw = (await res.json()) as Partial<HistoryResponse>
    if (seq !== requestSeq) return

    days.value = Array.isArray(raw.days)
      ? raw.days.map((d) => ({
          date: String(d.date ?? ''),
          total: safeNum(d.total),
          correct: safeNum(d.correct),
          seconds: safeNum(d.seconds),
        }))
      : []

    points.value = Array.isArray(raw.points)
      ? raw.points.map((p) => ({
          title: String(p.title ?? ''),
          total: safeNum(p.total),
          correct: safeNum(p.correct),
          seconds: safeNum(p.seconds),
        }))
      : []

    attempts.value = Array.isArray(raw.attempts)
      ? raw.attempts.map((a) => ({
          title: String(a.title ?? ''),
          at: String(a.at ?? ''),
          seconds: safeNum(a.seconds),
          correct: Boolean(a.correct),
          mode: String(a.mode ?? ''),
          submitted: String(a.submitted ?? ''),
        }))
      : []

    const latest = sortedDays.value[sortedDays.value.length - 1]
    selectedDate.value = latest ? latest.date : ''
  } catch {
    if (seq !== requestSeq) return
    errorMessage.value = '网络连接失败，无法加载历史记录'
  } finally {
    if (seq === requestSeq) {
      loading.value = false
    }
  }
}

watch(
  () => props.project.id,
  () => {
    selectedDate.value = ''
    showDayTable.value = false
    showAllPoints.value = false
    attemptFilter.value = 'all'
    attemptLimit.value = 20
    void loadHistory()
  },
  { immediate: true },
)

watch(attemptFilter, () => {
  attemptLimit.value = 20
})

defineExpose({
  refresh: loadHistory,
})
</script>

<template>
  <section class="trend-panel" aria-label="学习趋势与记录">
    <!-- Top Header & Overview -->
    <div class="card header-card">
      <div class="header-row">
        <div class="header-title-wrap">
          <h3 class="section-title">学习趋势</h3>
          <span class="sub-title">{{ project.title }}</span>
        </div>
        <button
          type="button"
          class="btn-refresh"
          :disabled="loading"
          @click="loadHistory"
        >
          {{ loading ? '加载中…' : '刷新' }}
        </button>
      </div>

      <div v-if="errorMessage" class="banner-error" role="alert">
        <span class="error-text">{{ errorMessage }}</span>
        <button type="button" class="retry-btn" @click="loadHistory">重试</button>
      </div>

      <div class="kpi-grid">
        <div class="kpi-cell">
          <span class="kpi-val">{{ summaryStats.total }}</span>
          <span class="kpi-label">总作答</span>
        </div>
        <div class="kpi-cell">
          <span class="kpi-val accent">{{ summaryStats.rate }}%</span>
          <span class="kpi-label">正确率</span>
        </div>
        <div class="kpi-cell">
          <span class="kpi-val">{{ formatDuration(summaryStats.seconds) }}</span>
          <span class="kpi-label">累计用时</span>
        </div>
        <div class="kpi-cell">
          <span class="kpi-val">{{ summaryStats.activeDays }}天</span>
          <span class="kpi-label">活跃天数</span>
        </div>
      </div>

      <p class="sub-title">按北京时间统计。组卷用时按题均摊，流水显示最近 200 条。</p>
      <div class="section-tabs" role="tablist" aria-label="统计视图">
        <button
          type="button"
          role="tab"
          class="tab-btn"
          :aria-selected="activeSection === 'all'"
          :class="{ 'is-active': activeSection === 'all' }"
          @click="activeSection = 'all'"
        >
          全部
        </button>
        <button
          type="button"
          role="tab"
          class="tab-btn"
          :aria-selected="activeSection === 'trend'"
          :class="{ 'is-active': activeSection === 'trend' }"
          @click="activeSection = 'trend'"
        >
          趋势
        </button>
        <button
          type="button"
          role="tab"
          class="tab-btn"
          :aria-selected="activeSection === 'points'"
          :class="{ 'is-active': activeSection === 'points' }"
          @click="activeSection = 'points'"
        >
          知识点
        </button>
        <button
          type="button"
          role="tab"
          class="tab-btn"
          :aria-selected="activeSection === 'attempts'"
          :class="{ 'is-active': activeSection === 'attempts' }"
          @click="activeSection = 'attempts'"
        >
          流水
        </button>
      </div>
    </div>

    <div v-if="loading && days.length === 0 && points.length === 0 && attempts.length === 0" class="card empty-box">
      <p class="muted">正在加载学习数据…</p>
    </div>

    <template v-else>
      <!-- 1. Daily Trend Section -->
      <div
        v-if="activeSection === 'all' || activeSection === 'trend'"
        class="card block-card"
      >
        <div class="block-head">
          <h4 class="block-title">每日趋势</h4>
          <div v-if="sortedDays.length > 7" class="pill-group">
            <button
              type="button"
              class="mini-pill"
              :class="{ 'is-active': dayRange === '7' }"
              @click="dayRange = '7'"
            >
              7天
            </button>
            <button
              type="button"
              class="mini-pill"
              :class="{ 'is-active': dayRange === '14' }"
              @click="dayRange = '14'"
            >
              14天
            </button>
            <button
              type="button"
              class="mini-pill"
              :class="{ 'is-active': dayRange === 'all' }"
              @click="dayRange = 'all'"
            >
              全部
            </button>
          </div>
        </div>

        <p v-if="visibleDays.length === 0" class="empty-text">
          暂无每日趋势数据，完成练习或考试后将在此展示。
        </p>

        <template v-else>
          <!-- Accuracy Sparkline -->
          <div class="spark-wrap">
            <div class="spark-legend">
              <span>正确率走势</span>
              <span class="legend-right">
                <i class="dot dot-ok"></i>答对
                <i class="dot dot-total"></i>总题量
              </span>
            </div>
            <svg
              class="spark-svg"
              viewBox="0 0 280 56"
              preserveAspectRatio="none"
              aria-hidden="true"
            >
              <line x1="10" y1="8" x2="270" y2="8" class="spark-grid" />
              <line x1="10" y1="28" x2="270" y2="28" class="spark-grid" />
              <line x1="10" y1="48" x2="270" y2="48" class="spark-grid" />
              <polyline
                v-if="trendPolylinePoints"
                :points="trendPolylinePoints"
                class="spark-line"
              />
              <circle
                v-for="pt in trendDots"
                :key="pt.date"
                :cx="pt.x"
                :cy="pt.y"
                :r="selectedDay?.date === pt.date ? 4 : 2.6"
                class="spark-dot"
                :class="{ 'is-selected': selectedDay?.date === pt.date }"
              />
            </svg>
          </div>

          <!-- Interactive Daily Bars -->
          <div class="bars-scroll">
            <div class="bars-row">
              <button
                v-for="day in visibleDays"
                :key="day.date"
                type="button"
                class="bar-col"
                :class="{ 'is-selected': selectedDay?.date === day.date }"
                :aria-pressed="selectedDay?.date === day.date"
                @click="selectedDate = day.date"
              >
                <span class="bar-num">{{ day.total }}</span>
                <span class="bar-track">
                  <span class="bar-total" :style="{ height: barHeightPct(day.total) }">
                    <span class="bar-correct" :style="{ height: correctRatioPct(day) }"></span>
                  </span>
                </span>
                <span class="bar-date">{{ formatShortDate(day.date) }}</span>
              </button>
            </div>
          </div>

          <!-- Selected Day Detail -->
          <div v-if="selectedDay" class="day-detail">
            <span class="detail-date">{{ selectedDay.date }}</span>
            <span class="detail-meta">
              作答 <strong>{{ selectedDay.total }}</strong> 题 · 答对
              <strong>{{ selectedDay.correct }}</strong> 题（{{
                calcRate(selectedDay.correct, selectedDay.total)
              }}%）· 用时 {{ formatDuration(selectedDay.seconds) }}
            </span>
          </div>

          <button
            type="button"
            class="toggle-link"
            @click="showDayTable = !showDayTable"
          >
            {{ showDayTable ? '收起每日明细' : `查看每日明细 (${visibleDays.length}天)` }}
          </button>

          <div v-if="showDayTable" class="day-list">
            <div
              v-for="day in [...visibleDays].reverse()"
              :key="`row-${day.date}`"
              class="day-row"
            >
              <span class="day-row-date">{{ day.date }}</span>
              <span class="day-row-stat">
                {{ day.correct }}/{{ day.total }}
                ({{ calcRate(day.correct, day.total) }}%)
              </span>
              <span class="day-row-time">{{ formatDuration(day.seconds) }}</span>
            </div>
          </div>
        </template>
      </div>

      <!-- 2. Knowledge Points Section -->
      <div
        v-if="activeSection === 'all' || activeSection === 'points'"
        class="card block-card"
      >
        <div class="block-head">
          <h4 class="block-title">知识点掌握 ({{ points.length }})</h4>
          <div v-if="points.length > 1" class="pill-group">
            <button
              type="button"
              class="mini-pill"
              :class="{ 'is-active': pointSort === 'weak' }"
              @click="pointSort = 'weak'"
            >
              薄弱
            </button>
            <button
              type="button"
              class="mini-pill"
              :class="{ 'is-active': pointSort === 'volume' }"
              @click="pointSort = 'volume'"
            >
              题量
            </button>
            <button
              type="button"
              class="mini-pill"
              :class="{ 'is-active': pointSort === 'time' }"
              @click="pointSort = 'time'"
            >
              耗时
            </button>
          </div>
        </div>

        <p v-if="points.length === 0" class="empty-text">暂无知识点统计记录。</p>

        <div v-else class="point-list">
          <div
            v-for="(pt, idx) in visiblePoints"
            :key="`${pt.title}-${idx}`"
            class="point-item"
          >
            <div class="point-top">
              <span class="point-title">{{ pt.title || '未命名知识点' }}</span>
              <span
                class="rate-badge"
                :class="`rate-${rateLevel(calcRate(pt.correct, pt.total), pt.total)}`"
              >
                {{ pt.total > 0 ? `${calcRate(pt.correct, pt.total)}%` : '--' }}
              </span>
            </div>

            <div class="point-bar-track">
              <div
                class="point-bar-fill"
                :class="`rate-${rateLevel(calcRate(pt.correct, pt.total), pt.total)}`"
                :style="{ width: `${calcRate(pt.correct, pt.total)}%` }"
              ></div>
            </div>

            <div class="point-meta">
              <span>答对 {{ pt.correct }}/{{ pt.total }} 题</span>
              <span>
                用时 {{ formatDuration(pt.seconds) }}
                <template v-if="pt.total > 0">
                  · 均 {{ formatDuration(pt.seconds / pt.total) }}/题
                </template>
              </span>
            </div>
          </div>

          <button
            v-if="sortedPoints.length > 8"
            type="button"
            class="toggle-link"
            @click="showAllPoints = !showAllPoints"
          >
            {{ showAllPoints ? '收起知识点' : `展开全部知识点 (${sortedPoints.length})` }}
          </button>
        </div>
      </div>

      <!-- 3. Attempts Log Section -->
      <div
        v-if="activeSection === 'all' || activeSection === 'attempts'"
        class="card block-card"
      >
        <div class="block-head">
          <h4 class="block-title">作答流水 ({{ attempts.length }})</h4>
          <div v-if="attempts.length > 0" class="pill-group">
            <button
              type="button"
              class="mini-pill"
              :class="{ 'is-active': attemptFilter === 'all' }"
              @click="attemptFilter = 'all'"
            >
              全部
            </button>
            <button
              type="button"
              class="mini-pill"
              :class="{ 'is-active': attemptFilter === 'wrong' }"
              @click="attemptFilter = 'wrong'"
            >
              错题 {{ wrongAttemptCount }}
            </button>
            <button
              type="button"
              class="mini-pill"
              :class="{ 'is-active': attemptFilter === 'correct' }"
              @click="attemptFilter = 'correct'"
            >
              答对 {{ correctAttemptCount }}
            </button>
          </div>
        </div>

        <p v-if="filteredAttempts.length === 0" class="empty-text">
          {{ attempts.length === 0 ? '暂无作答流水记录。' : '当前筛选下没有匹配的作答记录。' }}
        </p>

        <div v-else class="attempt-list">
          <article
            v-for="(item, idx) in visibleAttempts"
            :key="`${item.at}-${idx}`"
            class="attempt-item"
          >
            <div class="attempt-head">
              <span
                class="status-badge"
                :class="item.correct ? 'is-ok' : 'is-bad'"
              >
                {{ item.correct ? '答对' : '答错' }}
              </span>
              <span class="mode-badge">{{ formatMode(item.mode) }}</span>
              <span class="attempt-time">{{ formatDateTime(item.at) }}</span>
            </div>

            <p class="attempt-title">{{ item.title || '未命名题目' }}</p>

            <div class="attempt-foot">
              <span class="attempt-sub">
                作答：<strong>{{ formatSubmitted(item.submitted) }}</strong>
              </span>
              <span class="attempt-sec">耗时 {{ formatDuration(item.seconds) }}</span>
            </div>
          </article>

          <button
            v-if="remainingAttempts > 0"
            type="button"
            class="toggle-link"
            @click="attemptLimit += 20"
          >
            加载更多（剩余 {{ remainingAttempts }} 条）
          </button>
        </div>
      </div>
    </template>
  </section>
</template>

<style scoped>
.trend-panel {
  --tp-bg: #ffffff;
  --tp-surface: #f5f7fa;
  --tp-border: #dde3ec;
  --tp-text: #18202c;
  --tp-muted: #5c6676;
  --tp-accent: #2563eb;
  --tp-accent-soft: #eff6ff;
  --tp-accent-text: #1d4ed8;
  --tp-ok: #15803d;
  --tp-ok-soft: #ecfdf3;
  --tp-warn: #b45309;
  --tp-warn-soft: #fffbeb;
  --tp-bad: #dc2626;
  --tp-bad-soft: #fef2f2;
  --tp-bar-bg: #cbd5e1;

  display: flex;
  flex-direction: column;
  gap: 10px;
  width: 100%;
  max-width: 100%;
  color: var(--tp-text);
  font-size: 14px;
  line-height: 1.5;
  overflow-x: hidden;
}

.trend-panel,
.trend-panel * {
  box-sizing: border-box;
}

@media (prefers-color-scheme: dark) {
  .trend-panel {
    --tp-bg: #151a22;
    --tp-surface: #1d2430;
    --tp-border: #2e3748;
    --tp-text: #edf1f7;
    --tp-muted: #98a4b5;
    --tp-accent: #3b82f6;
    --tp-accent-soft: rgba(59, 130, 246, 0.16);
    --tp-accent-text: #93c5fd;
    --tp-ok: #4ade80;
    --tp-ok-soft: rgba(34, 197, 94, 0.16);
    --tp-warn: #fbbf24;
    --tp-warn-soft: rgba(245, 158, 11, 0.16);
    --tp-bad: #f87171;
    --tp-bad-soft: rgba(239, 68, 68, 0.16);
    --tp-bar-bg: #364152;
  }
}

.card {
  background: var(--tp-bg);
  border: 1px solid var(--tp-border);
  border-radius: 12px;
  padding: 12px;
  min-width: 0;
}

.header-card,
.block-card {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.header-row {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px;
}

.header-title-wrap {
  min-width: 0;
  flex: 1;
}

.section-title {
  margin: 0;
  font-size: 16px;
  font-weight: 600;
}

.sub-title {
  display: block;
  font-size: 12px;
  color: var(--tp-muted);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.btn-refresh {
  flex-shrink: 0;
  border: 1px solid var(--tp-border);
  background: var(--tp-surface);
  color: var(--tp-text);
  border-radius: 8px;
  padding: 5px 10px;
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
}

.btn-refresh:disabled {
  opacity: 0.6;
  cursor: not-allowed;
}

.banner-error {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 8px 10px;
  border-radius: 8px;
  background: var(--tp-bad-soft);
  border: 1px solid var(--tp-bad);
  color: var(--tp-bad);
  font-size: 12px;
}

.error-text {
  flex: 1;
  min-width: 0;
  overflow-wrap: anywhere;
}

.retry-btn {
  flex-shrink: 0;
  border: none;
  background: transparent;
  color: inherit;
  font-size: 12px;
  font-weight: 700;
  cursor: pointer;
  padding: 2px 4px;
}

.kpi-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 6px;
}

.kpi-cell {
  display: flex;
  flex-direction: column;
  align-items: center;
  padding: 8px 4px;
  border-radius: 10px;
  background: var(--tp-surface);
  min-width: 0;
}

.kpi-val {
  font-size: 15px;
  font-weight: 700;
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  max-width: 100%;
}

.kpi-val.accent {
  color: var(--tp-accent-text);
}

.kpi-label {
  font-size: 11px;
  color: var(--tp-muted);
}

.section-tabs {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 4px;
  background: var(--tp-surface);
  padding: 3px;
  border-radius: 10px;
}

.tab-btn {
  border: none;
  background: transparent;
  color: var(--tp-muted);
  font-size: 12px;
  font-weight: 600;
  padding: 7px 4px;
  border-radius: 7px;
  cursor: pointer;
  white-space: nowrap;
}

.tab-btn.is-active {
  background: var(--tp-bg);
  color: var(--tp-accent-text);
  box-shadow: 0 1px 2px rgba(0, 0, 0, 0.08);
}

.empty-box {
  text-align: center;
  padding: 24px 12px;
}

.muted,
.empty-text {
  margin: 0;
  font-size: 13px;
  color: var(--tp-muted);
}

.block-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
}

.block-title {
  margin: 0;
  font-size: 14px;
  font-weight: 700;
}

.pill-group {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}

.mini-pill {
  border: 1px solid var(--tp-border);
  background: var(--tp-surface);
  color: var(--tp-muted);
  border-radius: 999px;
  padding: 3px 8px;
  font-size: 11px;
  font-weight: 600;
  cursor: pointer;
}

.mini-pill.is-active {
  background: var(--tp-accent-soft);
  border-color: var(--tp-accent);
  color: var(--tp-accent-text);
}

/* Trend chart */
.spark-wrap {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.spark-legend {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  font-size: 11px;
  color: var(--tp-muted);
}

.legend-right {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.dot {
  display: inline-block;
  width: 8px;
  height: 8px;
  border-radius: 2px;
  margin-right: 2px;
}

.dot-ok {
  background: var(--tp-ok);
}

.dot-total {
  background: var(--tp-bar-bg);
}

.spark-svg {
  width: 100%;
  height: 56px;
  display: block;
  background: var(--tp-surface);
  border-radius: 8px;
}

.spark-grid {
  stroke: var(--tp-border);
  stroke-width: 1;
  stroke-dasharray: 2 3;
}

.spark-line {
  fill: none;
  stroke: var(--tp-accent);
  stroke-width: 2;
  stroke-linejoin: round;
  stroke-linecap: round;
}

.spark-dot {
  fill: var(--tp-accent);
}

.spark-dot.is-selected {
  fill: var(--tp-ok);
}

.bars-scroll {
  overflow-x: auto;
  padding-bottom: 2px;
}

.bars-row {
  display: flex;
  align-items: flex-end;
  gap: 4px;
  min-width: 100%;
}

.bar-col {
  flex: 1 0 34px;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 4px;
  padding: 4px 2px;
  border: 1px solid transparent;
  border-radius: 8px;
  background: transparent;
  color: var(--tp-text);
  cursor: pointer;
}

.bar-col.is-selected {
  background: var(--tp-accent-soft);
  border-color: var(--tp-accent);
}

.bar-num {
  font-size: 11px;
  color: var(--tp-muted);
  font-variant-numeric: tabular-nums;
}

.bar-track {
  display: flex;
  align-items: flex-end;
  justify-content: center;
  width: 18px;
  height: 68px;
}

.bar-total {
  width: 100%;
  border-radius: 4px 4px 2px 2px;
  background: var(--tp-bar-bg);
  display: flex;
  align-items: flex-end;
  overflow: hidden;
}

.bar-correct {
  width: 100%;
  background: var(--tp-ok);
  border-radius: 2px;
}

.bar-date {
  font-size: 10px;
  color: var(--tp-muted);
  white-space: nowrap;
  font-variant-numeric: tabular-nums;
}

.day-detail {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 8px 10px;
  border-radius: 8px;
  background: var(--tp-surface);
  font-size: 12px;
}

.detail-date {
  font-weight: 700;
}

.detail-meta {
  color: var(--tp-muted);
}

.detail-meta strong {
  color: var(--tp-text);
}

.day-list {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.day-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 6px 8px;
  border-radius: 6px;
  background: var(--tp-surface);
  font-size: 12px;
  font-variant-numeric: tabular-nums;
}

.day-row-date {
  font-weight: 600;
}

.day-row-stat {
  color: var(--tp-text);
}

.day-row-time {
  color: var(--tp-muted);
}

.toggle-link {
  align-self: center;
  border: none;
  background: transparent;
  color: var(--tp-accent-text);
  font-size: 12px;
  font-weight: 600;
  padding: 4px 8px;
  cursor: pointer;
}

/* Knowledge points */
.point-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.point-item {
  display: flex;
  flex-direction: column;
  gap: 5px;
  padding: 9px 10px;
  border-radius: 10px;
  background: var(--tp-surface);
}

.point-top {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px;
}

.point-title {
  font-size: 13px;
  font-weight: 600;
  min-width: 0;
  flex: 1;
  overflow-wrap: anywhere;
}

.rate-badge {
  flex-shrink: 0;
  font-size: 11px;
  font-weight: 700;
  padding: 1px 7px;
  border-radius: 999px;
  font-variant-numeric: tabular-nums;
}

.rate-badge.rate-good {
  background: var(--tp-ok-soft);
  color: var(--tp-ok);
}

.rate-badge.rate-mid {
  background: var(--tp-warn-soft);
  color: var(--tp-warn);
}

.rate-badge.rate-low {
  background: var(--tp-bad-soft);
  color: var(--tp-bad);
}

.rate-badge.rate-none {
  background: var(--tp-bg);
  color: var(--tp-muted);
}

.point-bar-track {
  width: 100%;
  height: 6px;
  border-radius: 999px;
  background: var(--tp-border);
  overflow: hidden;
}

.point-bar-fill {
  height: 100%;
  border-radius: 999px;
}

.point-bar-fill.rate-good {
  background: var(--tp-ok);
}

.point-bar-fill.rate-mid {
  background: var(--tp-warn);
}

.point-bar-fill.rate-low {
  background: var(--tp-bad);
}

.point-bar-fill.rate-none {
  background: var(--tp-muted);
}

.point-meta {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  gap: 4px 8px;
  font-size: 11px;
  color: var(--tp-muted);
}

/* Attempts log */
.attempt-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.attempt-item {
  display: flex;
  flex-direction: column;
  gap: 5px;
  padding: 9px 10px;
  border-radius: 10px;
  background: var(--tp-surface);
}

.attempt-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}

.status-badge {
  font-size: 11px;
  font-weight: 700;
  padding: 1px 6px;
  border-radius: 5px;
}

.status-badge.is-ok {
  background: var(--tp-ok-soft);
  color: var(--tp-ok);
}

.status-badge.is-bad {
  background: var(--tp-bad-soft);
  color: var(--tp-bad);
}

.mode-badge {
  font-size: 11px;
  padding: 1px 6px;
  border-radius: 5px;
  background: var(--tp-bg);
  border: 1px solid var(--tp-border);
  color: var(--tp-muted);
}

.attempt-time {
  margin-left: auto;
  font-size: 11px;
  color: var(--tp-muted);
  font-variant-numeric: tabular-nums;
}

.attempt-title {
  margin: 0;
  font-size: 13px;
  font-weight: 600;
  overflow-wrap: anywhere;
}

.attempt-foot {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  justify-content: space-between;
  gap: 4px 8px;
  font-size: 12px;
  color: var(--tp-muted);
}

.attempt-sub {
  min-width: 0;
  overflow-wrap: anywhere;
}

.attempt-sub strong {
  color: var(--tp-text);
  font-weight: 600;
}

.attempt-sec {
  flex-shrink: 0;
  font-size: 11px;
}

@media (max-width: 360px) {
  .card {
    padding: 10px;
  }

  .kpi-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
</style>
