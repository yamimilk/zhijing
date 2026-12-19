<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import type { ProjectDetail, QuestionItem, QuestionKind } from '../types'

type ExamMode = 'exam' | 'custom'
type SelectableKind = Exclude<QuestionKind, 'card'>
type SaveState = 'idle' | 'dirty' | 'saving' | 'saved' | 'error'

interface SessionData {
  id: string
  mode: ExamMode
  questions: QuestionItem[]
  answers: Record<string, string>
  deadline: string | null
  serverNow: string
}

interface SessionResponse {
  session: SessionData | null
}

interface SubmitResultItem {
  id: string
  answer: string
  correct: boolean
  source: string
  location: string
  submitted: string
}

interface SubmitResponse {
  total: number
  correct: number
  expired: boolean
  results: SubmitResultItem[]
}

interface LocalDraftRecord {
  sessionId: string
  answers: Record<string, string>
}

const props = defineProps<{
  project: ProjectDetail
}>()

const emit = defineEmits<{
  (e: 'refresh'): void
}>()

const KIND_META: Array<{ value: SelectableKind; label: string }> = [
  { value: 'single', label: '单选' },
  { value: 'multi', label: '多选' },
  { value: 'judge', label: '判断' },
  { value: 'cloze', label: '填空' },
  { value: 'short', label: '简答' },
]

const KIND_LABELS: Record<QuestionKind, string> = {
  single: '单选',
  multi: '多选',
  judge: '判断',
  cloze: '填空',
  short: '简答',
  card: '卡片',
}

const COUNT_PRESETS = [10, 20, 30, 50]
const MINUTE_PRESETS = [15, 30, 45, 60]

// Setup form state
const mode = ref<ExamMode>('exam')
const count = ref<number>(20)
const minutes = ref<number>(30)
const selectedChapterIds = ref<string[]>([])
const selectedKinds = ref<SelectableKind[]>([])
const showAllChapters = ref(false)

// Active session state
const loadingCurrent = ref(false)
const creatingSession = ref(false)
const submitting = ref(false)
const errorMessage = ref('')
const noticeMessage = ref('')

const session = ref<SessionData | null>(null)
const sessionProjectId = ref('')
const answers = ref<Record<string, string>>({})
const currentIndex = ref(0)
const showSheet = ref(false)
const showSubmitConfirm = ref(false)
const expiredLocked = ref(false)

// Timer / clock sync state
const serverOffsetMs = ref(0)
const remainingMs = ref<number | null>(null)
let countdownTimer: number | null = null
let autoSubmitTriggered = false

// Sequential draft save state
const draftVersion = ref(0)
const savedVersion = ref(0)
const saveState = ref<SaveState>('idle')
const saveError = ref('')
let debounceTimer: number | null = null
let activeSavePromise: Promise<boolean> | null = null
let preferKeepalive = false

// Result state
const submitResult = ref<SubmitResponse | null>(null)
const reviewedQuestions = ref<QuestionItem[]>([])
const reviewedMode = ref<ExamMode>('exam')
const resultFilter = ref<'all' | 'wrong'>('all')

// Guard against stale async responses across project switches
let requestSeq = 0

const chapterTitleMap = computed(() => {
  const map = new Map<string, string>()
  for (const ch of props.project.chapters) {
    map.set(ch.id, ch.title)
  }
  return map
})

const nonCardQuestions = computed(() =>
  props.project.questions.filter((q) => q.kind !== 'card'),
)

const kindCounts = computed(() => {
  const counts: Record<SelectableKind, number> = {
    single: 0,
    multi: 0,
    judge: 0,
    cloze: 0,
    short: 0,
  }
  for (const q of nonCardQuestions.value) {
    const k = normalizeKind(q.kind)
    counts[k] += 1
  }
  return counts
})

const filteredAvailableCount = computed(() => {
  const chSet = selectedChapterIds.value.length > 0 ? new Set(selectedChapterIds.value) : null
  const kSet = selectedKinds.value.length > 0 ? new Set(selectedKinds.value) : null
  let total = 0
  for (const q of nonCardQuestions.value) {
    if (chSet && !chSet.has(q.chapterId)) continue
    const k = normalizeKind(q.kind)
    if (kSet && !kSet.has(k)) continue
    total += 1
  }
  return total
})

const visibleChapters = computed(() => {
  if (showAllChapters.value || props.project.chapters.length <= 6) {
    return props.project.chapters
  }
  return props.project.chapters.slice(0, 6)
})

const currentQuestion = computed<QuestionItem | null>(() => {
  if (!session.value || session.value.questions.length === 0) return null
  return session.value.questions[currentIndex.value] ?? null
})

const currentKind = computed<SelectableKind>(() =>
  normalizeKind(currentQuestion.value?.kind),
)

const answeredCount = computed(() => {
  if (!session.value) return 0
  let n = 0
  for (const q of session.value.questions) {
    if (isQuestionAnswered(q, answers.value[q.id])) n += 1
  }
  return n
})

const unansweredCount = computed(() => {
  if (!session.value) return 0
  return Math.max(0, session.value.questions.length - answeredCount.value)
})

const formattedCountdown = computed(() => {
  if (remainingMs.value === null) return ''
  const totalSec = Math.max(0, Math.ceil(remainingMs.value / 1000))
  const h = Math.floor(totalSec / 3600)
  const m = Math.floor((totalSec % 3600) / 60)
  const s = totalSec % 60
  const pad = (v: number) => String(v).padStart(2, '0')
  return h > 0 ? `${pad(h)}:${pad(m)}:${pad(s)}` : `${pad(m)}:${pad(s)}`
})

const countdownLevel = computed<'normal' | 'warn' | 'danger'>(() => {
  if (remainingMs.value === null) return 'normal'
  if (remainingMs.value <= 60_000) return 'danger'
  if (remainingMs.value <= 5 * 60_000) return 'warn'
  return 'normal'
})

const saveStatusText = computed(() => {
  switch (saveState.value) {
    case 'saving':
      return '保存中…'
    case 'saved':
      return '已保存'
    case 'dirty':
      return '待保存'
    case 'error':
      return '保存失败'
    default:
      return ''
  }
})

const reviewedQuestionMap = computed(() => {
  const map = new Map<string, QuestionItem>()
  for (const q of reviewedQuestions.value) {
    map.set(q.id, q)
  }
  return map
})

const accuracyPercent = computed(() => {
  if (!submitResult.value || submitResult.value.total <= 0) return 0
  return Math.round((submitResult.value.correct / submitResult.value.total) * 100)
})

const wrongCount = computed(() => {
  if (!submitResult.value) return 0
  return Math.max(0, submitResult.value.total - submitResult.value.correct)
})

const filteredResults = computed(() => {
  if (!submitResult.value) return []
  const items = submitResult.value.results.map((item, idx) => ({
    item,
    order: idx + 1,
    question: reviewedQuestionMap.value.get(item.id) ?? null,
  }))
  if (resultFilter.value === 'wrong') {
    return items.filter((entry) => !entry.item.correct)
  }
  return items
})

function normalizeKind(kind?: QuestionKind): SelectableKind {
  if (!kind || kind === 'card') return 'cloze'
  return kind
}

function getKindLabel(kind?: QuestionKind): string {
  return KIND_LABELS[kind ?? 'cloze'] ?? '填空'
}

