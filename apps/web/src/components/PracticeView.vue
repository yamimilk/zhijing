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
import type { AnswerResponse, PracticeSession, QuestionItem } from '../types'

interface SessionRecord {
  submitted: string
  revealedOnly: boolean
  response: AnswerResponse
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
const submitting = ref<boolean>(false)
const submitError = ref<string | null>(null)
const lastAttemptAnswer = ref<string | null>(null)
const showSource = ref<boolean>(false)
const records = ref<Record<string, SessionRecord>>({})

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

const currentChapterTitle = computed<string>(() => {
  const q = currentQuestion.value
  if (!q) return ''
  return props.chaptersById[q.chapterId] ?? '未分组章节'
})

const currentRecord = computed<SessionRecord | undefined>(() => {
  const id = currentQuestionId.value
  return id ? records.value[id] : undefined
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
  const typed = answerInput.value.trim()
  return typed.length > 0 ? typed : '______'
})

const blankSlotClass = computed<string>(() => {
  const rec = currentRecord.value
  if (!rec) return ''
  return rec.response.correct ? 'correct' : 'wrong'
})

const feedbackKind = computed<'correct' | 'wrong' | 'revealed'>(() => {
  const rec = currentRecord.value
  if (!rec) return 'revealed'
  if (rec.response.correct) return 'correct'
  return rec.revealedOnly ? 'revealed' : 'wrong'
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
    answerInput.value = ''
    submitError.value = null
    lastAttemptAnswer.value = null
    showSource.value = false
  },
)

onBeforeUnmount(() => {
  isUnmounted = true
  submitRequestSeq += 1
  setSubmitting(false)
})

watch(currentQuestionId, () => {
  const rec = currentRecord.value
  answerInput.value = rec ? rec.submitted : ''
  submitError.value = null
  lastAttemptAnswer.value = null
  showSource.value = false
})

async function sendAnswer(rawAnswer: string): Promise<void> {
  const q = currentQuestion.value
  if (!q || submitting.value) return

  const requestSeq = ++submitRequestSeq
  const requestProjectId = props.projectId
  const requestSession = props.session
  const requestQuestionId = q.id

  setSubmitting(true)
  submitError.value = null
  lastAttemptAnswer.value = rawAnswer

  try {
    const response = await submitQuestionAnswer(
      requestProjectId,
      requestQuestionId,
      rawAnswer,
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
    records.value = {
      ...records.value,
      [requestQuestionId]: {
        submitted: rawAnswer,
        revealedOnly: rawAnswer.length === 0,
        response,
      },
    }
    emit('answered', {
      questionId: requestQuestionId,
      correct: response.correct,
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
    submitError.value = getErrorMessage(err, '提交失败，请重试')
  } finally {
    if (requestSeq === submitRequestSeq) {
      setSubmitting(false)
    }
  }
}

function handleSubmitInput(): void {
  if (currentRecord.value || submitting.value) return
  const trimmed = answerInput.value.trim()
  if (!trimmed) return
  void sendAnswer(trimmed)
}

function handleRevealAnswer(): void {
  if (currentRecord.value || submitting.value) return
  void sendAnswer('')
}

function handleRetrySubmit(): void {
  if (lastAttemptAnswer.value === null) return
  void sendAnswer(lastAttemptAnswer.value)
}

function handleRedoCurrent(): void {
  const id = currentQuestionId.value
  if (!id) return
  const next = { ...records.value }
  delete next[id]
  records.value = next
  answerInput.value = ''
  submitError.value = null
  lastAttemptAnswer.value = null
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
        {{ finished ? '已完成' : `${Math.min(currentIndex + 1, totalCount)} / ${totalCount}` }}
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
          :class="sessionSummary.wrongIds.length > 0 ? 'btn-secondary' : 'btn-primary'"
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
          <span class="pill pill-muted">{{ currentChapterTitle }}</span>
          <div class="question-tags">
            <span v-if="currentQuestion.wrong" class="pill pill-red">错题</span>
            <span v-else-if="currentQuestion.done" class="pill pill-green">已掌握</span>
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

        <!-- Input & submit before answer is revealed -->
        <template v-if="!currentRecord">
          <input
            v-model="answerInput"
            type="text"
            class="answer-input"
            placeholder="请输入填空答案..."
            autocomplete="off"
            :disabled="submitting"
            @keydown.enter.prevent="handleSubmitInput"
          />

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

          <div class="action-row">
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
              :disabled="submitting || answerInput.trim().length === 0"
              @click="handleSubmitInput"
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
              <span v-if="feedbackKind === 'correct'">回答正确</span>
              <span v-else-if="feedbackKind === 'wrong'">回答有误，已记入错题</span>
              <span v-else>已查看答案，已记入错题</span>
            </div>

            <div
              v-if="feedbackKind === 'wrong' && currentRecord.submitted"
              class="answer-reveal-line"
            >
              你的答案：<span>{{ currentRecord.submitted }}</span>
            </div>

            <div class="answer-reveal-line">
              参考答案：<span class="answer-reveal-value">{{
                currentRecord.response.answer
              }}</span>
            </div>

            <div style="display: flex; align-items: center; gap: 8px; flex-wrap: wrap">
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
                <span>重填本题</span>
              </button>
            </div>

            <div v-if="showSource" class="source-panel">
              <div v-if="currentRecord.response.location" class="source-location">
                <MapPin :size="13" />
                <span>{{ currentRecord.response.location }}</span>
              </div>
              <p class="source-text">
                {{ currentRecord.response.source || '暂无原文摘录' }}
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
