<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import {
  AlertTriangle,
  CheckCircle2,
  FilePlus2,
  FolderPlus,
  History,
  PauseCircle,
  RefreshCw,
  ShieldCheck,
  Sparkles,
  Trash2,
  XCircle,
} from '@lucide/vue'
import type { ReviewQuestionItem, SourcePassageItem } from '../types'

export type QuestionKind = 'cloze' | 'single' | 'multi' | 'judge' | 'short' | 'card'

export interface LearningChapter {
  id: string
  title: string
  parentId: string | null
  position: number
}

export interface LearningPoint {
  id: string
  chapterId: string
  title: string
  passageId: string
  quote: string
  score: number
  reason: string
  covered: boolean
}

export interface LearningCoverage {
  total: number
  covered: number
  scanned: number
  passages: number
}

export interface LearningConflict {
  id: string
  leftId: string
  rightId: string
  leftQuote: string
  rightQuote: string
  leftLocation: string
  rightLocation: string
  reason: string
}

export interface LearningJob {
  id: string
  kind: 'generate' | 'review' | string
  status: 'queued' | 'running' | 'cancelled' | 'failed' | 'completed' | string
  total: number
  done: number
  failed: number
  created: number
  message: string
}

export interface LearningCheck {
  questionId: string
  passed: boolean
  reason: string
}

export interface LearningPanelData {
  chapters: LearningChapter[]
  points: LearningPoint[]
  coverage: LearningCoverage
  conflicts: LearningConflict[]
  jobs: LearningJob[]
  checks: LearningCheck[]
  reviewHost: string
  modelHost: string
}

type StudioQuestion = ReviewQuestionItem & { kind?: string }

interface HighlightSegment {
  text: string
  highlight: boolean
}

interface HighlightResult {
  matched: boolean
  truncated: boolean
  segments: HighlightSegment[]
}

interface ChapterTreeRow {
  chapter: LearningChapter
  depth: number
  parentTitle: string
  siblingIndex: number
  siblingCount: number
  prevSibling: LearningChapter | null
  nextSibling: LearningChapter | null
  childCount: number
  pointCount: number
}

const props = defineProps<{
  projectId: string
  passages: SourcePassageItem[]
  questions: StudioQuestion[]
}>()

const emit = defineEmits<{
  (e: 'refresh'): void
  (e: 'unauthorized', message: string): void
  (e: 'blockers-changed', blockers: Record<string, string[]>): void
}>()

const QUESTION_KIND_META: Record<QuestionKind, { label: string; desc: string }> = {
  cloze: { label: '挖空', desc: '原文精确挖空作答' },
  single: { label: '单选', desc: '用原文片段其他词作选项' },
  multi: { label: '多选', desc: '按原答案不同字符集合' },
  judge: { label: '判断', desc: '核对拟填词是否符合原文' },
  short: { label: '简答', desc: '原文默写' },
  card: { label: '卡片', desc: '卡片自评' },
}

const QUESTION_KIND_LIST: QuestionKind[] = [
  'cloze',
  'single',
  'multi',
  'judge',
  'short',
  'card',
]

const JOB_STATUS_LABELS: Record<string, string> = {
  queued: '排队中',
  running: '执行中',
  cancelled: '已取消',
  failed: '失败',
  completed: '已完成',
}

const JOB_KIND_LABELS: Record<string, string> = {
  generate: '批量生成',
  review: '独立审核',
}

const QUESTION_STATUS_LABELS: Record<string, string> = {
  draft: '草稿',
  pending_review: '待审核',
  approved: '已发布',
  rejected: '已驳回',
  suspended: '已挂起',
}

const POLL_INTERVAL_MS = 2000
const MAX_CONSECUTIVE_POLL_ERRORS = 3

const panelData = ref<LearningPanelData | null>(null)
const loading = ref<boolean>(true)
const polling = ref<boolean>(false)
const actionBusy = ref<boolean>(false)
const formattingQuestionId = ref<string | null>(null)
const panelError = ref<string | null>(null)
const panelNotice = ref<string | null>(null)
const pollPausedByError = ref<boolean>(false)

// Chapter form state
const editingChapterId = ref<string | null>(null)
const chapterTitleInput = ref<string>('')
const chapterParentInput = ref<string>('')
const chapterPositionInput = ref<string>('0')

// Point form & filters state
const editingPointId = ref<string | null>(null)
const pointChapterInput = ref<string>('')
const pointPassageInput = ref<string>('')
const pointTitleInput = ref<string>('')
const pointQuoteInput = ref<string>('')
const pointCoverageFilter = ref<'all' | 'uncovered' | 'covered'>('all')
const pointChapterFilter = ref<string>('all')
const expandedPointPassages = ref<Record<string, boolean>>({})
const pointPassagePreviewRef = ref<HTMLElement | null>(null)

// Internal request / polling guards
let loadSeq = 0
let fetchController: AbortController | null = null
let pollTimer: number | null = null
let isUnmounted = false
let consecutivePollErrors = 0
let hadActiveJob = false
const seenCompletedJobs = new Set<string>()

function isAbortError(err: unknown): boolean {
  return err instanceof DOMException && err.name === 'AbortError'
}

function asString(value: unknown, fallback = ''): string {
  if (typeof value === 'string') return value
  if (typeof value === 'number' || typeof value === 'boolean') return String(value)
  return fallback
}

function asNumber(value: unknown, fallback = 0): number {
  const num = typeof value === 'number' ? value : Number(value)
  return Number.isFinite(num) ? num : fallback
}

function normalizeQuestionKind(kind: unknown): QuestionKind {
  if (typeof kind === 'string' && kind in QUESTION_KIND_META) {
    return kind as QuestionKind
  }
  return 'cloze'
}

function normalizePanelData(raw: unknown): LearningPanelData {
  const obj = raw && typeof raw === 'object' ? (raw as Record<string, unknown>) : {}

  const chapters: LearningChapter[] = Array.isArray(obj.chapters)
    ? obj.chapters
        .filter((item): item is Record<string, unknown> => Boolean(item && typeof item === 'object'))
        .map((item) => ({
          id: asString(item.id),
          title: asString(item.title),
          parentId:
            item.parentId === null || item.parentId === undefined || item.parentId === ''
              ? null
              : asString(item.parentId),
          position: asNumber(item.position, 0),
        }))
        .filter((item) => item.id.length > 0)
    : []

  const points: LearningPoint[] = Array.isArray(obj.points)
    ? obj.points
        .filter((item): item is Record<string, unknown> => Boolean(item && typeof item === 'object'))
        .map((item) => ({
          id: asString(item.id),
          chapterId: asString(item.chapterId),
          title: asString(item.title),
          passageId: asString(item.passageId),
          quote: asString(item.quote),
          score: asNumber(item.score, 0),
          reason: asString(item.reason),
          covered: Boolean(item.covered),
        }))
        .filter((item) => item.id.length > 0)
    : []

  const rawCov =
    obj.coverage && typeof obj.coverage === 'object'
      ? (obj.coverage as Record<string, unknown>)
      : {}
  const coverage: LearningCoverage = {
    total: asNumber(rawCov.total, points.length),
    covered: asNumber(
      rawCov.covered,
      points.filter((p) => p.covered).length,
    ),
    scanned: asNumber(rawCov.scanned, 0),
    passages: asNumber(rawCov.passages, props.passages.length),
  }

  const conflicts: LearningConflict[] = Array.isArray(obj.conflicts)
    ? obj.conflicts
        .filter((item): item is Record<string, unknown> => Boolean(item && typeof item === 'object'))
        .map((item) => ({
          id: asString(item.id),
          leftId: asString(item.leftId),
          rightId: asString(item.rightId),
          leftQuote: asString(item.leftQuote),
          rightQuote: asString(item.rightQuote),
          leftLocation: asString(item.leftLocation),
          rightLocation: asString(item.rightLocation),
          reason: asString(item.reason),
        }))
        .filter((item) => item.id.length > 0)
    : []

  const jobs: LearningJob[] = Array.isArray(obj.jobs)
    ? obj.jobs
        .filter((item): item is Record<string, unknown> => Boolean(item && typeof item === 'object'))
        .map((item) => ({
          id: asString(item.id),
          kind: asString(item.kind),
          status: asString(item.status),
          total: asNumber(item.total, 0),
          done: asNumber(item.done, 0),
          failed: asNumber(item.failed, 0),
          created: asNumber(item.created, 0),
          message: asString(item.message),
        }))
        .filter((item) => item.id.length > 0)
    : []

  const checks: LearningCheck[] = Array.isArray(obj.checks)
    ? obj.checks
        .filter((item): item is Record<string, unknown> => Boolean(item && typeof item === 'object'))
        .map((item) => ({
          questionId: asString(item.questionId),
          passed: Boolean(item.passed),
          reason: asString(item.reason),
        }))
        .filter((item) => item.questionId.length > 0)
    : []

  return {
    chapters,
    points,
    coverage,
    conflicts,
    jobs,
    checks,
    reviewHost: asString(obj.reviewHost).trim(),
    modelHost: asString(obj.modelHost).trim(),
  }
}

class LearningFetchError extends Error {
  status?: number

  constructor(message: string, status?: number) {
    super(message)
    this.name = 'LearningFetchError'
    this.status = status
  }
}