function getChapterTitle(chapterId: string): string {
  return chapterTitleMap.value.get(chapterId) ?? ''
}

function parseMultiValue(raw: string | undefined): string[] {
  if (!raw) return []
  try {
    const parsed: unknown = JSON.parse(raw)
    if (Array.isArray(parsed)) {
      return parsed.filter((x): x is string => typeof x === 'string' && x.length > 0)
    }
  } catch {
    // Fallback if server/legacy returned plain string
  }
  return raw.trim() ? [raw] : []
}

function isQuestionAnswered(q: QuestionItem, raw: string | undefined): boolean {
  if (!raw) return false
  const k = normalizeKind(q.kind)
  if (k === 'multi') {
    return parseMultiValue(raw).length > 0
  }
  return raw.trim().length > 0
}

function formatAnswerDisplay(raw: string | undefined, kind?: QuestionKind): string {
  if (!raw || !raw.trim()) return '未作答'
  const trimmed = raw.trim()
  if (kind === 'multi' || (trimmed.startsWith('[') && trimmed.endsWith(']'))) {
    try {
      const parsed: unknown = JSON.parse(trimmed)
      if (Array.isArray(parsed)) {
        const list = parsed.map((x) => String(x)).filter((x) => x.length > 0)
        return list.length > 0 ? list.join('、') : '未作答'
      }
    } catch {
      // Fall through to raw string
    }
  }
  return raw
}

function optionLetter(index: number): string {
  return String.fromCharCode(65 + index)
}

function hasExplicitPrefix(opt: string): boolean {
  return /^[A-Za-z][.、:：\s]/.test(opt.trim())
}

function clampInt(val: number, min: number, max: number, fallback: number): number {
  if (!Number.isFinite(val)) return fallback
  return Math.min(max, Math.max(min, Math.round(val)))
}

function draftStorageKey(pid: string): string {
  return `zh_exam_draft:${pid}`
}

function writeLocalDraft(pid: string, sid: string, data: Record<string, string>): void {
  try {
    const payload: LocalDraftRecord = { sessionId: sid, answers: { ...data } }
    window.sessionStorage.setItem(draftStorageKey(pid), JSON.stringify(payload))
  } catch {
    // Ignore storage quota or private mode errors
  }
}

function readLocalDraft(pid: string, sid: string): Record<string, string> | null {
  try {
    const raw = window.sessionStorage.getItem(draftStorageKey(pid))
    if (!raw) return null
    const parsed = JSON.parse(raw) as Partial<LocalDraftRecord>
    if (parsed.sessionId === sid && parsed.answers && typeof parsed.answers === 'object') {
      const clean: Record<string, string> = {}
      for (const [k, v] of Object.entries(parsed.answers)) {
        if (typeof v === 'string') clean[k] = v
      }
      return clean
    }
  } catch {
    // Ignore malformed sessionStorage
  }
  return null
}

function clearLocalDraft(pid: string): void {
  try {
    window.sessionStorage.removeItem(draftStorageKey(pid))
  } catch {
    // Ignore
  }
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
    // Ignore JSON parse errors
  }
  return `${fallback}（HTTP ${res.status}）`
}

function stopCountdown(): void {
  if (countdownTimer !== null) {
    window.clearInterval(countdownTimer)
    countdownTimer = null
  }
}

function clearDebounce(): void {
  if (debounceTimer !== null) {
    window.clearTimeout(debounceTimer)
    debounceTimer = null
  }
}

function getDeadlineMs(): number | null {
  if (!session.value?.deadline) return null
  const ms = Date.parse(session.value.deadline)
  return Number.isNaN(ms) ? null : ms
}

function computeRemainingMs(): number | null {
  const deadlineMs = getDeadlineMs()
  if (deadlineMs === null) return null
  return deadlineMs - (Date.now() + serverOffsetMs.value)
}

function isDeadlinePassed(): boolean {
  const rem = computeRemainingMs()
  return rem !== null && rem <= 0
}

function updateCountdownTick(): void {
  const rem = computeRemainingMs()
  remainingMs.value = rem
  if (rem !== null && rem <= 0) {
    expiredLocked.value = true
    stopCountdown()
    if (!autoSubmitTriggered && session.value && !submitResult.value) {
      autoSubmitTriggered = true
      void submitSession(true)
    }
  }
}

function startCountdown(): void {
  stopCountdown()
  if (!session.value?.deadline) {
    remainingMs.value = null
    return
  }
  updateCountdownTick()
  if (!expiredLocked.value) {
    countdownTimer = window.setInterval(updateCountdownTick, 500)
  }
}

function applySession(pid: string, data: SessionData, requestedCount?: number): void {
  clearDebounce()
  stopCountdown()

  const serverNowMs = Date.parse(data.serverNow)
  serverOffsetMs.value = Number.isNaN(serverNowMs) ? 0 : serverNowMs - Date.now()

  const baseAnswers: Record<string, string> = {}
  if (data.answers && typeof data.answers === 'object') {
    for (const [k, v] of Object.entries(data.answers)) {
      if (typeof v === 'string') baseAnswers[k] = v
    }
  }

  // Recover any locally persisted unsaved answers from an abrupt tab close/reload
  const localDraft = readLocalDraft(pid, data.id)
  let hasRecoveredLocal = false
  if (localDraft) {
    for (const [k, v] of Object.entries(localDraft)) {
      if (baseAnswers[k] !== v) {
        baseAnswers[k] = v
        hasRecoveredLocal = true
      }
    }
  }

  sessionProjectId.value = pid
  session.value = data
  answers.value = baseAnswers
  currentIndex.value = 0
  showSheet.value = false
  showSubmitConfirm.value = false
  submitResult.value = null
  expiredLocked.value = false
  autoSubmitTriggered = false
  errorMessage.value = ''
  saveError.value = ''

  if (typeof requestedCount === 'number' && data.questions.length < requestedCount) {
    noticeMessage.value = `可用题目不足，已按实际 ${data.questions.length} 题组卷`
  } else if (hasRecoveredLocal) {
    noticeMessage.value = '已恢复上次未同步的本地作答，正在保存…'
  } else {
    noticeMessage.value = ''
  }

  if (hasRecoveredLocal) {
    draftVersion.value += 1
    saveState.value = 'dirty'
  } else {
    savedVersion.value = draftVersion.value
    saveState.value = 'saved'
  }

  startCountdown()

  if (hasRecoveredLocal && !expiredLocked.value) {
    void flushDraft(false)
  }
}

async function loadCurrentSession(): Promise<void> {
  const seq = ++requestSeq
  const pid = props.project.id
  loadingCurrent.value = true
  errorMessage.value = ''
  try {
    const res = await fetch(`/api/projects/${encodeURIComponent(pid)}/sessions/current`, {
      method: 'GET',
      credentials: 'same-origin',
    })
    if (seq !== requestSeq) return
    if (!res.ok) {
      errorMessage.value = await extractError(res, '获取当前考试会话失败')
      return
    }
    const data = (await res.json()) as SessionResponse
    if (seq !== requestSeq) return
    if (data.session) {
      applySession(pid, data.session)
    } else {
      clearLocalDraft(pid)
      sessionProjectId.value = ''
      session.value = null
      remainingMs.value = null
    }
  } catch {
    if (seq !== requestSeq) return
    errorMessage.value = '网络连接失败，无法检查未完成的考试'
  } finally {
    if (seq === requestSeq) {
      loadingCurrent.value = false
    }
  }
}

