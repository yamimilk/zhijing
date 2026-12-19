<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import {
  AlertCircle,
  ArrowRight,
  CheckCircle2,
  ChevronLeft,
  FileText,
  MapPin,
  RefreshCw,
  RotateCcw,
  Star,
  Trophy,
  XCircle,
} from '@lucide/vue'
import { getErrorMessage, isUnauthorizedError, submitQuestionAnswer } from '../api'
import type {
  AnswerResponse,
  PracticeSession,
  QuestionItem,
  QuestionKind,
} from '../types'

interface SessionRecord {
  submitted: string
  revealedOnly: boolean
  response: AnswerResponse
}

interface SourceSegment {
  text: string
  highlight: boolean
}

type JudgeChoice = '' | '是' | '否'

const CARD_FLIP_TOKEN = '__flip__'
const CARD_KNOWN_TOKEN = '__known__'
const CARD_AGAIN_TOKEN = '__again__'

const KIND_LABELS: Record<QuestionKind, string> = {
  cloze: '填空',
  single: '单选',
  multi: '多选',
  judge: '判断',
  short: '简答',
  card: '背诵卡',
}

const props = defineProps<{
  projectId: string
  session: PracticeSession
  questionsById: Record<string, QuestionItem>
  chaptersById: Record<string, string>
  starringQuestionId: string | null
}>()

const emit = defineEmits<{
  (e: 'exit'): void
  (e: 'answered', payload: { questionId: string; correct: boolean }): void
  (e: 'toggle-star', questionId: string): void
  (e: 'retry-wrong', questionIds: string[]): void
  (e: 'restart'): void
  (e: 'submitting-change', submitting: boolean): void
  (e: 'unauthorized', message: string): void
}>()

const totalCount = computed<number>(() => props.session.questionIds.length)
const minIndex = computed<number>(() => {
  const maxIndex = Math.max(0, totalCount.value - 1)
  return Math.min(Math.max(0, props.session.startIndex), maxIndex)
})

const currentIndex = ref<number>(minIndex.value)
const finished = ref<boolean>(false)
const answerInput = ref<string>('')
const selectedSingle = ref<string>('')
const selectedMulti = ref<string[]>([])
const selectedJudge = ref<JudgeChoice>('')
const submitting = ref<boolean>(false)
const submitError = ref<string | null>(null)
const lastAttemptAnswer = ref<string | null>(null)
const lastAttemptIsFlip = ref<boolean>(false)
const showSource = ref<boolean>(true)
const records = ref<Record<string, SessionRecord>>({})
const cardPreviews = ref<Record<string, AnswerResponse>>({})

let submitRequestSeq = 0
let isUnmounted = false

const cannotExit = computed<boolean>(
  () => submitting.value || Boolean(props.starringQuestionId),
)

const currentQuestionId = computed<string | undefined>(
  () => props.session.questionIds[currentIndex.value],
)

const currentQuestion = computed<QuestionItem | undefined>(() => {
  const id = currentQuestionId.value
  return id ? props.questionsById[id] : undefined
})

const currentKind = computed<QuestionKind>(() => {
  const kind = currentQuestion.value?.kind
  if (
    kind === 'single' ||
    kind === 'multi' ||
    kind === 'judge' ||
    kind === 'short' ||
    kind === 'card'
  ) {
    return kind
  }
  return 'cloze'
})

const currentKindLabel = computed<string>(() => KIND_LABELS[currentKind.value])

const currentOptions = computed<string[]>(
  () => currentQuestion.value?.options ?? [],
)

const currentProposal = computed<string>(
  () => currentQuestion.value?.proposal ?? '',
)

const currentChapterTitle = computed<string>(() => {
  const q = currentQuestion.value
  if (!q) return ''
  return props.chaptersById[q.chapterId] ?? '未分组章节'
})

const currentRecord = computed<SessionRecord | undefined>(() => {
  const id = currentQuestionId.value
  return id ? records.value[id] : undefined
})

const currentCardPreview = computed<AnswerResponse | undefined>(() => {
  const id = currentQuestionId.value
  return id ? cardPreviews.value[id] : undefined
})

const progressPercent = computed<number>(() => {
  if (totalCount.value === 0) return 0
  if (finished.value) return 100
  return Math.round(((currentIndex.value + 1) / totalCount.value) * 100)
})

const blankDisplayText = computed<string>(() => {
  const rec = currentRecord.value
  if (rec) {
    return rec.response.answer || '（空）'
  }
  if (currentKind.value === 'card') {
    const preview = currentCardPreview.value
    return preview ? preview.answer || '（空）' : '______'
  }
  if (currentKind.value === 'judge') {
    return currentProposal.value || '______'
  }
  if (currentKind.value === 'single') {
    return selectedSingle.value || '______'
  }
  if (currentKind.value === 'multi') {
    return selectedMulti.value.length > 0
      ? selectedMulti.value.join('、')
      : '______'
  }
  const typed = answerInput.value.trim()
  return typed.length > 0 ? typed : '______'
})