async function fetchLearningJson(
  pathSuffix = '',
  init?: RequestInit,
): Promise<LearningPanelData> {
  const baseUrl = `/api/workspace/projects/${encodeURIComponent(props.projectId)}/learning${pathSuffix}`
  const headers = new Headers(init?.headers)
  headers.set('Accept', 'application/json')
  if (typeof init?.body === 'string' && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json')
  }

  let response: Response
  try {
    response = await fetch(baseUrl, {
      credentials: 'same-origin',
      ...init,
      headers,
    })
  } catch (err: unknown) {
    if (isAbortError(err)) throw err
    throw new LearningFetchError('网络连接失败，请检查服务是否启动后重试')
  }

  const rawText = await response.text()
  let parsed: unknown = null
  if (rawText) {
    try {
      parsed = JSON.parse(rawText)
    } catch {
      if (!response.ok) {
        throw new LearningFetchError(`请求失败（HTTP ${response.status}）`, response.status)
      }
      throw new LearningFetchError('学习管理面板返回的数据格式无效', response.status)
    }
  }

  if (!response.ok) {
    const serverError =
      parsed && typeof parsed === 'object' && 'error' in parsed
        ? (parsed as { error?: unknown }).error
        : undefined
    const msg =
      typeof serverError === 'string' && serverError.trim().length > 0
        ? serverError.trim()
        : `请求失败（HTTP ${response.status}）`
    throw new LearningFetchError(msg, response.status)
  }

  return normalizePanelData(parsed)
}

function handleFetchError(err: unknown, fallback: string): void {
  if (isAbortError(err) || isUnmounted) return
  if (err instanceof LearningFetchError && err.status === 401) {
    clearPollTimer()
    emit('unauthorized', err.message || '登录状态已失效，请重新登录')
    return
  }
  panelError.value = err instanceof Error && err.message.trim() ? err.message : fallback
}

function clearPollTimer(): void {
  if (pollTimer !== null) {
    window.clearTimeout(pollTimer)
    pollTimer = null
  }
  polling.value = false
}

function isJobActive(job: LearningJob): boolean {
  return job.status === 'queued' || job.status === 'running'
}

const activeJobs = computed<LearningJob[]>(() =>
  (panelData.value?.jobs ?? []).filter((job) => isJobActive(job)),
)

const hasRunningOrQueuedJobs = computed<boolean>(() => activeJobs.value.length > 0)

function syncDefaultPointSelectors(data: LearningPanelData): void {
  if (!editingPointId.value) {
    if (
      !pointChapterInput.value ||
      !data.chapters.some((c) => c.id === pointChapterInput.value)
    ) {
      pointChapterInput.value = data.chapters[0]?.id ?? ''
    }
    if (
      !pointPassageInput.value ||
      !props.passages.some((p) => p.id === pointPassageInput.value)
    ) {
      const firstActive = props.passages.find((p) => !p.superseded) ?? props.passages[0]
      pointPassageInput.value = firstActive?.id ?? ''
    }
  }
}

function applyPanelData(nextData: LearningPanelData, fromPoll = false): void {
  const prevHadActive = hadActiveJob
  const newlyCompleted = nextData.jobs.some(
    (job) => job.status === 'completed' && !seenCompletedJobs.has(job.id),
  )
  for (const job of nextData.jobs) {
    if (job.status === 'completed') {
      seenCompletedJobs.add(job.id)
    }
  }

  const nextHasActive = nextData.jobs.some((job) => isJobActive(job))
  hadActiveJob = nextHasActive

  panelData.value = nextData
  pollPausedByError.value = false
  consecutivePollErrors = 0
  syncDefaultPointSelectors(nextData)

  if (fromPoll && ((prevHadActive && !nextHasActive) || newlyCompleted)) {
    emit('refresh')
  }

  scheduleNextPollIfNeeded()
}

function scheduleNextPollIfNeeded(): void {
  clearPollTimer()
  if (isUnmounted || !panelData.value) return
  if (!panelData.value.jobs.some((job) => isJobActive(job))) return

  polling.value = true
  pollTimer = window.setTimeout(() => {
    pollTimer = null
    void loadPanel(true)
  }, POLL_INTERVAL_MS)
}

async function loadPanel(isPoll = false): Promise<void> {
  if (isUnmounted) return
  const seq = ++loadSeq
  fetchController?.abort()
  fetchController = new AbortController()

  if (!isPoll && !panelData.value) {
    loading.value = true
  }
  if (!isPoll) {
    panelError.value = null
  }

  try {
    const data = await fetchLearningJson('', { signal: fetchController.signal })
    if (seq !== loadSeq || isUnmounted) return
    if (!isPoll) {
      for (const job of data.jobs) {
        if (job.status === 'completed') {
          seenCompletedJobs.add(job.id)
        }
      }
      hadActiveJob = data.jobs.some((job) => isJobActive(job))
    }
    applyPanelData(data, isPoll)
  } catch (err: unknown) {
    if (seq !== loadSeq || isUnmounted || isAbortError(err)) return
    if (isPoll) {
      if (err instanceof LearningFetchError && err.status === 401) {
        handleFetchError(err, '登录状态已失效，请重新登录')
        return
      }
      consecutivePollErrors += 1
      if (consecutivePollErrors >= MAX_CONSECUTIVE_POLL_ERRORS) {
        clearPollTimer()
        pollPausedByError.value = true
        handleFetchError(err, '后台任务状态轮询失败，请点击刷新恢复')
      } else {
        scheduleNextPollIfNeeded()
      }
    } else {
      handleFetchError(err, '学习管理面板加载失败')
    }
  } finally {
    if (seq === loadSeq && !isUnmounted) {
      loading.value = false
    }
  }
}

async function postAction(
  action: string,
  payload: Record<string, unknown>,
): Promise<LearningPanelData | null> {
  if (isUnmounted) return null
  const data = await fetchLearningJson(`/${encodeURIComponent(action)}`, {
    method: 'POST',
    body: JSON.stringify(payload),
  })
  if (isUnmounted) return null
  // Bump loadSeq so an in-flight background GET cannot overwrite fresher POST data.
  loadSeq += 1
  fetchController?.abort()
  applyPanelData(data, false)
  return data
}

// Derived maps & tree
const passageById = computed<Map<string, SourcePassageItem>>(() => {
  const map = new Map<string, SourcePassageItem>()
  for (const p of props.passages) {
    map.set(p.id, p)
  }
  return map
})

const chapterById = computed<Map<string, LearningChapter>>(() => {
  const map = new Map<string, LearningChapter>()
  for (const ch of panelData.value?.chapters ?? []) {
    map.set(ch.id, ch)
  }
  return map
})

const pointById = computed<Map<string, LearningPoint>>(() => {
  const map = new Map<string, LearningPoint>()
  for (const pt of panelData.value?.points ?? []) {
    map.set(pt.id, pt)
  }
  return map
})

const checkByQuestionId = computed<Map<string, LearningCheck>>(() => {
  const map = new Map<string, LearningCheck>()
  for (const chk of panelData.value?.checks ?? []) {
    map.set(chk.questionId, chk)
  }
  return map
})

const pointsCountByChapter = computed<Map<string, number>>(() => {
  const counts = new Map<string, number>()
  for (const pt of panelData.value?.points ?? []) {
    counts.set(pt.chapterId, (counts.get(pt.chapterId) ?? 0) + 1)
  }
  return counts
})

const chapterTreeRows = computed<ChapterTreeRow[]>(() => {
  const list = panelData.value?.chapters ?? []
  if (list.length === 0) return []

  const byId = chapterById.value
  const childrenMap = new Map<string | null, LearningChapter[]>()
  for (const ch of list) {
    const parentKey = ch.parentId && byId.has(ch.parentId) && ch.parentId !== ch.id ? ch.parentId : null
    const bucket = childrenMap.get(parentKey)
    if (bucket) {
      bucket.push(ch)
    } else {
      childrenMap.set(parentKey, [ch])
    }
  }

  for (const siblings of childrenMap.values()) {
    siblings.sort((a, b) => {
      if (a.position !== b.position) return a.position - b.position
      const titleCmp = a.title.localeCompare(b.title)
      if (titleCmp !== 0) return titleCmp
      return a.id.localeCompare(b.id)
    })
  }

  const rows: ChapterTreeRow[] = []
  const visited = new Set<string>()

  function walk(parentKey: string | null, depth: number): void {
    const siblings = childrenMap.get(parentKey) ?? []
    siblings.forEach((chapter, idx) => {
      if (visited.has(chapter.id)) return
      visited.add(chapter.id)
      const directChildren = childrenMap.get(chapter.id) ?? []
      rows.push({
        chapter,
        depth,
        parentTitle: parentKey ? (byId.get(parentKey)?.title ?? '上级章节') : '顶级章节',
        siblingIndex: idx,
        siblingCount: siblings.length,
        prevSibling: idx > 0 ? siblings[idx - 1] : null,
        nextSibling: idx + 1 < siblings.length ? siblings[idx + 1] : null,
        childCount: directChildren.length,
        pointCount: pointsCountByChapter.value.get(chapter.id) ?? 0,
      })
      walk(chapter.id, depth + 1)
    })
  }

  walk(null, 0)

  // Append any cyclic orphans safely so no node is hidden
  for (const ch of list) {
    if (!visited.has(ch.id)) {
      visited.add(ch.id)
      const directChildren = childrenMap.get(ch.id) ?? []
      rows.push({
        chapter: ch,
        depth: 0,
        parentTitle: ch.parentId ? (byId.get(ch.parentId)?.title ?? ch.parentId) : '顶级章节',
        siblingIndex: 0,
        siblingCount: 1,
        prevSibling: null,
        nextSibling: null,
        childCount: directChildren.length,
        pointCount: pointsCountByChapter.value.get(ch.id) ?? 0,
      })
    }
  }

  return rows
})