async function startSession(): Promise<void> {
  if (creatingSession.value) return
  const pid = props.project.id
  const validCount = clampInt(count.value, 1, 100, 20)
  const validMinutes = clampInt(minutes.value, 1, 180, 30)
  count.value = validCount
  minutes.value = validMinutes

  const seq = ++requestSeq
  creatingSession.value = true
  errorMessage.value = ''
  noticeMessage.value = ''

  try {
    const res = await fetch(`/api/projects/${encodeURIComponent(pid)}/sessions`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      credentials: 'same-origin',
      body: JSON.stringify({
        mode: mode.value,
        count: validCount,
        chapterIds: [...selectedChapterIds.value],
        kinds: [...selectedKinds.value],
        minutes: validMinutes,
      }),
    })
    if (seq !== requestSeq) return
    if (!res.ok) {
      errorMessage.value = await extractError(res, '组卷失败')
      return
    }
    const data = (await res.json()) as SessionResponse
    if (seq !== requestSeq) return
    if (!data.session || data.session.questions.length === 0) {
      errorMessage.value = '当前筛选条件下没有可用题目，请调整章节或题型'
      return
    }
    clearLocalDraft(pid)
    applySession(pid, data.session, validCount)
  } catch {
    if (seq !== requestSeq) return
    errorMessage.value = '网络连接失败，无法开始组卷'
  } finally {
    if (seq === requestSeq) {
      creatingSession.value = false
    }
  }
}

function flushDraft(keepalive = false): Promise<boolean> {
  clearDebounce()
  if (keepalive) {
    preferKeepalive = true
  }
  if (activeSavePromise) {
    return activeSavePromise
  }
  const activeSession = session.value
  const pid = sessionProjectId.value || props.project.id
  if (!activeSession || submitResult.value || submitting.value) {
    preferKeepalive = false
    return Promise.resolve(true)
  }
  if (savedVersion.value >= draftVersion.value) {
    preferKeepalive = false
    return Promise.resolve(true)
  }
  if (isDeadlinePassed()) {
    preferKeepalive = false
    return Promise.resolve(false)
  }

  const sid = activeSession.id

  const run = async (): Promise<boolean> => {
    saveState.value = 'saving'
    saveError.value = ''
    try {
      while (
        savedVersion.value < draftVersion.value &&
        session.value?.id === sid &&
        !submitResult.value &&
        !isDeadlinePassed()
      ) {
        const targetVersion = draftVersion.value
        const snapshot: Record<string, string> = { ...answers.value }
        const body = JSON.stringify({ answers: snapshot })
        const useKeepalive = preferKeepalive && body.length < 60_000
        const res = await fetch(
          `/api/projects/${encodeURIComponent(pid)}/sessions/${encodeURIComponent(sid)}`,
          {
            method: 'PUT',
            headers: { 'Content-Type': 'application/json' },
            credentials: 'same-origin',
            keepalive: useKeepalive,
            body,
          },
        )
        if (!res.ok) {
          saveState.value = 'error'
          saveError.value = await extractError(res, '保存草稿失败')
          return false
        }
        if (session.value?.id !== sid) {
          return true
        }
        savedVersion.value = Math.max(savedVersion.value, targetVersion)
        if (savedVersion.value >= draftVersion.value) {
          clearLocalDraft(pid)
        }
      }
      if (session.value?.id === sid) {
        saveState.value = savedVersion.value >= draftVersion.value ? 'saved' : 'dirty'
        if (saveState.value === 'saved' && noticeMessage.value.includes('本地作答')) {
          noticeMessage.value = ''
        }
      }
      return true
    } catch {
      if (session.value?.id === sid) {
        saveState.value = 'error'
        saveError.value = '网络异常，草稿暂存在本机，请稍后重试'
      }
      return false
    } finally {
      preferKeepalive = false
      activeSavePromise = null
    }
  }

  activeSavePromise = run()
  return activeSavePromise
}

function recordAnswer(questionId: string, value: string, delayMs: number): void {
  if (!session.value || expiredLocked.value || submitting.value) return
  if (answers.value[questionId] === value) return

  const pid = sessionProjectId.value || props.project.id
  answers.value = {
    ...answers.value,
    [questionId]: value,
  }
  draftVersion.value += 1
  saveState.value = 'dirty'
  saveError.value = ''
  writeLocalDraft(pid, session.value.id, answers.value)

  clearDebounce()
  debounceTimer = window.setTimeout(() => {
    debounceTimer = null
    void flushDraft(false)
  }, delayMs)
}

function selectSingle(q: QuestionItem, opt: string): void {
  recordAnswer(q.id, opt, 150)
}

function toggleMulti(q: QuestionItem, opt: string): void {
  const current = parseMultiValue(answers.value[q.id])
  const set = new Set(current)
  if (set.has(opt)) {
    set.delete(opt)
  } else {
    set.add(opt)
  }

  const ordered: string[] = []
  for (const item of q.options ?? []) {
    if (set.has(item)) {
      ordered.push(item)
      set.delete(item)
    }
  }
  for (const extra of set) {
    ordered.push(extra)
  }

  const serialized = ordered.length > 0 ? JSON.stringify(ordered) : ''
  recordAnswer(q.id, serialized, 150)
}

function isMultiSelected(q: QuestionItem, opt: string): boolean {
  return parseMultiValue(answers.value[q.id]).includes(opt)
}

function selectJudge(q: QuestionItem, val: '是' | '否'): void {
  recordAnswer(q.id, val, 150)
}

function onTextInput(q: QuestionItem, event: Event): void {
  const target = event.target as HTMLInputElement | HTMLTextAreaElement
  recordAnswer(q.id, target.value, 400)
}

function onTextBlur(): void {
  if (draftVersion.value > savedVersion.value) {
    void flushDraft(false)
  }
}

async function submitSession(isAuto: boolean): Promise<void> {
  if (submitting.value || !session.value) return

  const pid = sessionProjectId.value || props.project.id
  const activeSession = session.value
  const sid = activeSession.id
  const seq = ++requestSeq

  clearDebounce()
  showSubmitConfirm.value = false
  submitting.value = true
  errorMessage.value = ''
  if (isAuto) {
    noticeMessage.value = '考试时间已到，正在自动交卷…'
  }

  // Wait for any in-flight sequential PUT so it cannot race with /submit
  if (activeSavePromise) {
    try {
      await activeSavePromise
    } catch {
      // Proceed to submit even if draft save failed
    }
  }

  if (seq !== requestSeq || session.value?.id !== sid) {
    submitting.value = false
    return
  }

  try {
    const res = await fetch(
      `/api/projects/${encodeURIComponent(pid)}/sessions/${encodeURIComponent(sid)}/submit`,
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'same-origin',
        body: JSON.stringify({ answers: { ...answers.value } }),
      },
    )
    if (seq !== requestSeq) return
    if (!res.ok) {
      errorMessage.value = await extractError(res, isAuto ? '自动交卷失败' : '交卷失败')
      return
    }
    const data = (await res.json()) as SubmitResponse
    if (seq !== requestSeq) return

    stopCountdown()
    clearLocalDraft(pid)
    reviewedQuestions.value = activeSession.questions
    reviewedMode.value = activeSession.mode
    submitResult.value = {
      total: Number(data.total) || 0,
      correct: Number(data.correct) || 0,
      expired: Boolean(data.expired),
      results: Array.isArray(data.results) ? data.results : [],
    }
    resultFilter.value = 'all'
    sessionProjectId.value = ''
    session.value = null
    remainingMs.value = null
    expiredLocked.value = false
    noticeMessage.value = ''
    saveError.value = ''
    saveState.value = 'idle'
    emit('refresh')
  } catch {
    if (seq !== requestSeq) return
    errorMessage.value = isAuto
      ? '网络异常，自动交卷失败，请点击重新交卷'
      : '网络异常，交卷失败，请重试'
  } finally {
    if (seq === requestSeq) {
      submitting.value = false
    }
  }
}