const blankSlotClass = computed<string>(() => {
  const rec = currentRecord.value
  if (rec) {
    return rec.response.correct ? 'correct' : 'wrong'
  }
  if (currentKind.value === 'card' && currentCardPreview.value) {
    return 'preview'
  }
  if (currentKind.value === 'judge' && currentProposal.value) {
    return 'proposal'
  }
  return ''
})

const feedbackKind = computed<'correct' | 'wrong' | 'revealed'>(() => {
  const rec = currentRecord.value
  if (!rec) return 'revealed'
  if (rec.response.correct) return 'correct'
  return rec.revealedOnly ? 'revealed' : 'wrong'
})

function parseMultiSubmitted(raw: string): string[] {
  if (!raw) return []
  try {
    const parsed: unknown = JSON.parse(raw)
    if (Array.isArray(parsed)) {
      return parsed.filter((item): item is string => typeof item === 'string')
    }
  } catch {
    return []
  }
  return []
}

const submittedAnswerDisplay = computed<string>(() => {
  const rec = currentRecord.value
  if (!rec || !rec.submitted) return ''
  if (
    currentKind.value === 'card' ||
    rec.submitted === CARD_KNOWN_TOKEN ||
    rec.submitted === CARD_AGAIN_TOKEN ||
    rec.submitted === CARD_FLIP_TOKEN
  ) {
    return ''
  }
  if (currentKind.value === 'multi') {
    const items = parseMultiSubmitted(rec.submitted)
    return items.length > 0 ? items.join('、') : rec.submitted
  }
  return rec.submitted
})

function sliceSourceSpan(
  source: string,
  start: number,
  end: number,
): SourceSegment[] {
  const segments: SourceSegment[] = []
  if (start > 0) {
    segments.push({ text: source.slice(0, start), highlight: false })
  }
  segments.push({ text: source.slice(start, end), highlight: true })
  if (end < source.length) {
    segments.push({ text: source.slice(end), highlight: false })
  }
  return segments
}

function buildSourceSegments(
  source: string,
  answer: string,
  before = '',
  after = '',
  kind: QuestionKind = 'cloze',
  proposal = '',
): SourceSegment[] {
  if (!source) return []

  const findWithContext = (target: string): SourceSegment[] | null => {
    if (!target) return null
    const beforeCtx = before.slice(-16)
    const afterCtx = after.slice(0, 16)
    if (!beforeCtx && !afterCtx) return null

    const candidates: Array<{ pattern: string; offset: number }> = []
    if (beforeCtx && afterCtx) {
      candidates.push({
        pattern: `${beforeCtx}${target}${afterCtx}`,
        offset: beforeCtx.length,
      })
    }
    if (beforeCtx) {
      candidates.push({
        pattern: `${beforeCtx}${target}`,
        offset: beforeCtx.length,
      })
    }
    if (afterCtx) {
      candidates.push({
        pattern: `${target}${afterCtx}`,
        offset: 0,
      })
    }

    for (const candidate of candidates) {
      const idx = source.indexOf(candidate.pattern)
      if (idx !== -1) {
        const start = idx + candidate.offset
        return sliceSourceSpan(source, start, start + target.length)
      }
    }
    return null
  }

  const highlightAllMatches = (
    target: string,
    caseInsensitive = false,
  ): SourceSegment[] | null => {
    if (!target) return null
    const haystack = caseInsensitive ? source.toLowerCase() : source
    const needle = caseInsensitive ? target.toLowerCase() : target
    if (!haystack.includes(needle)) return null

    const segments: SourceSegment[] = []
    let cursor = 0
    while (cursor < source.length) {
      const idx = haystack.indexOf(needle, cursor)
      if (idx === -1) {
        segments.push({ text: source.slice(cursor), highlight: false })
        break
      }
      if (idx > cursor) {
        segments.push({ text: source.slice(cursor, idx), highlight: false })
      }
      segments.push({
        text: source.slice(idx, idx + target.length),
        highlight: true,
      })
      cursor = idx + target.length
    }
    return segments
  }

  const trimmedAnswer = answer.trim()
  const trimmedProposal = proposal.trim()

  if (
    kind === 'judge' &&
    (trimmedAnswer === '是' || trimmedAnswer === '否')
  ) {
    const exactJudgeCtx = findWithContext(trimmedAnswer)
    if (exactJudgeCtx) return exactJudgeCtx

    if (trimmedProposal) {
      const proposalCtx = findWithContext(trimmedProposal)
      if (proposalCtx) return proposalCtx
    }

    const beforeCtx = before.slice(-12)
    const afterCtx = after.slice(0, 12)
    if (beforeCtx && afterCtx) {
      const beforeIdx = source.indexOf(beforeCtx)
      if (beforeIdx !== -1) {
        const spanStart = beforeIdx + beforeCtx.length
        const afterIdx = source.indexOf(afterCtx, spanStart)
        if (afterIdx > spanStart && afterIdx - spanStart <= 200) {
          return sliceSourceSpan(source, spanStart, afterIdx)
        }
      }
    }
  }

  if (answer) {
    const rawCtx = findWithContext(answer)
    if (rawCtx) return rawCtx
  }
  if (trimmedAnswer && trimmedAnswer !== answer) {
    const trimmedCtx = findWithContext(trimmedAnswer)
    if (trimmedCtx) return trimmedCtx
  }
  if (trimmedAnswer) {
    const exactMatches = highlightAllMatches(trimmedAnswer, false)
    if (exactMatches) return exactMatches

    const ciMatches = highlightAllMatches(trimmedAnswer, true)
    if (ciMatches) return ciMatches
  }

  return [{ text: source, highlight: false }]
}