function getDescendantChapterIds(rootId: string): Set<string> {
  const result = new Set<string>([rootId])
  const chapters = panelData.value?.chapters ?? []
  let added = true
  while (added) {
    added = false
    for (const ch of chapters) {
      if (ch.parentId && result.has(ch.parentId) && !result.has(ch.id)) {
        result.add(ch.id)
        added = true
      }
    }
  }
  return result
}

const availableParentChapters = computed<ChapterTreeRow[]>(() => {
  if (!editingChapterId.value) return chapterTreeRows.value
  const forbidden = getDescendantChapterIds(editingChapterId.value)
  return chapterTreeRows.value.filter((row) => !forbidden.has(row.chapter.id))
})

const filteredPoints = computed<LearningPoint[]>(() => {
  const list = panelData.value?.points ?? []
  return list.filter((pt) => {
    if (pointCoverageFilter.value === 'uncovered' && pt.covered) return false
    if (pointCoverageFilter.value === 'covered' && !pt.covered) return false
    if (pointChapterFilter.value !== 'all' && pt.chapterId !== pointChapterFilter.value) {
      return false
    }
    return true
  })
})

const selectedPointPassage = computed<SourcePassageItem | undefined>(() =>
  passageById.value.get(pointPassageInput.value),
)

const pointQuoteValidation = computed<{ valid: boolean; message: string }>(() => {
  const passage = selectedPointPassage.value
  const quote = pointQuoteInput.value
  if (!passage) {
    return { valid: false, message: props.passages.length === 0 ? '请先在工作台录入原文片段' : '请选择来源原文片段' }
  }
  if (!quote) {
    return { valid: false, message: '' }
  }
  if (!quote.trim()) {
    return { valid: false, message: '原文摘录不能为空白字符' }
  }
  if (!passage.content.includes(quote)) {
    return { valid: false, message: '摘录未逐字出现在所选原文片段中，无法保存' }
  }
  return { valid: true, message: '已逐字匹配所选原文片段' }
})

const coverageStats = computed(() => {
  const cov = panelData.value?.coverage ?? {
    total: 0,
    covered: 0,
    scanned: 0,
    passages: props.passages.length,
  }
  const uncoveredPoints = Math.max(0, cov.total - cov.covered)
  const unscannedPassages = Math.max(0, cov.passages - cov.scanned)
  const percent = cov.total > 0 ? Math.min(100, Math.round((cov.covered / cov.total) * 100)) : 0
  return {
    ...cov,
    uncoveredPoints,
    unscannedPassages,
    percent,
  }
})

const failedChecks = computed<LearningCheck[]>(() =>
  (panelData.value?.checks ?? []).filter((c) => !c.passed),
)

const passedChecksCount = computed<number>(() =>
  (panelData.value?.checks ?? []).filter((c) => c.passed).length,
)

const orphanChecks = computed<LearningCheck[]>(() => {
  const qIds = new Set(props.questions.map((q) => q.id))
  return (panelData.value?.checks ?? []).filter((c) => !qIds.has(c.questionId))
})

const activePassageCount = computed<number>(
  () => props.passages.filter((p) => !p.superseded).length,
)

const pendingQuestionCount = computed<number>(
  () => props.questions.filter((q) => q.status === 'pending_review').length,
)

const gapItems = computed<string[]>(() => {
  const data = panelData.value
  if (!data) return []
  const gaps: string[] = []
  if (coverageStats.value.unscannedPassages > 0) {
    gaps.push(`尚有 ${coverageStats.value.unscannedPassages} 条原文片段未扫描，建议执行全量本地扫描`)
  }
  if (coverageStats.value.uncoveredPoints > 0) {
    gaps.push(`尚有 ${coverageStats.value.uncoveredPoints} 个考点未被题目覆盖`)
  }
  if (data.conflicts.length > 0) {
    gaps.push(`存在 ${data.conflicts.length} 条未核查跨文档冲突，相关题目禁止发布`)
  }
  if (failedChecks.value.length > 0) {
    gaps.push(`存在 ${failedChecks.value.length} 道独立模型审核未通过题目，禁止发布`)
  }
  if (!data.modelHost) {
    gaps.push('生成模型接收方（modelHost）未配置，批量生成不可用')
  }
  if (!data.reviewHost) {
    gaps.push('独立审核模型接收方（reviewHost）未配置，批量审核不可用')
  }
  return gaps
})

// Compute per-question publish blockers from conflicts & failed checks and emit to parent
const questionBlockersMap = computed<Record<string, string[]>>(() => {
  const data = panelData.value
  if (!data) return {}
  const map: Record<string, string[]> = {}
  const addReason = (qid: string, reason: string) => {
    if (!map[qid]) map[qid] = []
    if (!map[qid].includes(reason)) {
      map[qid].push(reason)
    }
  }

  for (const chk of data.checks) {
    if (!chk.passed) {
      addReason(
        chk.questionId,
        chk.reason ? `独立审核未通过：${chk.reason}` : '独立模型审核未通过，禁止发布',
      )
    }
  }

  const conflictedPassages = new Map<string, string>()
  for (const c of data.conflicts) {
    const label = c.reason ? `存在未核查跨文档冲突：${c.reason}` : '存在未核查跨文档冲突，禁止发布'
    for (const refId of [c.leftId, c.rightId]) {
      if (!refId) continue
      if (passageById.value.has(refId)) {
        conflictedPassages.set(refId, label)
      }
      const linkedPoint = pointById.value.get(refId)
      if (linkedPoint?.passageId) {
        conflictedPassages.set(linkedPoint.passageId, label)
      }
    }
  }

  for (const q of props.questions) {
    const conflictReason = conflictedPassages.get(q.passageId)
    if (conflictReason) {
      addReason(q.id, conflictReason)
    }
  }

  return map
})

watch(
  questionBlockersMap,
  (nextMap) => {
    emit('blockers-changed', nextMap)
  },
  { immediate: true },
)

watch(
  () => props.passages,
  () => {
    if (panelData.value) {
      syncDefaultPointSelectors(panelData.value)
      void loadPanel()
    }
  },
)

// Highlight helpers (no v-html, pure Vue text nodes + <mark>)
function buildHighlight(
  text: string,
  quote: string,
  contextChars?: number,
): HighlightResult {
  if (!text) {
    return {
      matched: false,
      truncated: false,
      segments: quote ? [{ text: quote, highlight: true }] : [],
    }
  }
  if (!quote) {
    return {
      matched: false,
      truncated: false,
      segments: [{ text, highlight: false }],
    }
  }
  const idx = text.indexOf(quote)
  if (idx < 0) {
    return {
      matched: false,
      truncated: false,
      segments: [{ text, highlight: false }],
    }
  }

  const end = idx + quote.length
  let sliceStart = 0
  let sliceEnd = text.length
  let truncated = false
  if (typeof contextChars === 'number' && contextChars > 0) {
    sliceStart = Math.max(0, idx - contextChars)
    sliceEnd = Math.min(text.length, end + contextChars)
    truncated = sliceStart > 0 || sliceEnd < text.length
  }

  const segments: HighlightSegment[] = []
  const prefix = text.slice(sliceStart, idx)
  if (sliceStart > 0 || prefix) {
    segments.push({ text: `${sliceStart > 0 ? '…' : ''}${prefix}`, highlight: false })
  }
  segments.push({ text: quote, highlight: true })
  const suffix = text.slice(end, sliceEnd)
  if (suffix || sliceEnd < text.length) {
    segments.push({ text: `${suffix}${sliceEnd < text.length ? '…' : ''}`, highlight: false })
  }

  return { matched: true, truncated, segments }
}

function resolvePassageForRef(refId: string): SourcePassageItem | undefined {
  const direct = passageById.value.get(refId)
  if (direct) return direct
  const pt = pointById.value.get(refId)
  if (pt) return passageById.value.get(pt.passageId)
  return undefined
}

function getPointHighlight(point: LearningPoint): HighlightResult {
  const passage = passageById.value.get(point.passageId)
  if (!passage) {
    return buildHighlight('', point.quote)
  }
  const expanded = Boolean(expandedPointPassages.value[point.id])
  return buildHighlight(passage.content, point.quote, expanded ? undefined : 48)
}

function getConflictSideHighlight(refId: string, quote: string): HighlightResult {
  const passage = resolvePassageForRef(refId)
  if (!passage) {
    return buildHighlight('', quote)
  }
  return buildHighlight(passage.content, quote, 56)
}

function togglePointPassageExpand(pointId: string): void {
  expandedPointPassages.value = {
    ...expandedPointPassages.value,
    [pointId]: !expandedPointPassages.value[pointId],
  }
}

// Chapter actions
function startEditChapter(chapter: LearningChapter): void {
  editingChapterId.value = chapter.id
  chapterTitleInput.value = chapter.title
  chapterParentInput.value = chapter.parentId ?? ''
  chapterPositionInput.value = String(chapter.position)
}