function toggleChapter(chapterId: string): void {
  const idx = selectedChapterIds.value.indexOf(chapterId)
  if (idx >= 0) {
    selectedChapterIds.value = selectedChapterIds.value.filter((id) => id !== chapterId)
  } else {
    selectedChapterIds.value = [...selectedChapterIds.value, chapterId]
  }
}

function clearChapters(): void {
  selectedChapterIds.value = []
}

function toggleKind(kind: SelectableKind): void {
  const idx = selectedKinds.value.indexOf(kind)
  if (idx >= 0) {
    selectedKinds.value = selectedKinds.value.filter((k) => k !== kind)
  } else {
    selectedKinds.value = [...selectedKinds.value, kind]
  }
}

function clearKinds(): void {
  selectedKinds.value = []
}

function goPrev(): void {
  if (currentIndex.value > 0) {
    currentIndex.value -= 1
  }
}

function goNext(): void {
  if (session.value && currentIndex.value < session.value.questions.length - 1) {
    currentIndex.value += 1
  }
}

function jumpTo(index: number): void {
  if (!session.value) return
  if (index >= 0 && index < session.value.questions.length) {
    currentIndex.value = index
    showSheet.value = false
  }
}

function resetToSetup(): void {
  submitResult.value = null
  reviewedQuestions.value = []
  errorMessage.value = ''
  noticeMessage.value = ''
  resultFilter.value = 'all'
}

function flushOnLeave(): void {
  if (!session.value || submitResult.value || submitting.value) return
  const pid = sessionProjectId.value || props.project.id
  if (draftVersion.value > savedVersion.value) {
    writeLocalDraft(pid, session.value.id, answers.value)
    if (!isDeadlinePassed()) {
      void flushDraft(true)
    }
  }
}

function handleVisibilityChange(): void {
  if (document.visibilityState === 'hidden') {
    flushOnLeave()
  } else if (document.visibilityState === 'visible') {
    if (session.value?.deadline) {
      updateCountdownTick()
    }
    if (session.value && draftVersion.value > savedVersion.value && !expiredLocked.value) {
      void flushDraft(false)
    }
  }
}

function handlePageHide(): void {
  flushOnLeave()
}

function handleBeforeUnload(event: BeforeUnloadEvent): void {
  if (!session.value || submitResult.value) return
  flushOnLeave()
  if (draftVersion.value > savedVersion.value || saveState.value === 'saving') {
    event.preventDefault()
    event.returnValue = ''
  }
}

watch(
  () => props.project.id,
  (newId, oldId) => {
    if (oldId && oldId !== newId) {
      flushOnLeave()
      clearDebounce()
      stopCountdown()
      sessionProjectId.value = ''
      session.value = null
      submitResult.value = null
      reviewedQuestions.value = []
      selectedChapterIds.value = []
      selectedKinds.value = []
      showAllChapters.value = false
      answers.value = {}
      draftVersion.value = 0
      savedVersion.value = 0
      saveState.value = 'idle'
      saveError.value = ''
      errorMessage.value = ''
      noticeMessage.value = ''
      remainingMs.value = null
      expiredLocked.value = false
      autoSubmitTriggered = false
    }
    void loadCurrentSession()
  },
  { immediate: true },
)

onMounted(() => {
  document.addEventListener('visibilitychange', handleVisibilityChange)
  window.addEventListener('pagehide', handlePageHide)
  window.addEventListener('beforeunload', handleBeforeUnload)
})

onBeforeUnmount(() => {
  flushOnLeave()
  clearDebounce()
  stopCountdown()
  document.removeEventListener('visibilitychange', handleVisibilityChange)
  window.removeEventListener('pagehide', handlePageHide)
  window.removeEventListener('beforeunload', handleBeforeUnload)
})
</script>