const recordSourceSegments = computed<SourceSegment[]>(() => {
  const rec = currentRecord.value
  const q = currentQuestion.value
  if (!rec || !q) return []
  return buildSourceSegments(
    rec.response.source,
    rec.response.answer,
    q.before,
    q.after,
    currentKind.value,
    currentProposal.value,
  )
})

const cardPreviewSourceSegments = computed<SourceSegment[]>(() => {
  const preview = currentCardPreview.value
  const q = currentQuestion.value
  if (!preview || !q) return []
  return buildSourceSegments(
    preview.source,
    preview.answer,
    q.before,
    q.after,
    'card',
  )
})

const canSubmitCurrent = computed<boolean>(() => {
  if (currentRecord.value || submitting.value) return false
  switch (currentKind.value) {
    case 'cloze':
    case 'short':
      return answerInput.value.trim().length > 0
    case 'single':
      return selectedSingle.value.length > 0
    case 'multi':
      return selectedMulti.value.length > 0
    case 'judge':
      return selectedJudge.value === '是' || selectedJudge.value === '否'
    case 'card':
      return false
  }
})

const redoButtonLabel = computed<string>(() => {
  if (currentKind.value === 'cloze') return '重填本题'
  if (currentKind.value === 'card') return '重新背诵'
  return '重新作答'
})

const sessionSummary = computed(() => {
  const ids = props.session.questionIds
  let answeredCount = 0
  let correctCount = 0
  const wrongIds: string[] = []

  for (const id of ids) {
    const rec = records.value[id]
    if (rec) {
      answeredCount += 1
      if (rec.response.correct) {
        correctCount += 1
      } else {
        wrongIds.push(id)
      }
    } else if (props.questionsById[id]?.wrong) {
      wrongIds.push(id)
    }
  }

  return {
    answeredCount,
    correctCount,
    wrongCount: Math.max(0, answeredCount - correctCount),
    wrongIds,
  }
})

function optionLabel(index: number): string {
  if (index >= 0 && index < 26) {
    return String.fromCharCode(65 + index)
  }
  return String(index + 1)
}

function resetDraftInputs(): void {
  answerInput.value = ''
  selectedSingle.value = ''
  selectedMulti.value = []
  selectedJudge.value = ''
}

function setSubmitting(value: boolean): void {
  if (submitting.value === value) return
  submitting.value = value
  emit('submitting-change', value)
}

watch(
  () => props.session,
  () => {
    submitRequestSeq += 1
    setSubmitting(false)
    currentIndex.value = minIndex.value
    finished.value = false
    records.value = {}
    cardPreviews.value = {}
    resetDraftInputs()
    submitError.value = null
    lastAttemptAnswer.value = null
    lastAttemptIsFlip.value = false
    showSource.value = false
  },
)

onBeforeUnmount(() => {
  isUnmounted = true
  submitRequestSeq += 1
  setSubmitting(false)
})

let questionStarted = performance.now()
watch(currentQuestionId, () => {
  questionStarted = performance.now()
  const rec = currentRecord.value
  resetDraftInputs()
  if (rec) {
    if (currentKind.value === 'cloze' || currentKind.value === 'short') {
      answerInput.value = rec.submitted
    } else if (currentKind.value === 'single') {
      selectedSingle.value = rec.submitted
    } else if (currentKind.value === 'multi') {
      selectedMulti.value = parseMultiSubmitted(rec.submitted)
    } else if (
      currentKind.value === 'judge' &&
      (rec.submitted === '是' || rec.submitted === '否')
    ) {
      selectedJudge.value = rec.submitted
    }
  }
  submitError.value = null
  lastAttemptAnswer.value = null
  lastAttemptIsFlip.value = false
  showSource.value = false
})