function resetChapterForm(): void {
  editingChapterId.value = null
  chapterTitleInput.value = ''
  chapterParentInput.value = ''
  const topCount = (panelData.value?.chapters ?? []).filter((c) => c.parentId === null).length
  chapterPositionInput.value = String(topCount)
}

async function handleSaveChapter(): Promise<void> {
  if (actionBusy.value) return
  const title = chapterTitleInput.value.trim()
  if (!title) {
    panelError.value = '请输入章节标题'
    return
  }
  const posNum = Number(chapterPositionInput.value)
  if (!Number.isFinite(posNum)) {
    panelError.value = '章节排序位置必须为有效数字'
    return
  }

  const payload: Record<string, unknown> = {
    title,
    parentId: chapterParentInput.value ? chapterParentInput.value : null,
    position: Math.trunc(posNum),
  }
  if (editingChapterId.value) {
    payload.id = editingChapterId.value
  }

  actionBusy.value = true
  panelError.value = null
  panelNotice.value = null
  try {
    const res = await postAction('chapter', payload)
    if (res) {
      panelNotice.value = editingChapterId.value
        ? `已更新章节「${title}」`
        : `已新增章节「${title}」`
      resetChapterForm()
    }
  } catch (err: unknown) {
    handleFetchError(err, '保存章节失败')
  } finally {
    actionBusy.value = false
  }
}

async function handleMoveChapter(
  row: ChapterTreeRow,
  direction: 'up' | 'down',
): Promise<void> {
  if (actionBusy.value) return
  const targetSibling = direction === 'up' ? row.prevSibling : row.nextSibling
  if (!targetSibling) return

  const order = chapterTreeRows.value
    .filter(item => item.chapter.parentId === row.chapter.parentId)
    .map(item => item.chapter.id)
  const from = order.indexOf(row.chapter.id)
  const to = order.indexOf(targetSibling.id)
  if (from < 0 || to < 0) return
  order.splice(from, 1)
  order.splice(to, 0, row.chapter.id)

  actionBusy.value = true
  panelError.value = null
  panelNotice.value = null
  try {
    const res = await postAction('chapter', {
      id: row.chapter.id,
      title: row.chapter.title,
      parentId: row.chapter.parentId,
      position: to,
      order,
    })
    if (res) {
      panelNotice.value = `已调整章节「${row.chapter.title}」顺序`
    }
  } catch (err: unknown) {
    handleFetchError(err, '调整章节排序失败')
  } finally {
    actionBusy.value = false
  }
}

async function handleRemoveChapter(row: ChapterTreeRow): Promise<void> {
  if (actionBusy.value) return
  actionBusy.value = true
  panelError.value = null
  panelNotice.value = null
  try {
    const res = await postAction('remove-chapter', { id: row.chapter.id })
    if (res) {
      if (editingChapterId.value === row.chapter.id) {
        resetChapterForm()
      }
      panelNotice.value = `已删除空章节「${row.chapter.title}」`
    }
  } catch (err: unknown) {
    handleFetchError(err, '删除章节失败（仅空节点可删除）')
  } finally {
    actionBusy.value = false
  }
}

// Point actions
function startEditPoint(point: LearningPoint): void {
  editingPointId.value = point.id
  pointChapterInput.value = point.chapterId
  pointPassageInput.value = point.passageId
  pointTitleInput.value = point.title
  pointQuoteInput.value = point.quote
}

function resetPointForm(): void {
  editingPointId.value = null
  pointTitleInput.value = ''
  pointQuoteInput.value = ''
  if (panelData.value) {
    syncDefaultPointSelectors(panelData.value)
  }
}

function captureSelectedQuoteFromPassage(): void {
  const passage = selectedPointPassage.value
  const previewEl = pointPassagePreviewRef.value
  if (!passage || !previewEl) return
  const selection = window.getSelection?.()
  const selectedText = selection?.toString() ?? ''
  if (!selectedText.trim()) {
    panelError.value = '请先在下方原文预览框中用鼠标或长按选中一段文字'
    return
  }
  if (!passage.content.includes(selectedText)) {
    panelError.value = '当前选中文本未精确匹配所选原文片段，请重新选取'
    return
  }
  panelError.value = null
  pointQuoteInput.value = selectedText
}

async function handleSavePoint(): Promise<void> {
  if (actionBusy.value) return
  const title = pointTitleInput.value.trim()
  if (!pointChapterInput.value) {
    panelError.value = '请先创建并选择所属章节'
    return
  }
  if (!pointPassageInput.value) {
    panelError.value = '请选择来源原文片段'
    return
  }
  if (!title) {
    panelError.value = '请输入考点名称'
    return
  }
  if (!pointQuoteValidation.value.valid) {
    panelError.value = pointQuoteValidation.value.message || '摘录必须来自所选原文片段'
    return
  }

  const payload: Record<string, unknown> = {
    chapterId: pointChapterInput.value,
    passageId: pointPassageInput.value,
    title,
    quote: pointQuoteInput.value,
  }
  if (editingPointId.value) {
    payload.id = editingPointId.value
  }

  actionBusy.value = true
  panelError.value = null
  panelNotice.value = null
  try {
    const res = await postAction('point', payload)
    if (res) {
      panelNotice.value = editingPointId.value
        ? `已更新考点「${title}」`
        : `已新增考点「${title}」`
      resetPointForm()
    }
  } catch (err: unknown) {
    handleFetchError(err, '保存考点失败')
  } finally {
    actionBusy.value = false
  }
}

async function handleRemovePoint(point: LearningPoint): Promise<void> {
  if (actionBusy.value) return
  actionBusy.value = true
  panelError.value = null
  panelNotice.value = null
  try {
    const res = await postAction('remove-point', { id: point.id })
    if (res) {
      if (editingPointId.value === point.id) {
        resetPointForm()
      }
      panelNotice.value = `已删除考点「${point.title}」`
    }
  } catch (err: unknown) {
    handleFetchError(err, '删除考点失败')
  } finally {
    actionBusy.value = false
  }
}

// Scan & conflict resolution
async function handleScan(): Promise<void> {
  if (actionBusy.value) return
  actionBusy.value = true
  panelError.value = null
  panelNotice.value = null
  try {
    const res = await postAction('scan', {})
    if (res) {
      panelNotice.value = `全量本地扫描完成：识别 ${res.points.length} 个考点，发现 ${res.conflicts.length} 条跨文档冲突`
      emit('refresh')
    }
  } catch (err: unknown) {
    handleFetchError(err, '全量本地扫描失败')
  } finally {
    actionBusy.value = false
  }
}

async function handleResolveConflict(conflict: LearningConflict): Promise<void> {
  if (actionBusy.value) return
  actionBusy.value = true
  panelError.value = null
  panelNotice.value = null
  try {
    const res = await postAction('resolve', { id: conflict.id })
    if (res) {
      panelNotice.value = '已人工确认该冲突已核查（其他隔离状态保持不变）'
      emit('refresh')
    }
  } catch (err: unknown) {
    handleFetchError(err, '确认冲突核查失败')
  } finally {
    actionBusy.value = false
  }
}

// Batch jobs: start / cancel / retry (always confirm full project scope + host)
function buildDispatchConfirmMessage(
  kind: 'generate' | 'review',
  host: string,
  isRetry: boolean,
): string {
  const prefix = isRetry ? '重试全项目外发任务确认：' : '全项目外发任务确认：'
  if (kind === 'generate') {
    return `${prefix}将把当前项目全部有效原文片段（当前共 ${activePassageCount.value} 条）发送至 ${host} 执行批量生成。是否确认外发？`
  }
  return `${prefix}将把当前项目全部有效待审题（当前待审共 ${pendingQuestionCount.value} 道）、答案和关联原文片段发送至 ${host} 执行独立模型审核。是否确认外发？`
}

async function handleStartJob(kind: 'generate' | 'review'): Promise<void> {
  if (actionBusy.value || !panelData.value) return
  const host = kind === 'generate' ? panelData.value.modelHost : panelData.value.reviewHost
  if (!host) {
    panelError.value =
      kind === 'generate'
        ? '生成模型接收方（modelHost）未配置，无法启动全项目批量生成'
        : '独立审核模型接收方（reviewHost）未配置，无法启动全项目独立审核'
    return
  }

  let confirmed = false
  try {
    confirmed = window.confirm(buildDispatchConfirmMessage(kind, host, false))
  } catch {
    panelError.value = '无法打开外发确认对话框'
    return
  }
  if (!confirmed) return

  actionBusy.value = true
  panelError.value = null
  panelNotice.value = null
  try {
    const res = await postAction('start', { kind, confirmedHost: host })
    if (res) {
      panelNotice.value =
        kind === 'generate'
          ? `已启动全项目批量生成任务（接收方：${host}）`
          : `已启动全项目独立审核任务（接收方：${host}）`
    }
  } catch (err: unknown) {
    handleFetchError(
      err,
      kind === 'generate' ? '启动批量生成任务失败' : '启动独立审核任务失败',
    )
  } finally {
    actionBusy.value = false
  }
}