<template>
  <section class="exam-panel" aria-label="考试与自定义组卷">
    <div v-if="errorMessage" class="banner banner-error" role="alert">
      <span class="banner-text">{{ errorMessage }}</span>
      <button type="button" class="banner-action" @click="errorMessage = ''">关闭</button>
    </div>

    <div v-if="noticeMessage" class="banner banner-info" role="status">
      <span class="banner-text">{{ noticeMessage }}</span>
      <button type="button" class="banner-action" @click="noticeMessage = ''">知道了</button>
    </div>

    <!-- Loading existing session -->
    <div v-if="loadingCurrent && !session && !submitResult" class="card state-box">
      <p class="muted">正在检查未完成的考试…</p>
    </div>

    <!-- Active Exam / Custom Session -->
    <template v-else-if="session">
      <div class="card top-bar">
        <div class="top-row">
          <div class="top-left">
            <span class="badge badge-mode">
              {{ session.mode === 'exam' ? '模拟考' : '自定义' }}
            </span>
            <span class="progress-text">
              已答 <strong>{{ answeredCount }}</strong>/{{ session.questions.length }}
            </span>
          </div>

          <div class="top-right">
            <span
              v-if="remainingMs !== null"
              class="timer-pill"
              :class="`timer-${countdownLevel}`"
              aria-live="off"
            >
              {{ expiredLocked ? '已超时' : formattedCountdown }}
            </span>
            <span v-else class="badge badge-neutral">不限时</span>

            <button
              v-if="saveState === 'error'"
              type="button"
              class="save-pill save-error"
              @click="flushDraft(false)"
            >
              保存失败 · 重试
            </button>
            <span
              v-else-if="saveStatusText"
              class="save-pill"
              :class="`save-${saveState}`"
            >
              {{ saveStatusText }}
            </span>
          </div>
        </div>

        <div v-if="saveError" class="inline-error" role="alert">
          {{ saveError }}
        </div>
      </div>

      <!-- Submit confirmation panel -->
      <div v-if="showSubmitConfirm" class="card confirm-card" role="dialog" aria-label="确认交卷">
        <p class="confirm-title">确认现在交卷吗？</p>
        <p class="confirm-desc">
          <template v-if="unansweredCount > 0">
            还有 <strong>{{ unansweredCount }}</strong> 题未作答，交卷后不可修改。
          </template>
          <template v-else>
            全部 {{ session.questions.length }} 题均已作答，交卷后立即判分。
          </template>
        </p>
        <div class="confirm-actions">
          <button
            type="button"
            class="btn btn-ghost"
            :disabled="submitting"
            @click="showSubmitConfirm = false"
          >
            继续作答
          </button>
          <button
            type="button"
            class="btn btn-primary"
            :disabled="submitting"
            @click="submitSession(false)"
          >
            {{ submitting ? '交卷中…' : '确认交卷' }}
          </button>
        </div>
      </div>

      <!-- Collapsible Answer Sheet -->
      <div v-if="showSheet" class="card sheet-card">
        <div class="sheet-head">
          <span class="sheet-title">答题卡（点击跳题）</span>
          <button type="button" class="link-btn" @click="showSheet = false">收起</button>
        </div>
        <div class="sheet-grid">
          <button
            v-for="(q, idx) in session.questions"
            :key="q.id"
            type="button"
            class="sheet-num"
            :class="{
              'is-current': idx === currentIndex,
              'is-answered': isQuestionAnswered(q, answers[q.id]),
            }"
            @click="jumpTo(idx)"
          >
            {{ idx + 1 }}
          </button>
        </div>
      </div>

      <!-- Current Question Card -->
      <div v-if="currentQuestion" class="card question-card">
        <div class="q-meta">
          <span class="q-index">第 {{ currentIndex + 1 }} / {{ session.questions.length }} 题</span>
          <span class="badge badge-kind">{{ getKindLabel(currentQuestion.kind) }}</span>
          <span v-if="getChapterTitle(currentQuestion.chapterId)" class="q-chapter">
            {{ getChapterTitle(currentQuestion.chapterId) }}
          </span>
        </div>

        <div class="q-stem">
          <template v-if="currentKind === 'cloze'">
            <span>{{ currentQuestion.before }}</span>
            <span class="cloze-blank">
              {{ answers[currentQuestion.id]?.trim() || '______' }}
            </span>
            <span v-if="currentQuestion.after">{{ currentQuestion.after }}</span>
          </template>
          <template v-else>
            <span>{{ currentQuestion.before }}</span>
            <span v-if="currentQuestion.after">{{ currentQuestion.after }}</span>
          </template>
        </div>

        <!-- Single Choice -->
        <div v-if="currentKind === 'single'" class="options-list" role="radiogroup">
          <template v-if="currentQuestion.options && currentQuestion.options.length > 0">
            <button
              v-for="(opt, idx) in currentQuestion.options"
              :key="idx"
              type="button"
              class="option-btn"
              :class="{ 'is-selected': answers[currentQuestion.id] === opt }"
              :disabled="expiredLocked || submitting"
              @click="selectSingle(currentQuestion, opt)"
            >
              <span v-if="!hasExplicitPrefix(opt)" class="opt-key">{{ optionLetter(idx) }}</span>
              <span class="opt-text">{{ opt }}</span>
            </button>
          </template>
          <p v-else class="muted">该题暂无选项</p>
        </div>

        <!-- Multi Choice -->
        <div v-else-if="currentKind === 'multi'" class="options-list" role="group">
          <p class="field-hint">多选题：可选择多项</p>
          <template v-if="currentQuestion.options && currentQuestion.options.length > 0">
            <button
              v-for="(opt, idx) in currentQuestion.options"
              :key="idx"
              type="button"
              class="option-btn"
              :class="{ 'is-selected': isMultiSelected(currentQuestion, opt) }"
              :disabled="expiredLocked || submitting"
              @click="toggleMulti(currentQuestion, opt)"
            >
              <span class="opt-check" aria-hidden="true">
                {{ isMultiSelected(currentQuestion, opt) ? '✓' : '' }}
              </span>
              <span v-if="!hasExplicitPrefix(opt)" class="opt-key">{{ optionLetter(idx) }}</span>
              <span class="opt-text">{{ opt }}</span>
            </button>
          </template>
          <p v-else class="muted">该题暂无选项</p>
        </div>

        <!-- Judge -->
        <div v-else-if="currentKind === 'judge'" class="judge-row" role="radiogroup">
          <button
            type="button"
            class="judge-btn"
            :class="{ 'is-selected': answers[currentQuestion.id] === '是' }"
            :disabled="expiredLocked || submitting"
            @click="selectJudge(currentQuestion, '是')"
          >
            是（正确）
          </button>
          <button
            type="button"
            class="judge-btn"
            :class="{ 'is-selected': answers[currentQuestion.id] === '否' }"
            :disabled="expiredLocked || submitting"
            @click="selectJudge(currentQuestion, '否')"
          >
            否（错误）
          </button>
        </div>

        <!-- Cloze -->
        <div v-else-if="currentKind === 'cloze'" class="input-wrap">
          <label class="field-hint" :for="`cloze-${currentQuestion.id}`">请输入填空答案</label>
          <input
            :id="`cloze-${currentQuestion.id}`"
            type="text"
            class="text-input"
            autocomplete="off"
            placeholder="输入答案…"
            :value="answers[currentQuestion.id] ?? ''"
            :disabled="expiredLocked || submitting"
            @input="onTextInput(currentQuestion, $event)"
            @blur="onTextBlur"
          />
        </div>

        <!-- Short Answer -->
        <div v-else class="input-wrap">
          <label class="field-hint" :for="`short-${currentQuestion.id}`">请输入简答内容</label>
          <textarea
            :id="`short-${currentQuestion.id}`"
            class="text-area"
            rows="4"
            placeholder="输入作答内容…"
            :value="answers[currentQuestion.id] ?? ''"
            :disabled="expiredLocked || submitting"
            @input="onTextInput(currentQuestion, $event)"
            @blur="onTextBlur"
          ></textarea>
        </div>
      </div>

      <!-- Bottom Navigation Bar -->
      <div class="card nav-bar">
        <button
          type="button"
          class="btn btn-ghost"
          :disabled="currentIndex === 0 || submitting"
          @click="goPrev"
        >
          上一题
        </button>

        <button
          type="button"
          class="btn btn-ghost"
          :disabled="submitting"
          @click="showSheet = !showSheet"
        >
          答题卡
        </button>

        <button
          v-if="expiredLocked"
          type="button"
          class="btn btn-primary"
          :disabled="submitting"
          @click="submitSession(true)"
        >
          {{ submitting ? '交卷中…' : '重新交卷' }}
        </button>
        <template v-else>
          <button
            v-if="currentIndex < session.questions.length - 1"
            type="button"
            class="btn btn-ghost"
            :disabled="submitting"
            @click="goNext"
          >
            下一题
          </button>
          <button
            type="button"
            class="btn btn-primary"
            :disabled="submitting"
            @click="showSubmitConfirm = true"
          >
            {{ submitting ? '交卷中…' : '交卷' }}
          </button>
        </template>
      </div>
    </template>

    <!-- Result Summary & Review -->
    <template v-else-if="submitResult">
      <div class="card result-summary">
        <div class="result-head">
          <div>
            <h3 class="section-title">
              {{ reviewedMode === 'exam' ? '模拟考试成绩' : '自定义组卷结果' }}
            </h3>
            <p v-if="submitResult.expired" class="expired-note">
              已超时自动交卷（仅按超时前已保存草稿判分）
            </p>
          </div>
          <button type="button" class="btn btn-primary btn-sm" @click="resetToSetup">
            重新组卷
          </button>
        </div>

        <div class="score-grid">
          <div class="score-cell">
            <span class="score-val accent">{{ accuracyPercent }}%</span>
            <span class="score-label">正确率</span>
          </div>
          <div class="score-cell">
            <span class="score-val ok">{{ submitResult.correct }}</span>
            <span class="score-label">答对</span>
          </div>
          <div class="score-cell">
            <span class="score-val bad">{{ wrongCount }}</span>
            <span class="score-label">答错</span>
          </div>
          <div class="score-cell">
            <span class="score-val">{{ submitResult.total }}</span>
            <span class="score-label">总题数</span>
          </div>
        </div>

        <div class="filter-row">
          <button
            type="button"
            class="chip"
            :class="{ 'is-active': resultFilter === 'all' }"
            @click="resultFilter = 'all'"
          >
            全部 ({{ submitResult.results.length }})
          </button>
          <button
            type="button"
            class="chip"
            :class="{ 'is-active': resultFilter === 'wrong' }"
            @click="resultFilter = 'wrong'"
          >
            仅看错题 ({{ wrongCount }})
          </button>
        </div>
      </div>

      <div v-if="filteredResults.length === 0" class="card state-box">
        <p class="muted">
          {{ resultFilter === 'wrong' ? '本次全部答对，没有错题！' : '暂无判分明细' }}
        </p>
      </div>

      <div v-else class="review-list">
        <article
          v-for="entry in filteredResults"
          :key="`${entry.item.id}-${entry.order}`"
          class="card review-card"
        >
          <div class="review-head">
            <span class="q-index">第 {{ entry.order }} 题</span>
            <span v-if="entry.question" class="badge badge-kind">
              {{ getKindLabel(entry.question.kind) }}
            </span>
            <span
              class="badge"
              :class="entry.item.correct ? 'badge-ok' : 'badge-bad'"
            >
              {{ entry.item.correct ? '正确' : '错误' }}
            </span>
          </div>

          <p v-if="entry.question" class="review-stem">
            <span>{{ entry.question.before }}</span>
            <span v-if="normalizeKind(entry.question.kind) === 'cloze'" class="cloze-blank">
              {{ entry.item.answer }}
            </span>
            <span v-if="entry.question.after">{{ entry.question.after }}</span>
          </p>

          <div class="answer-compare">
            <div class="answer-line">
              <span class="answer-label">你的作答：</span>
              <span :class="entry.item.correct ? 'text-ok' : 'text-bad'">
                {{ formatAnswerDisplay(entry.item.submitted, entry.question?.kind) }}
              </span>
            </div>
            <div class="answer-line">
              <span class="answer-label">标准答案：</span>
              <span class="text-strong">
                {{ formatAnswerDisplay(entry.item.answer, entry.question?.kind) }}
              </span>
            </div>
            <div v-if="entry.item.source || entry.item.location" class="source-line">
              <span v-if="entry.item.location" class="source-tag">{{ entry.item.location }}</span>
              <span v-if="entry.item.source" class="source-text">{{ entry.item.source }}</span>
            </div>
          </div>
        </article>
      </div>
    </template>

    <!-- Setup Form -->
    <template v-else>
      <div class="card setup-card">
        <div class="setup-head">
          <h3 class="section-title">组卷测验</h3>
          <span class="avail-pill">可用 {{ filteredAvailableCount }} 题</span>
        </div>

        <!-- Mode Selector -->
        <div class="segmented" role="tablist" aria-label="测验模式">
          <button
            type="button"
            role="tab"
            class="seg-btn"
            :aria-selected="mode === 'exam'"
            :class="{ 'is-active': mode === 'exam' }"
            @click="mode = 'exam'"
          >
            模拟考试（限时）
          </button>
          <button
            type="button"
            role="tab"
            class="seg-btn"
            :aria-selected="mode === 'custom'"
            :class="{ 'is-active': mode === 'custom' }"
            @click="mode = 'custom'"
          >
            自定义组卷
          </button>
        </div>

        <!-- Question Count -->
        <div class="form-block">
          <div class="form-label-row">
            <label class="form-label" for="exam-count">题目数量（1–100）</label>
            <input
              id="exam-count"
              v-model.number="count"
              type="number"
              class="num-input"
              min="1"
              max="100"
              inputmode="numeric"
            />
          </div>
          <div class="chip-row">
            <button
              v-for="preset in COUNT_PRESETS"
              :key="preset"
              type="button"
              class="chip"
              :class="{ 'is-active': count === preset }"
              @click="count = preset"
            >
              {{ preset }} 题
            </button>
          </div>
        </div>

        <!-- Duration (Exam mode) -->
        <div v-if="mode === 'exam'" class="form-block">
          <div class="form-label-row">
            <label class="form-label" for="exam-minutes">考试时长（1–180 分钟）</label>
            <input
              id="exam-minutes"
              v-model.number="minutes"
              type="number"
              class="num-input"
              min="1"
              max="180"
              inputmode="numeric"
            />
          </div>
          <div class="chip-row">
            <button
              v-for="preset in MINUTE_PRESETS"
              :key="preset"
              type="button"
              class="chip"
              :class="{ 'is-active': minutes === preset }"
              @click="minutes = preset"
            >
              {{ preset }} 分钟
            </button>
          </div>
        </div>
        <p v-else class="mode-tip">自定义模式无倒计时限制，作答自动保存，可随时交卷。</p>

        <!-- Kinds Filter -->
        <div class="form-block">
          <span class="form-label">题型筛选（不含卡片）</span>
          <div class="chip-row">
            <button
              type="button"
              class="chip"
              :class="{ 'is-active': selectedKinds.length === 0 }"
              @click="clearKinds"
            >
              不限
            </button>
            <button
              v-for="item in KIND_META"
              :key="item.value"
              type="button"
              class="chip"
              :class="{ 'is-active': selectedKinds.includes(item.value) }"
              @click="toggleKind(item.value)"
            >
              {{ item.label }}
              <span class="chip-count">{{ kindCounts[item.value] }}</span>
            </button>
          </div>
        </div>

        <!-- Chapters Filter -->
        <div v-if="project.chapters.length > 0" class="form-block">
          <div class="form-label-row">
            <span class="form-label">章节范围</span>
            <button
              v-if="project.chapters.length > 6"
              type="button"
              class="link-btn"
              @click="showAllChapters = !showAllChapters"
            >
              {{ showAllChapters ? '收起章节' : `展开全部 (${project.chapters.length})` }}
            </button>
          </div>
          <div class="chip-row">
            <button
              type="button"
              class="chip"
              :class="{ 'is-active': selectedChapterIds.length === 0 }"
              @click="clearChapters"
            >
              全部章节
            </button>
            <button
              v-for="ch in visibleChapters"
              :key="ch.id"
              type="button"
              class="chip chip-chapter"
              :class="{ 'is-active': selectedChapterIds.includes(ch.id) }"
              @click="toggleChapter(ch.id)"
            >
              {{ ch.title }}
            </button>
          </div>
        </div>

        <p
          v-if="filteredAvailableCount > 0 && count > filteredAvailableCount"
          class="warn-note"
        >
          所选题数超过当前可用题数，将按实际 {{ filteredAvailableCount }} 题随机组卷。
        </p>
        <p v-else-if="filteredAvailableCount === 0" class="warn-note">
          当前筛选条件下暂无可用非卡片题目。
        </p>

        <button
          type="button"
          class="btn btn-primary btn-block"
          :disabled="creatingSession"
          @click="startSession"
        >
          {{ creatingSession ? '正在随机组卷…' : mode === 'exam' ? '开始模拟考试' : '开始自定义组卷' }}
        </button>
      </div>
    </template>
  </section>