async function sendAnswer(
  rawAnswer: string,
  options: { isFlip?: boolean } = {},
): Promise<void> {
  const q = currentQuestion.value
  if (!q || submitting.value) return

  const isFlip = Boolean(options.isFlip)
  const requestSeq = ++submitRequestSeq
  const requestProjectId = props.projectId
  const requestSession = props.session
  const requestQuestionId = q.id

  setSubmitting(true)
  submitError.value = null
  lastAttemptAnswer.value = rawAnswer
  lastAttemptIsFlip.value = isFlip

  try {
    const response = await submitQuestionAnswer(
      requestProjectId,
      requestQuestionId,
      rawAnswer,
      Math.min(86400, Math.floor((performance.now() - questionStarted) / 1000)),
    )
    if (
      isUnmounted ||
      requestSeq !== submitRequestSeq ||
      props.projectId !== requestProjectId ||
      props.session !== requestSession ||
      currentQuestionId.value !== requestQuestionId
    ) {
      return
    }

    if (isFlip) {
      cardPreviews.value = {
        ...cardPreviews.value,
        [requestQuestionId]: response,
      }
      showSource.value = false
      return
    }

    const prevPreview = cardPreviews.value[requestQuestionId]
    const mergedResponse: AnswerResponse = prevPreview
      ? {
          ...response,
          answer: response.answer || prevPreview.answer,
          source: response.source || prevPreview.source,
          location: response.location || prevPreview.location,
        }
      : response

    if (prevPreview) {
      const nextPreviews = { ...cardPreviews.value }
      delete nextPreviews[requestQuestionId]
      cardPreviews.value = nextPreviews
    }

    records.value = {
      ...records.value,
      [requestQuestionId]: {
        submitted: rawAnswer,
        revealedOnly: rawAnswer.length === 0,
        response: mergedResponse,
      },
    }
    showSource.value = false
    emit('answered', {
      questionId: requestQuestionId,
      correct: mergedResponse.correct,
    })
  } catch (err: unknown) {
    if (
      isUnmounted ||
      requestSeq !== submitRequestSeq ||
      props.projectId !== requestProjectId ||
      props.session !== requestSession ||
      currentQuestionId.value !== requestQuestionId
    ) {
      return
    }
    if (isUnauthorizedError(err)) {
      emit('unauthorized', getErrorMessage(err, '登录状态已失效，请重新登录'))
      return
    }
    submitError.value = getErrorMessage(
      err,
      isFlip ? '翻面失败，请重试' : '提交失败，请重试',
    )
  } finally {
    if (requestSeq === submitRequestSeq) {
      setSubmitting(false)
    }
  }
}

function selectSingleOption(option: string): void {
  if (currentRecord.value || submitting.value) return
  selectedSingle.value = option
}

function toggleMultiOption(option: string): void {
  if (currentRecord.value || submitting.value) return
  if (selectedMulti.value.includes(option)) {
    selectedMulti.value = selectedMulti.value.filter((item) => item !== option)
  } else {
    selectedMulti.value = [...selectedMulti.value, option]
  }
}

function selectJudgeOption(choice: '是' | '否'): void {
  if (currentRecord.value || submitting.value) return
  selectedJudge.value = choice
}

function handleSubmitCurrent(): void {
  if (!canSubmitCurrent.value) return
  switch (currentKind.value) {
    case 'cloze':
    case 'short':
      void sendAnswer(answerInput.value.trim())
      return
    case 'single':
      void sendAnswer(selectedSingle.value)
      return
    case 'multi':
      void sendAnswer(JSON.stringify(selectedMulti.value))
      return
    case 'judge':
      void sendAnswer(selectedJudge.value)
      return
    case 'card':
      return
  }
}

function handleRevealAnswer(): void {
  if (currentRecord.value || submitting.value || currentKind.value === 'card') {
    return
  }
  void sendAnswer('')
}

function handleFlipCard(): void {
  if (
    currentRecord.value ||
    currentCardPreview.value ||
    submitting.value ||
    currentKind.value !== 'card'
  ) {
    return
  }
  void sendAnswer(CARD_FLIP_TOKEN, { isFlip: true })
}

function handleCardSelfEval(
  token: typeof CARD_KNOWN_TOKEN | typeof CARD_AGAIN_TOKEN,
): void {
  if (
    currentRecord.value ||
    !currentCardPreview.value ||
    submitting.value ||
    currentKind.value !== 'card'
  ) {
    return
  }
  void sendAnswer(token)
}

function handleRetrySubmit(): void {
  if (lastAttemptAnswer.value === null) return
  void sendAnswer(lastAttemptAnswer.value, { isFlip: lastAttemptIsFlip.value })
}

function handleRedoCurrent(): void {
  const id = currentQuestionId.value
  if (!id || submitting.value) return
  const nextRecords = { ...records.value }
  delete nextRecords[id]
  records.value = nextRecords

  if (cardPreviews.value[id]) {
    const nextPreviews = { ...cardPreviews.value }
    delete nextPreviews[id]
    cardPreviews.value = nextPreviews
  }

  resetDraftInputs()
  submitError.value = null
  lastAttemptAnswer.value = null
  lastAttemptIsFlip.value = false
  showSource.value = false
}

function handleExit(): void {
  if (cannotExit.value) return
  emit('exit')
}

function handleRetryWrong(): void {
  if (cannotExit.value) return
  emit('retry-wrong', sessionSummary.value.wrongIds)
}

function handleRestart(): void {
  if (cannotExit.value) return
  emit('restart')
}

function goPrev(): void {
  if (submitting.value) return
  if (currentIndex.value > minIndex.value) {
    currentIndex.value -= 1
  }
}

function goNext(): void {
  if (submitting.value) return
  if (currentIndex.value + 1 < totalCount.value) {
    currentIndex.value += 1
  } else {
    finished.value = true
  }
}
</script>