async function handleCancelJob(job: LearningJob): Promise<void> {
  if (actionBusy.value) return
  actionBusy.value = true
  panelError.value = null
  panelNotice.value = null
  try {
    const res = await postAction('cancel', { id: job.id })
    if (res) {
      panelNotice.value = `已请求取消任务（${JOB_KIND_LABELS[job.kind] ?? job.kind}）`
    }
  } catch (err: unknown) {
    handleFetchError(err, '取消任务失败')
  } finally {
    actionBusy.value = false
  }
}

async function handleRetryJob(job: LearningJob): Promise<void> {
  if (actionBusy.value || !panelData.value) return
  const kind: 'generate' | 'review' = job.kind === 'review' ? 'review' : 'generate'
  const host = kind === 'review' ? panelData.value.reviewHost : panelData.value.modelHost
  if (!host) {
    panelError.value =
      kind === 'review'
        ? '独立审核模型接收方（reviewHost）未配置，无法重试任务'
        : '生成模型接收方（modelHost）未配置，无法重试任务'
    return
  }

  let confirmed = false
  try {
    confirmed = window.confirm(buildDispatchConfirmMessage(kind, host, true))
  } catch {
    panelError.value = '无法打开重试确认对话框'
    return
  }
  if (!confirmed) return

  actionBusy.value = true
  panelError.value = null
  panelNotice.value = null
  try {
    const res = await postAction('retry', { id: job.id, confirmedHost: host })
    if (res) {
      panelNotice.value = `已重新提交任务（接收方：${host}）`
    }
  } catch (err: unknown) {
    handleFetchError(err, '重试任务失败')
  } finally {
    actionBusy.value = false
  }
}

// Question format action (also exposed for ReviewStudioView question cards)
async function formatQuestion(
  questionId: string,
  nextKind: QuestionKind,
): Promise<boolean> {
  if (actionBusy.value || formattingQuestionId.value) return false
  const target = props.questions.find((q) => q.id === questionId)
  if (target && target.status !== 'pending_review') {
    panelError.value = '仅待审核状态的题目可切换题型'
    return false
  }

  formattingQuestionId.value = questionId
  panelError.value = null
  panelNotice.value = null
  try {
    const res = await postAction('format', { id: questionId, kind: nextKind })
    if (res) {
      const meta = QUESTION_KIND_META[nextKind]
      panelNotice.value = `已切换题型为「${meta.label}」（${meta.desc}）`
      emit('refresh')
      return true
    }
    return false
  } catch (err: unknown) {
    handleFetchError(err, '切换题型失败')
    return false
  } finally {
    formattingQuestionId.value = null
  }
}

function handleQuestionKindSelect(question: StudioQuestion, event: Event): void {
  const select = event.target as HTMLSelectElement | null
  if (!select) return
  const nextKind = normalizeQuestionKind(select.value)
  const prevKind = normalizeQuestionKind(question.kind)
  if (nextKind === prevKind) return
  void formatQuestion(question.id, nextKind).then((ok) => {
    if (!ok && select) {
      select.value = prevKind
    }
  })
}

function jobProgressPercent(job: LearningJob): number {
  if (job.total <= 0) return job.status === 'completed' ? 100 : 0
  return Math.min(100, Math.max(0, Math.round((job.done / job.total) * 100)))
}

defineExpose({
  formatQuestion,
  reload: () => loadPanel(false),
})

onMounted(() => {
  void loadPanel(false)
})

onBeforeUnmount(() => {
  isUnmounted = true
  loadSeq += 1
  clearPollTimer()
  fetchController?.abort()
})
</script>