</template>

<style scoped>
.exam-panel {
  --ep-bg: #ffffff;
  --ep-surface: #f5f7fa;
  --ep-border: #dde3ec;
  --ep-text: #18202c;
  --ep-muted: #5c6676;
  --ep-accent: #2563eb;
  --ep-accent-soft: #eff6ff;
  --ep-accent-text: #1d4ed8;
  --ep-ok: #15803d;
  --ep-ok-soft: #ecfdf3;
  --ep-warn: #b45309;
  --ep-warn-soft: #fffbeb;
  --ep-bad: #dc2626;
  --ep-bad-soft: #fef2f2;

  display: flex;
  flex-direction: column;
  gap: 10px;
  width: 100%;
  max-width: 100%;
  color: var(--ep-text);
  font-size: 14px;
  line-height: 1.5;
  overflow-x: hidden;
}

.exam-panel,
.exam-panel * {
  box-sizing: border-box;
}

@media (prefers-color-scheme: dark) {
  .exam-panel {
    --ep-bg: #151a22;
    --ep-surface: #1d2430;
    --ep-border: #2e3748;
    --ep-text: #edf1f7;
    --ep-muted: #98a4b5;
    --ep-accent: #3b82f6;
    --ep-accent-soft: rgba(59, 130, 246, 0.16);
    --ep-accent-text: #93c5fd;
    --ep-ok: #4ade80;
    --ep-ok-soft: rgba(34, 197, 94, 0.16);
    --ep-warn: #fbbf24;
    --ep-warn-soft: rgba(245, 158, 11, 0.16);
    --ep-bad: #f87171;
    --ep-bad-soft: rgba(239, 68, 68, 0.16);
  }
}