<template>
  <section class="practice-section" aria-label="答题练习">
    <div class="practice-header">
      <button
        type="button"
        class="back-btn"
        :disabled="cannotExit"
        @click="handleExit"
      >
        <ChevronLeft :size="16" />
        <span>返回</span>
      </button>

      <span class="practice-progress-label">
        {{ session.title }} ·
        {{
          finished
            ? '已完成'
            : `${Math.min(currentIndex + 1, totalCount)} / ${totalCount}`
        }}
      </span>

      <button
        v-if="!finished && currentQuestion"
        type="button"
        class="star-icon-btn"
        :class="{ starred: currentQuestion.star }"
        :disabled="Boolean(starringQuestionId)"
        :aria-label="currentQuestion.star ? '取消收藏' : '收藏本题'"
        @click="emit('toggle-star', currentQuestion.id)"
      >
        <Star
          :size="15"
          :fill="currentQuestion.star ? 'currentColor' : 'none'"
        />
        <span>{{ currentQuestion.star ? '已收藏' : '收藏' }}</span>
      </button>
      <span v-else style="width: 58px" />
    </div>

    <div class="progress-track" style="margin: 10px 0 14px">
      <div class="progress-fill" :style="{ width: `${progressPercent}%` }" />
    </div>

    <!-- Empty session guard -->
    <div v-if="totalCount === 0" class="card state-card">
      <div class="state-icon">
        <AlertCircle :size="24" />
      </div>
      <h2 class="state-title">当前没有可练习的题目</h2>
      <p class="state-desc">可以切换其他章节或项目继续刷题。</p>
      <button
        type="button"
        class="btn btn-primary"
        :disabled="cannotExit"
        @click="handleExit"
      >
        返回首页
      </button>
    </div>

    <!-- Session completion summary -->
    <div v-else-if="finished" class="card state-card">
      <div class="state-icon">
        <Trophy :size="24" />
      </div>
      <h2 class="state-title">本轮练习完成</h2>
      <p class="state-desc">
        已完成「{{ session.title }}」，进度已实时保存到服务端。
      </p>

      <div class="summary-stats">
        <div class="summary-cell">
          <div class="summary-num">{{ sessionSummary.answeredCount }}</div>
          <div class="summary-label">本轮作答</div>
        </div>
        <div class="summary-cell">
          <div class="summary-num" style="color: var(--success)">
            {{ sessionSummary.correctCount }}
          </div>
          <div class="summary-label">回答正确</div>
        </div>
        <div class="summary-cell">
          <div class="summary-num" style="color: var(--danger)">
            {{ sessionSummary.wrongCount }}
          </div>
          <div class="summary-label">错题 / 不会</div>
        </div>
      </div>

      <button
        v-if="sessionSummary.wrongIds.length > 0"
        type="button"
        class="btn btn-primary btn-block"
        :disabled="cannotExit"
        @click="handleRetryWrong"
      >
        <RotateCcw :size="16" />
        <span>错题重练（{{ sessionSummary.wrongIds.length }} 题）</span>
      </button>

      <div class="practice-nav-row" style="width: 100%">
        <button
          type="button"
          class="btn btn-secondary"
          :disabled="cannotExit"
          @click="handleRestart"
        >
          <RefreshCw :size="15" />
          <span>再练一轮</span>
        </button>
        <button
          type="button"
          class="btn"
          :class="
            sessionSummary.wrongIds.length > 0 ? 'btn-secondary' : 'btn-primary'
          "
          :disabled="cannotExit"
          @click="handleExit"
        >
          返回首页
        </button>
      </div>
    </div>

    <!-- Active question card -->
    <template v-else-if="currentQuestion">
      <article class="card practice-card">
        <div class="practice-meta-row">
          <div class="meta-left">
            <span class="pill pill-muted">{{ currentChapterTitle }}</span>
            <span v-if="currentKind !== 'cloze'" class="pill pill-muted">
              {{ currentKindLabel }}
            </span>
          </div>
          <div class="question-tags">
            <span v-if="currentQuestion.wrong" class="pill pill-red">错题</span>
            <span v-else-if="currentQuestion.done" class="pill pill-green">
              已掌握
            </span>
            <span v-else class="pill pill-muted">未作答</span>
          </div>
        </div>

        <p class="question-stem">
          <span>{{ currentQuestion.before }}</span>
          <span class="blank-slot" :class="blankSlotClass">
            {{ blankDisplayText }}
          </span>
          <span>{{ currentQuestion.after }}</span>
        </p>

        <!-- Before answer is submitted -->
        <template v-if="!currentRecord">
          <!-- Cloze (original flow) -->
          <input
            v-if="currentKind === 'cloze'"
            v-model="answerInput"
            type="text"
            class="answer-input"
            placeholder="请输入填空答案..."
            autocomplete="off"
            :disabled="submitting"
            @keydown.enter.prevent="handleSubmitCurrent"
          />

          <!-- Single choice -->
          <template v-else-if="currentKind === 'single'">
            <div
              v-if="currentOptions.length > 0"
              class="option-list"
              role="radiogroup"
              aria-label="单选题选项"
            >
              <button
                v-for="(opt, idx) in currentOptions"
                :key="`${idx}-${opt}`"
                type="button"
                class="choice-btn option-btn"
                :class="{ selected: selectedSingle === opt }"
                role="radio"
                :aria-checked="selectedSingle === opt"
                :disabled="submitting"
                @click="selectSingleOption(opt)"
              >
                <span class="option-index">{{ optionLabel(idx) }}</span>
                <span class="option-text">{{ opt }}</span>
              </button>
            </div>
            <p v-else class="mode-hint">暂无可选项，可点击“不会，看答案”。</p>
          </template>

          <!-- Multi choice (distinct characters) -->
          <template v-else-if="currentKind === 'multi'">
            <p class="mode-hint">
              请勾选原答案包含的所有不同字符（不计顺序）
            </p>
            <div
              v-if="currentOptions.length > 0"
              class="multi-grid"
              role="group"
              aria-label="多选题选项"
            >
              <button
                v-for="(opt, idx) in currentOptions"
                :key="`${idx}-${opt}`"
                type="button"
                class="choice-btn multi-chip"
                :class="{ selected: selectedMulti.includes(opt) }"
                role="checkbox"
                :aria-checked="selectedMulti.includes(opt)"
                :disabled="submitting"
                @click="toggleMultiOption(opt)"
              >
                <span class="multi-box" aria-hidden="true">
                  {{ selectedMulti.includes(opt) ? '✓' : '' }}
                </span>
                <span class="option-text">{{ opt }}</span>
              </button>
            </div>
            <p v-else class="mode-hint">暂无可选项，可点击“不会，看答案”。</p>
          </template>

          <!-- Judge (proposal + 是 / 否) -->
          <template v-else-if="currentKind === 'judge'">
            <div class="proposal-box">
              <span class="proposal-label">拟填</span>
              <span class="proposal-value">
                {{ currentProposal || '（空）' }}
              </span>
            </div>
            <p class="mode-hint">判断拟填内容是否与原文一致</p>
            <div class="judge-grid" role="radiogroup" aria-label="判断正误">
              <button
                type="button"
                class="choice-btn judge-btn"
                :class="{ selected: selectedJudge === '是' }"
                role="radio"
                :aria-checked="selectedJudge === '是'"
                :disabled="submitting"
                @click="selectJudgeOption('是')"
              >
                是
              </button>
              <button
                type="button"
                class="choice-btn judge-btn"
                :class="{ selected: selectedJudge === '否' }"
                role="radio"
                :aria-checked="selectedJudge === '否'"
                :disabled="submitting"
                @click="selectJudgeOption('否')"
              >
                否
              </button>
            </div>
          </template>

          <!-- Short answer -->
          <template v-else-if="currentKind === 'short'">
            <p class="mode-hint">请写出原文缺失部分</p>
            <textarea
              v-model="answerInput"
              class="answer-input answer-textarea"
              rows="3"
              placeholder="请输入原文缺失部分..."
              autocomplete="off"
              :disabled="submitting"
              @keydown.ctrl.enter.prevent="handleSubmitCurrent"
              @keydown.meta.enter.prevent="handleSubmitCurrent"
            ></textarea>
          </template>

          <!-- Flashcard (flip first, then self-evaluate) -->
          <template v-else-if="currentKind === 'card'">
            <p v-if="!currentCardPreview" class="mode-hint">
              先回忆空白处内容，再翻面核对参考答案
            </p>
            <div
              v-else
              class="card-back-box"
              role="region"
              aria-label="背诵卡参考答案"
            >
              <div class="card-back-head">参考答案（未记录成绩，请自评）</div>
              <div class="answer-reveal-line">
                参考答案：<span class="answer-reveal-value">{{
                  currentCardPreview.answer || '（空）'
                }}</span>
              </div>
              <div class="source-panel">
                <div
                  v-if="currentCardPreview.location"
                  class="source-location"
                >
                  <MapPin :size="13" />
                  <span>{{ currentCardPreview.location }}</span>
                </div>
                <p class="source-text">
                  <template v-if="cardPreviewSourceSegments.length > 0">
                    <template
                      v-for="(seg, idx) in cardPreviewSourceSegments"
                      :key="idx"
                    >
                      <mark v-if="seg.highlight" class="source-highlight">{{
                        seg.text
                      }}</mark>
                      <template v-else>{{ seg.text }}</template>
                    </template>
                  </template>
                  <template v-else>暂无原文摘录</template>
                </p>
              </div>
            </div>
          </template>

          <div v-if="submitError" class="inline-error" role="alert">
            <span>{{ submitError }}</span>
            <button
              type="button"
              class="btn btn-secondary btn-sm"
              :disabled="submitting"
              @click="handleRetrySubmit"
            >
              重试
            </button>
          </div>

          <!-- Action buttons for card -->
          <template v-if="currentKind === 'card'">
            <button
              v-if="!currentCardPreview"
              type="button"
              class="btn btn-primary btn-block"
              :disabled="submitting"
              @click="handleFlipCard"
            >
              <RefreshCw v-if="submitting" :size="15" class="spin" />
              <span>{{ submitting ? '翻面中...' : '翻面查看答案' }}</span>
            </button>
            <div v-else class="action-row">
              <button
                type="button"
                class="btn btn-secondary"
                :disabled="submitting"
                @click="handleCardSelfEval(CARD_AGAIN_TOKEN)"
              >
                <RefreshCw
                  v-if="submitting && lastAttemptAnswer === CARD_AGAIN_TOKEN"
                  :size="15"
                  class="spin"
                />
                <XCircle v-else :size="15" />
                <span>{{
                  submitting && lastAttemptAnswer === CARD_AGAIN_TOKEN
                    ? '提交中...'
                    : '没记住，再练'
                }}</span>
              </button>
              <button
                type="button"
                class="btn btn-primary"
                :disabled="submitting"
                @click="handleCardSelfEval(CARD_KNOWN_TOKEN)"
              >
                <RefreshCw
                  v-if="submitting && lastAttemptAnswer === CARD_KNOWN_TOKEN"
                  :size="15"
                  class="spin"
                />
                <CheckCircle2 v-else :size="15" />
                <span>{{
                  submitting && lastAttemptAnswer === CARD_KNOWN_TOKEN
                    ? '提交中...'
                    : '记住了'
                }}</span>
              </button>
            </div>
          </template>

          <!-- Action buttons for cloze / single / multi / judge / short -->
          <div v-else class="action-row">
            <button
              type="button"
              class="btn btn-secondary"
              :disabled="submitting"
              @click="handleRevealAnswer"
            >
              不会，看答案
            </button>
            <button
              type="button"
              class="btn btn-primary"
              :disabled="!canSubmitCurrent"
              @click="handleSubmitCurrent"
            >
              <RefreshCw v-if="submitting" :size="15" class="spin" />
              <span>{{ submitting ? '提交中...' : '提交答案' }}</span>
            </button>
          </div>
        </template>

        <!-- Feedback & source excerpt after answer is submitted -->
        <template v-else>
          <div class="feedback-box" :class="feedbackKind" role="status">
            <div class="feedback-head">
              <CheckCircle2 v-if="feedbackKind === 'correct'" :size="18" />
              <XCircle v-else-if="feedbackKind === 'wrong'" :size="18" />
              <AlertCircle v-else :size="18" />
              <span v-if="feedbackKind === 'correct'">
                {{ currentKind === 'card' ? '已标记为记住' : '回答正确' }}
              </span>
              <span v-else-if="feedbackKind === 'wrong'">
                {{
                  currentKind === 'card'
                    ? '已标记为再练，已记入错题'
                    : '回答有误，已记入错题'
                }}
              </span>
              <span v-else>已查看答案，已记入错题</span>
            </div>

            <div
              v-if="currentKind === 'judge' && currentProposal"
              class="answer-reveal-line"
            >
              拟填内容：<span>{{ currentProposal }}</span>
            </div>

            <div
              v-if="feedbackKind === 'wrong' && submittedAnswerDisplay"
              class="answer-reveal-line"
            >
              你的答案：<span>{{ submittedAnswerDisplay }}</span>
            </div>

            <div class="answer-reveal-line">
              参考答案：<span class="answer-reveal-value">{{
                currentRecord.response.answer
              }}</span>
            </div>

            <div
              style="
                display: flex;
                align-items: center;
                gap: 8px;
                flex-wrap: wrap;
              "
            >
              <button
                type="button"
                class="btn btn-secondary btn-sm"
                @click="showSource = !showSource"
              >
                <FileText :size="14" />
                <span>{{ showSource ? '收起原文' : '查看原文' }}</span>
              </button>
              <button
                v-if="!currentRecord.response.correct"
                type="button"
                class="btn btn-ghost btn-sm"
                @click="handleRedoCurrent"
              >
                <RotateCcw :size="14" />
                <span>{{ redoButtonLabel }}</span>
              </button>
            </div>

            <div v-if="showSource" class="source-panel">
              <div
                v-if="currentRecord.response.location"
                class="source-location"
              >
                <MapPin :size="13" />
                <span>{{ currentRecord.response.location }}</span>
              </div>
              <p class="source-text">
                <template v-if="recordSourceSegments.length > 0">
                  <template
                    v-for="(seg, idx) in recordSourceSegments"
                    :key="idx"
                  >
                    <mark v-if="seg.highlight" class="source-highlight">{{
                      seg.text
                    }}</mark>
                    <template v-else>{{ seg.text }}</template>
                  </template>
                </template>
                <template v-else>暂无原文摘录</template>
              </p>
            </div>
          </div>

          <div class="practice-nav-row">
            <button
              type="button"
              class="btn btn-secondary"
              :disabled="currentIndex <= minIndex"
              @click="goPrev"
            >
              上一题
            </button>
            <button type="button" class="btn btn-primary" @click="goNext">
              <span>{{
                currentIndex + 1 < totalCount ? '下一题' : '完成练习'
              }}</span>
              <ArrowRight :size="16" />
            </button>
          </div>
        </template>
      </article>
    </template>
  </section>