<template>
  <section class="card studio-card lp-root" aria-label="学习管理面板">
    <div class="section-header lp-header-row">
      <div class="lp-title-wrap">
        <h3 class="section-title">学习管理面板</h3>
        <span class="section-meta">章节 · 考点覆盖 · 冲突核查 · 批量任务 · 题型审核</span>
      </div>
      <div class="lp-header-actions">
        <button
          type="button"
          class="btn btn-primary btn-sm"
          :disabled="actionBusy || loading"
          @click="handleScan"
        >
          <Sparkles :size="14" />
          <span>全量扫描</span>
        </button>
        <button
          type="button"
          class="btn btn-ghost btn-sm"
          :disabled="actionBusy"
          @click="void loadPanel(false)"
        >
          <RefreshCw :size="14" :class="{ spin: loading || polling }" />
          <span>刷新</span>
        </button>
      </div>
    </div>

    <div v-if="panelNotice" class="inline-notice lp-banner" role="status">
      <span>{{ panelNotice }}</span>
      <button type="button" class="btn btn-ghost btn-sm" @click="panelNotice = null">
        关闭
      </button>
    </div>

    <div v-if="panelError" class="inline-error lp-banner" role="alert">
      <span>{{ panelError }}</span>
      <button type="button" class="btn btn-ghost btn-sm" @click="panelError = null">
        关闭
      </button>
    </div>

    <div v-if="loading && !panelData" class="lp-loading-box" role="status">
      <RefreshCw :size="18" class="spin" />
      <span>正在加载学习管理面板...</span>
    </div>

    <div v-else-if="!panelData" class="lp-empty-box">
      <p class="studio-location">暂未获取到学习管理数据。</p>
      <button type="button" class="btn btn-secondary btn-sm" @click="void loadPanel(false)">
        <RefreshCw :size="14" />
        <span>重试加载</span>
      </button>
    </div>

    <div v-else class="lp-body">
      <!-- 1. Coverage & Gaps Overview -->
      <div class="lp-block" aria-label="覆盖率与缺口概览">
        <div class="lp-block-head">
          <h4 class="lp-subtitle">考点覆盖与缺口</h4>
          <span
            class="pill"
            :class="
              coverageStats.total > 0 && coverageStats.uncoveredPoints === 0
                ? 'pill-green'
                : 'pill-amber'
            "
          >
            覆盖率 {{ coverageStats.percent }}%
          </span>
        </div>

        <div class="lp-metrics-grid">
          <div class="lp-metric">
            <span class="lp-metric-label">考点覆盖</span>
            <strong class="lp-metric-val">
              {{ coverageStats.covered }} / {{ coverageStats.total }}
            </strong>
          </div>
          <div class="lp-metric">
            <span class="lp-metric-label">未覆盖缺口</span>
            <strong
              class="lp-metric-val"
              :class="{ 'lp-text-warn': coverageStats.uncoveredPoints > 0 }"
            >
              {{ coverageStats.uncoveredPoints }}
            </strong>
          </div>
          <div class="lp-metric">
            <span class="lp-metric-label">片段扫描</span>
            <strong class="lp-metric-val">
              {{ coverageStats.scanned }} / {{ coverageStats.passages }}
            </strong>
          </div>
          <div class="lp-metric">
            <span class="lp-metric-label">未核查冲突</span>
            <strong
              class="lp-metric-val"
              :class="{ 'lp-text-danger': panelData.conflicts.length > 0 }"
            >
              {{ panelData.conflicts.length }}
            </strong>
          </div>
        </div>

        <div
          class="lp-progress-track"
          role="progressbar"
          :aria-valuenow="coverageStats.percent"
          aria-valuemin="0"
          aria-valuemax="100"
          aria-label="考点覆盖进度"
        >
          <div class="lp-progress-fill" :style="{ width: `${coverageStats.percent}%` }"></div>
        </div>

        <div v-if="gapItems.length > 0" class="studio-block-box lp-gap-box" role="status">
          <div class="lp-gap-title">
            <AlertTriangle :size="14" />
            <span>当前缺口与发布阻断提醒（{{ gapItems.length }}）</span>
          </div>
          <ul class="lp-gap-list">
            <li v-for="(gap, idx) in gapItems" :key="idx">{{ gap }}</li>
          </ul>
        </div>
        <div v-else class="lp-ok-box" role="status">
          <CheckCircle2 :size="14" />
          <span>考点覆盖完整、无未处理冲突与审核阻断。</span>
        </div>
      </div>

      <!-- 2. Chapters Management -->
      <div class="lp-block" aria-label="章节结构管理">
        <div class="lp-block-head">
          <h4 class="lp-subtitle">章节结构</h4>
          <span class="pill pill-muted">{{ panelData.chapters.length }} 章</span>
        </div>

        <form class="studio-form lp-form" @submit.prevent="handleSaveChapter">
          <div class="lp-inline-row">
            <input
              v-model="chapterTitleInput"
              type="text"
              class="answer-input lp-input"
              name="learningChapterTitle"
              placeholder="章节标题（新增或修改）"
              :disabled="actionBusy"
            />
            <select
              v-model="chapterParentInput"
              class="answer-input lp-input"
              aria-label="上级章节"
              :disabled="actionBusy"
            >
              <option value="">顶级章节（无上级）</option>
              <option
                v-for="row in availableParentChapters"
                :key="row.chapter.id"
                :value="row.chapter.id"
              >
                {{ '— '.repeat(Math.min(row.depth, 4)) }}{{ row.chapter.title }}
              </option>
            </select>
          </div>
          <div class="lp-inline-row lp-inline-compact">
            <label class="lp-pos-field">
              <span class="studio-location">排序号</span>
              <input
                v-model="chapterPositionInput"
                type="number"
                class="answer-input lp-pos-input"
                name="learningChapterPosition"
                :disabled="actionBusy"
              />
            </label>
            <div class="lp-btn-group">
              <button type="submit" class="btn btn-secondary btn-sm" :disabled="actionBusy">
                <FolderPlus :size="14" />
                <span>{{ editingChapterId ? '保存章节' : '新增章节' }}</span>
              </button>
              <button
                v-if="editingChapterId"
                type="button"
                class="btn btn-ghost btn-sm"
                :disabled="actionBusy"
                @click="resetChapterForm"
              >
                取消编辑
              </button>
            </div>
          </div>
        </form>

        <div v-if="chapterTreeRows.length === 0" class="studio-location lp-empty-hint">
          暂无章节，可手动新增或点击「全量扫描」自动归纳。
        </div>
        <div v-else class="lp-list">
          <article
            v-for="row in chapterTreeRows"
            :key="row.chapter.id"
            class="studio-item lp-chapter-item"
            :style="{ '--lp-depth': Math.min(row.depth, 4) }"
          >
            <div class="question-row-top">
              <div class="question-tags">
                <strong class="lp-item-title">{{ row.chapter.title }}</strong>
                <span class="pill pill-muted">序 {{ row.chapter.position }}</span>
                <span class="pill pill-muted">{{ row.pointCount }} 考点</span>
                <span v-if="row.childCount > 0" class="pill pill-muted">
                  {{ row.childCount }} 子章
                </span>
                <span
                  v-if="row.childCount === 0 && row.pointCount === 0"
                  class="pill pill-amber"
                >
                  空节点
                </span>
              </div>
              <span class="studio-location">上级：{{ row.parentTitle }}</span>
            </div>
            <div class="studio-action-bar">
              <button
                type="button"
                class="btn btn-ghost btn-sm"
                :disabled="actionBusy || !row.prevSibling"
                @click="handleMoveChapter(row, 'up')"
              >
                上移
              </button>
              <button
                type="button"
                class="btn btn-ghost btn-sm"
                :disabled="actionBusy || !row.nextSibling"
                @click="handleMoveChapter(row, 'down')"
              >
                下移
              </button>
              <button
                type="button"
                class="btn btn-secondary btn-sm"
                :disabled="actionBusy"
                @click="startEditChapter(row.chapter)"
              >
                编辑/移动
              </button>
              <button
                type="button"
                class="btn btn-ghost btn-sm"
                :disabled="actionBusy"
                :title="
                  row.childCount > 0 || row.pointCount > 0
                    ? '仅空节点可删除（当前含子章节或考点）'
                    : '删除空章节'
                "
                @click="handleRemoveChapter(row)"
              >
                <Trash2 :size="14" />
                <span>删除</span>
              </button>
            </div>
          </article>
        </div>
      </div>

      <!-- 3. Knowledge Points & Source Highlight -->
      <div class="lp-block" aria-label="考点列表与原文高亮">
        <div class="lp-block-head">
          <h4 class="lp-subtitle">考点与原文摘录</h4>
          <span class="pill pill-muted">
            {{ filteredPoints.length }} / {{ panelData.points.length }}
          </span>
        </div>

        <form class="studio-form lp-form" @submit.prevent="handleSavePoint">
          <div class="lp-inline-row">
            <select
              v-model="pointChapterInput"
              class="answer-input lp-input"
              aria-label="考点所属章节"
              :disabled="actionBusy || panelData.chapters.length === 0"
            >
              <option value="" disabled>
                {{ panelData.chapters.length === 0 ? '请先创建章节' : '选择所属章节' }}
              </option>
              <option
                v-for="row in chapterTreeRows"
                :key="row.chapter.id"
                :value="row.chapter.id"
              >
                {{ '— '.repeat(Math.min(row.depth, 4)) }}{{ row.chapter.title }}
              </option>
            </select>
            <select
              v-model="pointPassageInput"
              class="answer-input lp-input"
              aria-label="考点来源原文片段"
              :disabled="actionBusy || passages.length === 0"
            >
              <option value="" disabled>
                {{ passages.length === 0 ? '请先录入原文片段' : '选择来源原文片段' }}
              </option>
              <option v-for="p in passages" :key="p.id" :value="p.id">
                {{ p.chapterTitle }}{{ p.location ? ` · ${p.location}` : '' }} ·
                {{ p.content.slice(0, 22) }}
              </option>
            </select>
          </div>

          <input
            v-model="pointTitleInput"
            type="text"
            class="answer-input lp-input"
            name="learningPointTitle"
            placeholder="考点名称"
            :disabled="actionBusy"
          />

          <textarea
            v-model="pointQuoteInput"
            class="answer-input studio-textarea lp-input"
            name="learningPointQuote"
            rows="2"
            placeholder="原文摘录（必须逐字来自上方选定片段）"
            :disabled="actionBusy"
          />

          <div
            v-if="pointQuoteValidation.message"
            class="studio-verify-hint"
            :class="{ ok: pointQuoteValidation.valid, bad: !pointQuoteValidation.valid }"
          >
            {{ pointQuoteValidation.message }}
          </div>

          <div v-if="selectedPointPassage" class="lp-passage-preview-box">
            <div class="question-row-top">
              <span class="studio-location">
                所选原文预览（{{ selectedPointPassage.chapterTitle }}
                <template v-if="selectedPointPassage.location">
                  · {{ selectedPointPassage.location }}
                </template>
                ）
              </span>
              <button
                type="button"
                class="btn btn-ghost btn-sm"
                :disabled="actionBusy"
                @click="captureSelectedQuoteFromPassage"
              >
                填入划选文本
              </button>
            </div>
            <p ref="pointPassagePreviewRef" class="lp-source-preview">
              <template
                v-for="(seg, idx) in buildHighlight(
                  selectedPointPassage.content,
                  pointQuoteInput,
                ).segments"
                :key="idx"
              >
                <mark v-if="seg.highlight" class="studio-highlight lp-mark">{{ seg.text }}</mark>
                <span v-else>{{ seg.text }}</span>
              </template>
            </p>
          </div>

          <div class="lp-btn-group">
            <button
              type="submit"
              class="btn btn-secondary btn-sm"
              :disabled="
                actionBusy ||
                !pointChapterInput ||
                !pointPassageInput ||
                !pointTitleInput.trim() ||
                !pointQuoteValidation.valid
              "
            >
              <FilePlus2 :size="14" />
              <span>{{ editingPointId ? '保存考点' : '新增考点' }}</span>
            </button>
            <button
              v-if="editingPointId"
              type="button"
              class="btn btn-ghost btn-sm"
              :disabled="actionBusy"
              @click="resetPointForm"
            >
              取消编辑
            </button>
          </div>
        </form>

        <div class="lp-filter-bar">
          <div class="chip-scroll" role="group" aria-label="考点覆盖筛选">
            <button
              type="button"
              class="chip"
              :class="{ active: pointCoverageFilter === 'all' }"
              @click="pointCoverageFilter = 'all'"
            >
              全部 ({{ panelData.points.length }})
            </button>
            <button
              type="button"
              class="chip"
              :class="{ active: pointCoverageFilter === 'uncovered' }"
              @click="pointCoverageFilter = 'uncovered'"
            >
              未覆盖缺口 ({{ panelData.points.filter((p) => !p.covered).length }})
            </button>
            <button
              type="button"
              class="chip"
              :class="{ active: pointCoverageFilter === 'covered' }"
              @click="pointCoverageFilter = 'covered'"
            >
              已覆盖 ({{ panelData.points.filter((p) => p.covered).length }})
            </button>
          </div>
          <select
            v-if="panelData.chapters.length > 0"
            v-model="pointChapterFilter"
            class="answer-input lp-filter-select"
            aria-label="按章节筛选考点"
          >
            <option value="all">全部章节</option>
            <option
              v-for="row in chapterTreeRows"
              :key="row.chapter.id"
              :value="row.chapter.id"
            >
              {{ '— '.repeat(Math.min(row.depth, 4)) }}{{ row.chapter.title }}
            </option>
          </select>
        </div>

        <div v-if="filteredPoints.length === 0" class="studio-location lp-empty-hint">
          当前筛选下暂无考点。
        </div>
        <div v-else class="lp-list">
          <article v-for="pt in filteredPoints" :key="pt.id" class="studio-item">
            <div class="question-row-top">
              <div class="question-tags">
                <span class="pill pill-muted">
                  {{ chapterById.get(pt.chapterId)?.title ?? '未归属章节' }}
                </span>
                <span class="pill" :class="pt.covered ? 'pill-green' : 'pill-amber'">
                  {{ pt.covered ? '已覆盖' : '未覆盖缺口' }}
                </span>
                <span class="pill pill-muted">评分 {{ pt.score }}</span>
              </div>
              <div class="lp-btn-group">
                <button
                  type="button"
                  class="btn btn-ghost btn-sm"
                  :disabled="actionBusy"
                  @click="startEditPoint(pt)"
                >
                  编辑
                </button>
                <button
                  type="button"
                  class="btn btn-ghost btn-sm"
                  :aria-label="`删除考点 ${pt.title}`"
                  :disabled="actionBusy"
                  @click="handleRemovePoint(pt)"
                >
                  <Trash2 :size="14" />
                </button>
              </div>
            </div>

            <div class="studio-keypoint">{{ pt.title }}</div>
            <div v-if="pt.reason" class="studio-location">评分依据：{{ pt.reason }}</div>

            <div class="lp-highlight-box">
              <div class="question-row-top">
                <span class="studio-location">
                  原文高亮
                  <template v-if="passageById.get(pt.passageId)?.location">
                    · {{ passageById.get(pt.passageId)?.location }}
                  </template>
                </span>
                <button
                  v-if="
                    passageById.get(pt.passageId) &&
                    (getPointHighlight(pt).truncated || expandedPointPassages[pt.id])
                  "
                  type="button"
                  class="btn btn-ghost btn-sm"
                  @click="togglePointPassageExpand(pt.id)"
                >
                  {{ expandedPointPassages[pt.id] ? '收起全文' : '展开全文' }}
                </button>
              </div>
              <p class="lp-source-preview">
                <template
                  v-for="(seg, idx) in getPointHighlight(pt).segments"
                  :key="idx"
                >
                  <mark v-if="seg.highlight" class="studio-highlight lp-mark">{{ seg.text }}</mark>
                  <span v-else>{{ seg.text }}</span>
                </template>
              </p>
              <div
                v-if="passageById.get(pt.passageId) && !getPointHighlight(pt).matched"
                class="studio-location"
              >
                摘录：<mark class="studio-highlight lp-mark">{{ pt.quote }}</mark>
              </div>
            </div>
          </article>
        </div>
      </div>

      <!-- 4. Cross-Document Conflicts -->
      <div class="lp-block" aria-label="跨文档冲突核查">
        <div class="lp-block-head">
          <h4 class="lp-subtitle">跨文档冲突</h4>
          <span
            class="pill"
            :class="panelData.conflicts.length > 0 ? 'pill-red' : 'pill-green'"
          >
            {{ panelData.conflicts.length > 0 ? `${panelData.conflicts.length} 条待核查` : '无冲突' }}
          </span>
        </div>

        <div v-if="panelData.conflicts.length === 0" class="studio-location lp-empty-hint">
          暂无未处理跨文档冲突。
        </div>
        <div v-else class="lp-list">
          <div class="studio-block-box" role="alert">
            冲突期间关联题目禁止发布；人工确认单条冲突仅解除该冲突记录，不会取消其他隔离。
          </div>
          <article
            v-for="c in panelData.conflicts"
            :key="c.id"
            class="studio-item lp-conflict-item"
          >
            <div class="question-row-top">
              <span class="pill pill-red">冲突待核查</span>
              <button
                type="button"
                class="btn btn-secondary btn-sm"
                :disabled="actionBusy"
                @click="handleResolveConflict(c)"
              >
                <CheckCircle2 :size="14" />
                <span>确认已核查</span>
              </button>
            </div>
            <div class="studio-keypoint">{{ c.reason || '检测到跨文档内容冲突' }}</div>

            <div class="lp-conflict-grid">
              <div class="lp-conflict-side">
                <div class="studio-location">
                  左侧出处：{{ c.leftLocation || c.leftId }}
                </div>
                <p class="lp-source-preview">
                  <template
                    v-for="(seg, idx) in getConflictSideHighlight(c.leftId, c.leftQuote).segments"
                    :key="idx"
                  >
                    <mark v-if="seg.highlight" class="lp-mark-conflict">{{ seg.text }}</mark>
                    <span v-else>{{ seg.text }}</span>
                  </template>
                </p>
              </div>

              <div class="lp-conflict-side">
                <div class="studio-location">
                  右侧出处：{{ c.rightLocation || c.rightId }}
                </div>
                <p class="lp-source-preview">
                  <template
                    v-for="(seg, idx) in getConflictSideHighlight(c.rightId, c.rightQuote).segments"
                    :key="idx"
                  >
                    <mark v-if="seg.highlight" class="lp-mark-conflict">{{ seg.text }}</mark>
                    <span v-else>{{ seg.text }}</span>
                  </template>
                </p>
              </div>
            </div>
          </article>
        </div>
      </div>

      <!-- 5. Batch Model Jobs (Generate & Independent Review) -->
      <div class="lp-block" aria-label="批量生成与独立模型审核任务">
        <div class="lp-block-head">
          <h4 class="lp-subtitle">全项目批量任务</h4>
          <span
            class="pill"
            :class="hasRunningOrQueuedJobs ? 'pill-amber' : 'pill-muted'"
          >
            {{ hasRunningOrQueuedJobs ? `进行中 ${activeJobs.length}` : `共 ${panelData.jobs.length} 条` }}
          </span>
        </div>

        <div class="lp-hosts-grid">
          <div class="lp-host-card">
            <div class="question-row-top">
              <span class="studio-location">生成模型接收方（modelHost）</span>
              <span
                class="pill"
                :class="panelData.modelHost ? 'pill-green' : 'pill-red'"
              >
                {{ panelData.modelHost ? '已配置' : '未配置' }}
              </span>
            </div>
            <div class="lp-host-value">
              {{ panelData.modelHost || '服务端未配置生成模型 host，无法外发' }}
            </div>
            <button
              type="button"
              class="btn btn-primary btn-sm btn-block"
              :disabled="actionBusy || !panelData.modelHost"
              :title="
                panelData.modelHost
                  ? `向 ${panelData.modelHost} 外发全项目有效片段生成题目`
                  : 'modelHost 未配置'
              "
              @click="handleStartJob('generate')"
            >
              <Sparkles :size="14" />
              <span>全项目批量生成（{{ activePassageCount }} 片段）</span>
            </button>
          </div>

          <div class="lp-host-card">
            <div class="question-row-top">
              <span class="studio-location">独立审核接收方（reviewHost）</span>
              <span
                class="pill"
                :class="panelData.reviewHost ? 'pill-green' : 'pill-red'"
              >
                {{ panelData.reviewHost ? '已配置' : '未配置' }}
              </span>
            </div>
            <div class="lp-host-value">
              {{ panelData.reviewHost || '服务端未配置独立审核 host，无法外发' }}
            </div>
            <button
              type="button"
              class="btn btn-secondary btn-sm btn-block"
              :disabled="actionBusy || !panelData.reviewHost"
              :title="
                panelData.reviewHost
                  ? `向 ${panelData.reviewHost} 外发全项目待审题目独立审核`
                  : 'reviewHost 未配置'
              "
              @click="handleStartJob('review')"
            >
              <ShieldCheck :size="14" />
              <span>独立模型审核（{{ pendingQuestionCount }} 待审）</span>
            </button>
          </div>
        </div>

        <div class="studio-location">
          每次启动或重试均会弹窗确认全项目外发范围与目标接收方 host；独立审核结果仅作为发布门禁，人工审核流程始终保留。
        </div>

        <div v-if="polling" class="lp-polling-bar" role="status">
          <RefreshCw :size="13" class="spin" />
          <span>检测到进行中的任务，正在自动轮询状态...</span>
        </div>
        <div v-else-if="pollPausedByError" class="studio-block-box" role="alert">
          <span>状态轮询已暂停，请点击上方「刷新」恢复同步。</span>
        </div>

        <div v-if="panelData.jobs.length === 0" class="studio-location lp-empty-hint">
          暂无批量任务记录。
        </div>
        <div v-else class="lp-list">
          <article v-for="job in panelData.jobs" :key="job.id" class="studio-item">
            <div class="question-row-top">
              <div class="question-tags">
                <span class="pill pill-muted">
                  <History :size="12" />
                  {{ JOB_KIND_LABELS[job.kind] ?? job.kind }}
                </span>
                <span
                  class="pill"
                  :class="{
                    'pill-green': job.status === 'completed',
                    'pill-amber': job.status === 'queued' || job.status === 'running',
                    'pill-red': job.status === 'failed',
                    'pill-muted': job.status === 'cancelled',
                  }"
                >
                  {{ JOB_STATUS_LABELS[job.status] ?? job.status }}
                </span>
              </div>
              <span class="studio-location">
                进度 {{ job.done }} / {{ job.total }}
              </span>
            </div>

            <div class="lp-progress-track">
              <div
                class="lp-progress-fill"
                :class="{ 'lp-progress-danger': job.status === 'failed' }"
                :style="{ width: `${jobProgressPercent(job)}%` }"
              ></div>
            </div>

            <div class="studio-counts-row">
              <span class="pill pill-muted">产出 {{ job.created }}</span>
              <span class="pill" :class="job.failed > 0 ? 'pill-red' : 'pill-muted'">
                失败 {{ job.failed }}
              </span>
            </div>

            <div v-if="job.message" class="studio-location">{{ job.message }}</div>

            <div class="studio-action-bar">
              <button
                v-if="job.status === 'queued' || job.status === 'running'"
                type="button"
                class="btn btn-secondary btn-sm"
                :disabled="actionBusy"
                @click="handleCancelJob(job)"
              >
                <XCircle :size="14" />
                <span>取消任务</span>
              </button>
              <button
                v-if="job.status === 'failed' || job.status === 'cancelled'"
                type="button"
                class="btn btn-primary btn-sm"
                :disabled="
                  actionBusy ||
                  (job.kind === 'review' ? !panelData.reviewHost : !panelData.modelHost)
                "
                @click="handleRetryJob(job)"
              >
                <RefreshCw :size="14" />
                <span>重试（重新确认）</span>
              </button>
            </div>
          </article>
        </div>
      </div>

      <!-- 6. Independent Review Checks & Per-Question Format -->
      <div class="lp-block" aria-label="独立审核结果与题型设置">
        <div class="lp-block-head">
          <h4 class="lp-subtitle">题型设置与独立模型审核</h4>
          <div class="question-tags">
            <span class="pill pill-green">通过 {{ passedChecksCount }}</span>
            <span
              class="pill"
              :class="failedChecks.length > 0 ? 'pill-red' : 'pill-muted'"
            >
              失败 {{ failedChecks.length }}
            </span>
          </div>
        </div>

        <div class="lp-kind-legend">
          <span
            v-for="k in QUESTION_KIND_LIST"
            :key="k"
            class="lp-kind-chip"
          >
            <strong>{{ QUESTION_KIND_META[k].label }}</strong>：{{ QUESTION_KIND_META[k].desc }}
          </span>
        </div>

        <div v-if="questions.length === 0 && orphanChecks.length === 0" class="studio-location lp-empty-hint">
          当前项目暂无题目，生成或录入题目后可在此切换题型并查看独立审核结论。
        </div>
        <div v-else class="lp-list">
          <article v-for="q in questions" :key="q.id" class="studio-item">
            <div class="question-row-top">
              <div class="question-tags">
                <span class="pill pill-muted">{{ q.chapterTitle }}</span>
                <span
                  class="pill"
                  :class="{
                    'pill-green': q.status === 'approved',
                    'pill-amber': q.status === 'pending_review',
                    'pill-red': q.status === 'suspended' || q.status === 'rejected',
                    'pill-muted': q.status === 'draft',
                  }"
                >
                  {{ QUESTION_STATUS_LABELS[q.status] ?? q.status }}
                </span>
                <span class="pill pill-muted">
                  {{ QUESTION_KIND_META[normalizeQuestionKind(q.kind)].label }}
                </span>
              </div>
              <span
                v-if="checkByQuestionId.get(q.id)"
                class="pill"
                :class="checkByQuestionId.get(q.id)?.passed ? 'pill-green' : 'pill-red'"
              >
                {{ checkByQuestionId.get(q.id)?.passed ? '独立审核通过' : '独立审核失败' }}
              </span>
              <span v-else class="pill pill-muted">未独立审核</span>
            </div>

            <div class="studio-keypoint">{{ q.keypointTitle }}</div>
            <p class="studio-preview lp-source-preview">
              <span>{{ q.before }}</span>
              <mark class="studio-highlight lp-mark">{{ q.answer }}</mark>
              <span>{{ q.after }}</span>
            </p>

            <div class="lp-format-row">
              <label class="lp-format-label" :for="`lp-kind-${q.id}`">题型</label>
              <select
                :id="`lp-kind-${q.id}`"
                class="answer-input lp-format-select"
                :value="normalizeQuestionKind(q.kind)"
                :disabled="
                  actionBusy ||
                  formattingQuestionId === q.id ||
                  q.status !== 'pending_review'
                "
                :aria-label="`设置题目 ${q.keypointTitle} 的题型`"
                @change="handleQuestionKindSelect(q, $event)"
              >
                <option v-for="k in QUESTION_KIND_LIST" :key="k" :value="k">
                  {{ QUESTION_KIND_META[k].label }} · {{ QUESTION_KIND_META[k].desc }}
                </option>
              </select>
              <span v-if="q.status !== 'pending_review'" class="studio-location">
                仅待审可切换
              </span>
              <span v-else-if="formattingQuestionId === q.id" class="studio-location">
                切换中...
              </span>
            </div>

            <div
              v-if="checkByQuestionId.get(q.id) && !checkByQuestionId.get(q.id)?.passed"
              class="studio-block-box"
              role="alert"
            >
              <PauseCircle :size="13" style="vertical-align: -2px; margin-right: 4px" />
              独立审核未通过（禁止发布）：{{ checkByQuestionId.get(q.id)?.reason || '未满足核验条件' }}
            </div>
            <div
              v-else-if="checkByQuestionId.get(q.id)?.reason"
              class="studio-location"
            >
              审核说明：{{ checkByQuestionId.get(q.id)?.reason }}
            </div>
          </article>

          <article
            v-for="chk in orphanChecks"
            :key="chk.questionId"
            class="studio-item"
          >
            <div class="question-row-top">
              <span class="studio-location">题目 ID：{{ chk.questionId }}</span>
              <span class="pill" :class="chk.passed ? 'pill-green' : 'pill-red'">
                {{ chk.passed ? '独立审核通过' : '独立审核失败' }}
              </span>
            </div>
            <div v-if="chk.reason" class="studio-location">{{ chk.reason }}</div>
          </article>
        </div>
      </div>
    </div>
  </section>