.card {
  background: var(--ep-bg);
  border: 1px solid var(--ep-border);
  border-radius: 12px;
  padding: 12px;
  min-width: 0;
}

.banner {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px;
  padding: 10px 12px;
  border-radius: 10px;
  font-size: 13px;
  border: 1px solid transparent;
}

.banner-error {
  background: var(--ep-bad-soft);
  border-color: var(--ep-bad);
  color: var(--ep-bad);
}

.banner-info {
  background: var(--ep-accent-soft);
  border-color: var(--ep-accent);
  color: var(--ep-accent-text);
}

.banner-text {
  flex: 1;
  min-width: 0;
  overflow-wrap: anywhere;
}

.banner-action {
  flex-shrink: 0;
  border: none;
  background: transparent;
  color: inherit;
  font-size: 12px;
  font-weight: 600;
  padding: 2px 4px;
  cursor: pointer;
}

.state-box {
  text-align: center;
  padding: 24px 12px;
}

.muted {
  margin: 0;
  color: var(--ep-muted);
  font-size: 13px;
}

.section-title {
  margin: 0;
  font-size: 16px;
  font-weight: 600;
}

.setup-card {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.setup-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.avail-pill {
  font-size: 12px;
  color: var(--ep-muted);
  background: var(--ep-surface);
  border: 1px solid var(--ep-border);
  border-radius: 999px;
  padding: 2px 8px;
  white-space: nowrap;
}

.segmented {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 6px;
  background: var(--ep-surface);
  padding: 4px;
  border-radius: 10px;
}

.seg-btn {
  border: none;
  background: transparent;
  color: var(--ep-muted);
  font-size: 13px;
  font-weight: 600;
  padding: 8px 6px;
  border-radius: 8px;
  cursor: pointer;
  min-width: 0;
}

.seg-btn.is-active {
  background: var(--ep-bg);
  color: var(--ep-accent-text);
  box-shadow: 0 1px 2px rgba(0, 0, 0, 0.08);
}

.form-block {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.form-label-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.form-label {
  font-size: 13px;
  font-weight: 600;
  color: var(--ep-text);
}

.num-input {
  width: 72px;
  padding: 5px 8px;
  border-radius: 8px;
  border: 1px solid var(--ep-border);
  background: var(--ep-surface);
  color: var(--ep-text);
  font-size: 14px;
  text-align: center;
}

.mode-tip {
  margin: 0;
  padding: 8px 10px;
  border-radius: 8px;
  background: var(--ep-surface);
  color: var(--ep-muted);
  font-size: 12px;
}

.warn-note {
  margin: 0;
  font-size: 12px;
  color: var(--ep-warn);
}

.chip-row {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.chip {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  border: 1px solid var(--ep-border);
  background: var(--ep-surface);
  color: var(--ep-text);
  font-size: 12px;
  padding: 6px 10px;
  border-radius: 999px;
  cursor: pointer;
  max-width: 100%;
  min-height: 32px;
}

.chip-chapter {
  text-align: left;
  border-radius: 8px;
  overflow-wrap: anywhere;
}

.chip.is-active {
  background: var(--ep-accent-soft);
  border-color: var(--ep-accent);
  color: var(--ep-accent-text);
  font-weight: 600;
}

.chip-count {
  font-size: 11px;
  color: var(--ep-muted);
}

.chip.is-active .chip-count {
  color: var(--ep-accent-text);
}

.link-btn {
  border: none;
  background: transparent;
  color: var(--ep-accent-text);
  font-size: 12px;
  padding: 2px 4px;
  cursor: pointer;
}

/* Active session top bar */
.top-bar {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 10px 12px;
}

.top-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 6px 8px;
}

.top-left,
.top-right {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  min-width: 0;
}

.progress-text {
  font-size: 13px;
  color: var(--ep-muted);
}

.progress-text strong {
  color: var(--ep-text);
}

.badge {
  display: inline-flex;
  align-items: center;
  padding: 2px 7px;
  border-radius: 6px;
  font-size: 11px;
  font-weight: 600;
  white-space: nowrap;
}

.badge-mode {
  background: var(--ep-accent-soft);
  color: var(--ep-accent-text);
}

.badge-kind {
  background: var(--ep-surface);
  border: 1px solid var(--ep-border);
  color: var(--ep-muted);
}

.badge-neutral {
  background: var(--ep-surface);
  color: var(--ep-muted);
}

.badge-ok {
  background: var(--ep-ok-soft);
  color: var(--ep-ok);
}

.badge-bad {
  background: var(--ep-bad-soft);
  color: var(--ep-bad);
}

.timer-pill {
  font-variant-numeric: tabular-nums;
  font-size: 13px;
  font-weight: 700;
  padding: 2px 8px;
  border-radius: 6px;
  background: var(--ep-surface);
  color: var(--ep-text);
}

.timer-warn {
  background: var(--ep-warn-soft);
  color: var(--ep-warn);
}

.timer-danger {
  background: var(--ep-bad-soft);
  color: var(--ep-bad);
}

.save-pill {
  font-size: 11px;
  padding: 2px 6px;
  border-radius: 6px;
  color: var(--ep-muted);
  background: var(--ep-surface);
  border: none;
}

.save-saving,
.save-dirty {
  color: var(--ep-accent-text);
  background: var(--ep-accent-soft);
}

.save-saved {
  color: var(--ep-ok);
  background: var(--ep-ok-soft);
}

.save-error {
  color: var(--ep-bad);
  background: var(--ep-bad-soft);
  cursor: pointer;
  font-weight: 600;
}

.inline-error {
  font-size: 12px;
  color: var(--ep-bad);
  overflow-wrap: anywhere;
}

/* Confirm box */
.confirm-card {
  border-color: var(--ep-accent);
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.confirm-title {
  margin: 0;
  font-size: 14px;
  font-weight: 600;
}

.confirm-desc {
  margin: 0;
  font-size: 13px;
  color: var(--ep-muted);
}

.confirm-actions {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
}

/* Answer sheet */
.sheet-card {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.sheet-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.sheet-title {
  font-size: 13px;
  font-weight: 600;
}

.sheet-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(36px, 1fr));
  gap: 6px;
}

.sheet-num {
  height: 34px;
  border-radius: 8px;
  border: 1px solid var(--ep-border);
  background: var(--ep-surface);
  color: var(--ep-text);
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
}

.sheet-num.is-answered {
  background: var(--ep-ok-soft);
  border-color: var(--ep-ok);
  color: var(--ep-ok);
}

.sheet-num.is-current {
  border-color: var(--ep-accent);
  box-shadow: 0 0 0 1px var(--ep-accent);
}

/* Question card */
.question-card {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.q-meta {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}

.q-index {
  font-size: 13px;
  font-weight: 700;
}

.q-chapter {
  font-size: 12px;
  color: var(--ep-muted);
  overflow-wrap: anywhere;
}

.q-stem {
  font-size: 15px;
  line-height: 1.65;
  overflow-wrap: anywhere;
  word-break: break-word;
  white-space: pre-wrap;
}

.cloze-blank {
  display: inline-block;
  margin: 0 3px;
  padding: 0 6px;
  border-bottom: 2px solid var(--ep-accent);
  color: var(--ep-accent-text);
  font-weight: 600;
  min-width: 44px;
  text-align: center;
}

.options-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.option-btn {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  width: 100%;
  text-align: left;
  padding: 10px 11px;
  border-radius: 10px;
  border: 1px solid var(--ep-border);
  background: var(--ep-surface);
  color: var(--ep-text);
  font-size: 14px;
  line-height: 1.45;
  cursor: pointer;
  min-height: 42px;
}

.option-btn.is-selected {
  background: var(--ep-accent-soft);
  border-color: var(--ep-accent);
  color: var(--ep-accent-text);
}

.option-btn:disabled {
  opacity: 0.65;
  cursor: not-allowed;
}

.opt-key {
  flex-shrink: 0;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 22px;
  height: 22px;
  border-radius: 6px;
  background: var(--ep-bg);
  border: 1px solid var(--ep-border);
  font-size: 12px;
  font-weight: 700;
}

.option-btn.is-selected .opt-key {
  background: var(--ep-accent);
  border-color: var(--ep-accent);
  color: #ffffff;
}

.opt-check {
  flex-shrink: 0;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 18px;
  height: 18px;
  margin-top: 2px;
  border-radius: 4px;
  border: 1px solid var(--ep-border);
  background: var(--ep-bg);
  font-size: 12px;
  font-weight: 700;
}

.option-btn.is-selected .opt-check {
  background: var(--ep-accent);
  border-color: var(--ep-accent);
  color: #ffffff;
}

.opt-text {
  flex: 1;
  min-width: 0;
  overflow-wrap: anywhere;
}

.judge-row {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 8px;
}

.judge-btn {
  padding: 12px 8px;
  border-radius: 10px;
  border: 1px solid var(--ep-border);
  background: var(--ep-surface);
  color: var(--ep-text);
  font-size: 14px;
  font-weight: 600;
  cursor: pointer;
  min-height: 44px;
}

.judge-btn.is-selected {
  background: var(--ep-accent-soft);
  border-color: var(--ep-accent);
  color: var(--ep-accent-text);
}

.judge-btn:disabled {
  opacity: 0.65;
  cursor: not-allowed;
}

.input-wrap {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.field-hint {
  margin: 0;
  font-size: 12px;
  color: var(--ep-muted);
}

.text-input,
.text-area {
  width: 100%;
  padding: 10px 11px;
  border-radius: 10px;
  border: 1px solid var(--ep-border);
  background: var(--ep-surface);
  color: var(--ep-text);
  font-family: inherit;
  font-size: 14px;
  line-height: 1.5;
}

.text-area {
  resize: vertical;
  min-height: 92px;
}

.text-input:focus,
.text-area:focus,
.num-input:focus {
  outline: none;
  border-color: var(--ep-accent);
}

/* Bottom navigation */
.nav-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  padding: 10px;
}

.btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border-radius: 10px;
  font-size: 13px;
  font-weight: 600;
  padding: 9px 12px;
  min-height: 38px;
  cursor: pointer;
  border: 1px solid transparent;
  white-space: nowrap;
}

.btn:disabled {
  opacity: 0.55;
  cursor: not-allowed;
}

.btn-primary {
  background: var(--ep-accent);
  color: #ffffff;
}

.btn-ghost {
  background: var(--ep-surface);
  border-color: var(--ep-border);
  color: var(--ep-text);
}

.btn-sm {
  padding: 6px 10px;
  min-height: 32px;
  font-size: 12px;
}

.btn-block {
  width: 100%;
  min-height: 42px;
  font-size: 14px;
}

/* Result view */
.result-summary {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.result-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px;
}

.expired-note {
  margin: 4px 0 0;
  font-size: 12px;
  color: var(--ep-warn);
}

.score-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 6px;
}

.score-cell {
  display: flex;
  flex-direction: column;
  align-items: center;
  padding: 8px 4px;
  border-radius: 10px;
  background: var(--ep-surface);
  min-width: 0;
}

.score-val {
  font-size: 17px;
  font-weight: 700;
  font-variant-numeric: tabular-nums;
}

.score-val.accent {
  color: var(--ep-accent-text);
}

.score-val.ok {
  color: var(--ep-ok);
}

.score-val.bad {
  color: var(--ep-bad);
}

.score-label {
  font-size: 11px;
  color: var(--ep-muted);
}

.filter-row {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.review-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.review-card {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.review-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}

.review-stem {
  margin: 0;
  font-size: 14px;
  line-height: 1.55;
  overflow-wrap: anywhere;
  white-space: pre-wrap;
}

.answer-compare {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 8px 10px;
  border-radius: 8px;
  background: var(--ep-surface);
  font-size: 13px;
}

.answer-line {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
  overflow-wrap: anywhere;
}

.answer-label {
  color: var(--ep-muted);
  flex-shrink: 0;
}

.text-ok {
  color: var(--ep-ok);
  font-weight: 600;
}

.text-bad {
  color: var(--ep-bad);
  font-weight: 600;
}

.text-strong {
  color: var(--ep-text);
  font-weight: 600;
}

.source-line {
  margin-top: 4px;
  padding-top: 6px;
  border-top: 1px dashed var(--ep-border);
  display: flex;
  flex-direction: column;
  gap: 2px;
  font-size: 12px;
  color: var(--ep-muted);
  overflow-wrap: anywhere;
}

.source-tag {
  font-weight: 600;
  color: var(--ep-text);
}

.source-text {
  line-height: 1.45;
}

@media (max-width: 360px) {
  .card {
    padding: 10px;
  }

  .score-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .nav-bar .btn {
    flex: 1 1 auto;
    padding: 8px 8px;
  }
}
</style>