</template>

<style scoped>
.practice-card {
  min-width: 0;
}

.meta-left {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  min-width: 0;
}

.question-stem {
  overflow-wrap: anywhere;
  word-break: break-word;
}

.blank-slot {
  max-width: 100%;
  overflow-wrap: anywhere;
  word-break: break-word;
}

.blank-slot.proposal {
  border-color: var(--primary, var(--accent, #2563eb));
  background: var(--primary-soft, rgba(37, 99, 235, 0.08));
}

.blank-slot.preview {
  background: var(--highlight-bg, #fef08a);
  color: var(--highlight-text, #713f12);
}

.mode-hint {
  margin: 0 0 10px;
  font-size: 13px;
  line-height: 1.5;
  color: var(--text-muted, var(--muted, #64748b));
  overflow-wrap: anywhere;
}

.option-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
  margin-bottom: 12px;
  width: 100%;
}

.choice-btn {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
  min-height: 44px;
  padding: 10px 12px;
  box-sizing: border-box;
  border: 1px solid var(--border, #e2e8f0);
  border-radius: 10px;
  background: var(--surface, var(--card-bg, #ffffff));
  color: var(--text, var(--fg, inherit));
  font: inherit;
  font-size: 14px;
  line-height: 1.45;
  text-align: left;
  cursor: pointer;
  transition:
    border-color 0.15s ease,
    background-color 0.15s ease,
    box-shadow 0.15s ease;
}

.choice-btn:hover:not(:disabled) {
  border-color: var(--primary, var(--accent, #2563eb));
}

.choice-btn.selected {
  border-color: var(--primary, var(--accent, #2563eb));
  background: var(--primary-soft, rgba(37, 99, 235, 0.1));
  box-shadow: 0 0 0 1px var(--primary, var(--accent, #2563eb));
}

.choice-btn:disabled {
  opacity: 0.6;
  cursor: not-allowed;
}

.option-btn {
  width: 100%;
}

.option-index {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
  width: 24px;
  height: 24px;
  border-radius: 999px;
  border: 1px solid var(--border, #cbd5e1);
  font-size: 12px;
  font-weight: 600;
  color: var(--text-muted, var(--muted, #475569));
}

.choice-btn.selected .option-index {
  border-color: var(--primary, var(--accent, #2563eb));
  background: var(--primary, var(--accent, #2563eb));
  color: #ffffff;
}

.option-text {
  flex: 1;
  min-width: 0;
  white-space: normal;
  overflow-wrap: anywhere;
  word-break: break-word;
}

.multi-grid {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 12px;
  width: 100%;
}

.multi-chip {
  flex: 0 1 auto;
  max-width: 100%;
  min-width: 56px;
  padding: 8px 12px;
  gap: 8px;
}

.multi-box {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
  width: 18px;
  height: 18px;
  border-radius: 4px;
  border: 1.5px solid var(--border, #cbd5e1);
  font-size: 12px;
  font-weight: 700;
  line-height: 1;
}

.multi-chip.selected .multi-box {
  border-color: var(--primary, var(--accent, #2563eb));
  background: var(--primary, var(--accent, #2563eb));
  color: #ffffff;
}

.proposal-box {
  display: flex;
  align-items: baseline;
  gap: 8px;
  flex-wrap: wrap;
  width: 100%;
  box-sizing: border-box;
  margin-bottom: 10px;
  padding: 10px 12px;
  border-radius: 10px;
  border: 1px dashed var(--border, #cbd5e1);
  background: var(--surface-muted, var(--bg-subtle, #f8fafc));
}

.proposal-label {
  flex-shrink: 0;
  font-size: 12px;
  font-weight: 600;
  color: var(--text-muted, var(--muted, #64748b));
}

.proposal-value {
  min-width: 0;
  font-size: 15px;
  font-weight: 600;
  overflow-wrap: anywhere;
  word-break: break-word;
}

.judge-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
  margin-bottom: 12px;
  width: 100%;
}

.judge-btn {
  justify-content: center;
  width: 100%;
  font-weight: 600;
  text-align: center;
}

.answer-textarea {
  width: 100%;
  min-width: 0;
  min-height: 88px;
  box-sizing: border-box;
  resize: vertical;
  font: inherit;
  line-height: 1.5;
}

.card-back-box {
  display: flex;
  flex-direction: column;
  gap: 8px;
  margin-bottom: 12px;
  padding: 12px;
  box-sizing: border-box;
  border-radius: 10px;
  border: 1px solid var(--border, #e2e8f0);
  background: var(--surface-muted, var(--bg-subtle, #f8fafc));
}

.card-back-head {
  font-size: 13px;
  font-weight: 600;
  color: var(--text-muted, var(--muted, #475569));
}

.source-text {
  overflow-wrap: anywhere;
  word-break: break-word;
  white-space: pre-wrap;
}

.source-highlight {
  background: var(--highlight-bg, #fef08a);
  color: var(--highlight-text, #713f12);
  padding: 0 3px;
  border-radius: 4px;
  font-weight: 600;
}

@media (max-width: 360px) {
  .action-row {
    gap: 8px;
  }

  .action-row .btn {
    min-width: 0;
    padding-left: 10px;
    padding-right: 10px;
    white-space: normal;
  }

  .multi-chip {
    min-width: 48px;
    padding: 8px 10px;
  }
}
</style>