</template>

<style scoped>
.lp-root,
.lp-root * {
  box-sizing: border-box;
  min-width: 0;
}

.lp-root {
  max-width: 100%;
  overflow-wrap: anywhere;
  word-break: break-word;
}

.lp-header-row {
  flex-wrap: wrap;
  gap: 8px;
}

.lp-title-wrap {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.lp-header-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  align-items: center;
}

.lp-banner {
  margin-bottom: 10px;
}

.lp-loading-box,
.lp-empty-box {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  padding: 12px 0;
}

.lp-body {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.lp-block {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding-top: 12px;
  border-top: 1px solid rgba(148, 163, 184, 0.25);
}

.lp-block:first-child {
  padding-top: 0;
  border-top: none;
}

.lp-block-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.lp-subtitle {
  margin: 0;
  font-size: 14px;
  font-weight: 600;
}

.lp-metrics-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(116px, 1fr));
  gap: 8px;
}

.lp-metric {
  padding: 8px 10px;
  border-radius: 8px;
  border: 1px solid rgba(148, 163, 184, 0.28);
  background: rgba(148, 163, 184, 0.06);
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.lp-metric-label {
  font-size: 12px;
  opacity: 0.78;
}

.lp-metric-val {
  font-size: 15px;
  font-weight: 700;
}

.lp-text-warn {
  color: #b45309;
}

.lp-text-danger {
  color: #b91c1c;
}

.lp-progress-track {
  width: 100%;
  height: 6px;
  border-radius: 999px;
  background: rgba(148, 163, 184, 0.25);
  overflow: hidden;
}

.lp-progress-fill {
  height: 100%;
  border-radius: 999px;
  background: #16a34a;
  transition: width 0.2s ease;
}

.lp-progress-danger {
  background: #dc2626;
}

.lp-gap-box {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.lp-gap-title {
  display: flex;
  align-items: center;
  gap: 6px;
  font-weight: 600;
}

.lp-gap-list {
  margin: 0;
  padding-left: 18px;
  display: flex;
  flex-direction: column;
  gap: 3px;
}

.lp-ok-box {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 8px 10px;
  border-radius: 8px;
  font-size: 13px;
  background: rgba(22, 163, 74, 0.1);
  color: #15803d;
}

.lp-form {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.lp-inline-row {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.lp-inline-compact {
  align-items: center;
  justify-content: space-between;
}

.lp-input {
  flex: 1 1 140px;
  width: 100%;
  max-width: 100%;
}

.lp-pos-field {
  display: flex;
  align-items: center;
  gap: 6px;
}

.lp-pos-input {
  width: 84px;
}

.lp-btn-group {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  align-items: center;
}

.lp-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.lp-chapter-item {
  margin-left: calc(var(--lp-depth, 0) * 14px);
}

.lp-item-title {
  font-size: 14px;
}

.lp-empty-hint {
  padding: 4px 0;
}

.lp-passage-preview-box,
.lp-highlight-box {
  padding: 8px 10px;
  border-radius: 8px;
  border: 1px solid rgba(148, 163, 184, 0.28);
  background: rgba(148, 163, 184, 0.06);
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.lp-source-preview {
  margin: 0;
  font-size: 13px;
  line-height: 1.6;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  word-break: break-word;
}

.lp-mark {
  padding: 0 2px;
  border-radius: 3px;
}

.lp-mark-conflict {
  background: rgba(239, 68, 68, 0.22);
  color: inherit;
  padding: 0 2px;
  border-radius: 3px;
  font-weight: 600;
}

.lp-filter-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.lp-filter-select {
  flex: 1 1 150px;
  max-width: 100%;
}

.lp-conflict-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
  gap: 8px;
}

.lp-conflict-side {
  padding: 8px;
  border-radius: 8px;
  border: 1px solid rgba(239, 68, 68, 0.25);
  background: rgba(239, 68, 68, 0.04);
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.lp-hosts-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
  gap: 8px;
}

.lp-host-card {
  padding: 10px;
  border-radius: 8px;
  border: 1px solid rgba(148, 163, 184, 0.3);
  background: rgba(148, 163, 184, 0.05);
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.lp-host-value {
  font-size: 12px;
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  overflow-wrap: anywhere;
  word-break: break-word;
}

.lp-polling-bar {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  opacity: 0.85;
}

.lp-kind-legend {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.lp-kind-chip {
  font-size: 12px;
  padding: 3px 8px;
  border-radius: 6px;
  background: rgba(148, 163, 184, 0.12);
}

.lp-format-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.lp-format-label {
  font-size: 12px;
  font-weight: 600;
}

.lp-format-select {
  flex: 1 1 180px;
  max-width: 100%;
}

@media (max-width: 400px) {
  .lp-metrics-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .lp-chapter-item {
    margin-left: calc(var(--lp-depth, 0) * 8px);
  }

  .lp-conflict-grid,
  .lp-hosts-grid {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
