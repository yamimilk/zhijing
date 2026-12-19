<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import {
  AlertCircle,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  ClipboardCheck,
  FileText,
  RefreshCw,
} from '@lucide/vue'
import {
  fetchDocumentExam,
  getErrorMessage,
  importDocumentExam,
  isAbortError,
  isUnauthorizedError,
} from '../api'
import type {
  ExamAnalysisItem,
  ExamAnalysisResponse,
  ExamDocType,
  SourceDocumentItem,
} from '../types'

const props = defineProps<{
  projectId: string
  document: SourceDocumentItem | null
  triggerSeq: number
}>()

const emit = defineEmits<{
  (e: 'close'): void
  (e: 'imported', payload: { documentId: string; filename: string; count: number }): void
  (e: 'unauthorized', message: string): void
}>()

interface TypeMeta {
  label: string
  pillClass: string
  desc: string
}

const EXAM_TYPE_META: Record<ExamDocType, TypeMeta> = {
  material: {
    label: '学习资料',
    pillClass: 'pill-muted',
    desc: '识别为普通学习资料，可按常规原文片段执行规则抽题、AI 生成或手工圈选。',
  },
  exam: {
    label: '纯试卷（无答案）',
    pillClass: 'pill-amber',
    desc: '识别到试卷题目结构，但未匹配到明确参考答案（缺答案或重复编号不会自动猜测）。',
  },
  exam_with_answers: {
    label: '含答案试卷',
    pillClass: 'pill-green',
    desc: '已识别试卷题目并匹配原文参考答案，请核对题干和答案。',
  },
  bank: {
    label: '题库',
    pillClass: 'pill-green',
    desc: '已识别题库条目与原文答案，请核对题干和答案。',
  },
}

const DEFAULT_VISIBLE_COUNT = 5
const QUESTION_COLLAPSE_LEN = 160
const ANSWER_COLLAPSE_LEN = 140

const loading = ref(false)
const importing = ref(false)
const error = ref<string | null>(null)
const notice = ref<string | null>(null)
const analysis = ref<ExamAnalysisResponse | null>(null)
const importedCount = ref<number | null>(null)

const answerFilter = ref<'all' | 'answered' | 'unanswered'>('all')
const showAllItems = ref(false)
const expandedQuestions = ref<Record<number, boolean>>({})
const expandedAnswers = ref<Record<number, boolean>>({})

let loadSeq = 0
let controller: AbortController | null = null
let isUnmounted = false

function normalizeType(raw: unknown): ExamDocType {
  if (raw === 'material' || raw === 'exam' || raw === 'exam_with_answers' || raw === 'bank') {
    return raw
  }
  return 'material'
}

function normalizeItems(raw: unknown): ExamAnalysisItem[] {
  if (!Array.isArray(raw)) return []
  const list: ExamAnalysisItem[] = []
  for (const entry of raw) {
    if (!entry || typeof entry !== 'object') continue
    const rec = entry as Record<string, unknown>
    const title = typeof rec.title === 'string' ? rec.title.trim() : ''
    const question = typeof rec.question === 'string' ? rec.question.trim() : ''
    const answer = typeof rec.answer === 'string' ? rec.answer.trim() : ''
    if (!question) continue
    list.push({
      title: title || `第 ${list.length + 1} 题`,
      question,
      answer,
    })
  }
  return list
}

const typeMeta = computed<TypeMeta>(() => {
  const docType = analysis.value?.type ?? 'material'
  return EXAM_TYPE_META[docType]
})

const items = computed<ExamAnalysisItem[]>(() => analysis.value?.items ?? [])

const answeredCount = computed<number>(() =>
  items.value.reduce((acc, item) => acc + (item.answer ? 1 : 0), 0),
)

const unansweredCount = computed<number>(() =>
  Math.max(0, items.value.length - answeredCount.value),
)

const canImport = computed<boolean>(
  () =>
    Boolean(props.document) &&
    !analysis.value?.imported && importedCount.value === null && answeredCount.value > 0 &&
    analysis.value?.type !== 'material' &&
    items.value.length > 0,
)

const indexedItems = computed(() =>
  items.value.map((item, idx) => ({ item, index: idx })),
)

const filteredItems = computed(() => {
  if (answerFilter.value === 'answered') {
    return indexedItems.value.filter((entry) => Boolean(entry.item.answer))
  }
  if (answerFilter.value === 'unanswered') {
    return indexedItems.value.filter((entry) => !entry.item.answer)
  }
  return indexedItems.value
})

const visibleItems = computed(() => {
  if (showAllItems.value || filteredItems.value.length <= DEFAULT_VISIBLE_COUNT) {
    return filteredItems.value
  }
  return filteredItems.value.slice(0, DEFAULT_VISIBLE_COUNT)
})

const hiddenCount = computed(() =>
  Math.max(0, filteredItems.value.length - visibleItems.value.length),
)

function resetViewState(): void {
  error.value = null
  notice.value = null
  analysis.value = null
  importedCount.value = null
  answerFilter.value = 'all'
  showAllItems.value = false
  expandedQuestions.value = {}
  expandedAnswers.value = {}
}

async function runAnalyze(): Promise<void> {
  const pid = props.projectId
  const doc = props.document
  controller?.abort()
  controller = null

  if (!pid || !doc) {
    resetViewState()
    loading.value = false
    return
  }

  const seq = ++loadSeq
  controller = new AbortController()
  loading.value = true
  error.value = null
  notice.value = null
  importedCount.value = null
  answerFilter.value = 'all'
  showAllItems.value = false
  expandedQuestions.value = {}
  expandedAnswers.value = {}

  try {
    const res = await fetchDocumentExam(pid, doc.id, controller.signal)
    if (seq !== loadSeq || isUnmounted) return
    analysis.value = {
      version: res.version, imported: res.imported,
      type: normalizeType(res?.type),
      items: normalizeItems(res?.items),
    }
  } catch (err: unknown) {
    if (seq !== loadSeq || isUnmounted || isAbortError(err)) return
    if (isUnauthorizedError(err)) {
      emit('unauthorized', getErrorMessage(err, '登录状态已失效，请重新登录'))
      return
    }
    analysis.value = null
    error.value = getErrorMessage(err, '试卷与题库识别失败，请重试')
  } finally {
    if (seq === loadSeq && !isUnmounted) {
      loading.value = false
    }
  }
}

async function handleConfirmImport(): Promise<void> {
  const pid = props.projectId
  const doc = props.document
  if (!pid || !doc || importing.value || loading.value || !canImport.value) return

  const reqSeq = loadSeq
  importing.value = true
  error.value = null
  notice.value = null

  try {
    const res = await importDocumentExam(pid, doc.id, analysis.value!.version)
    if (isUnmounted || reqSeq !== loadSeq) return
    const count = typeof res?.count === 'number' && Number.isFinite(res.count) ? res.count : 0
    importedCount.value = count
    notice.value =
      count > 0
        ? `已确认导入 ${count} 道题目，工作台已同步刷新`
        : '导入完成，本次未新增待审核题目（可能已导入或无可用答案）'
    emit('imported', {
      documentId: doc.id,
      filename: doc.filename,
      count,
    })
  } catch (err: unknown) {
    if (isUnmounted || reqSeq !== loadSeq || isAbortError(err)) return
    if (isUnauthorizedError(err)) {
      emit('unauthorized', getErrorMessage(err, '登录状态已失效，请重新登录'))
      return
    }
    error.value = getErrorMessage(err, '导入待审核队列失败，请重试')
  } finally {
    if (!isUnmounted) {
      importing.value = false
    }
  }
}

function isLongText(text: string, limit: number): boolean {
  return text.length > limit
}

function displayText(text: string, limit: number, expanded: boolean): string {
  if (expanded || text.length <= limit) return text
  return `${text.slice(0, limit).trimEnd()}…`
}

function toggleQuestionExpand(idx: number): void {
  expandedQuestions.value = {
    ...expandedQuestions.value,
    [idx]: !expandedQuestions.value[idx],
  }
}

function toggleAnswerExpand(idx: number): void {
  expandedAnswers.value = {
    ...expandedAnswers.value,
    [idx]: !expandedAnswers.value[idx],
  }
}

watch(
  () => [props.projectId, props.document?.id ?? '', props.triggerSeq] as const,
  ([pid, docId]) => {
    if (!pid || !docId) {
      loadSeq += 1
      controller?.abort()
      controller = null
      loading.value = false
      resetViewState()
      return
    }
    void runAnalyze()
  },
  { immediate: true },
)

onBeforeUnmount(() => {
  isUnmounted = true
  loadSeq += 1
  controller?.abort()
})
</script>

<template>
  <section
    v-if="document"
    class="card studio-card exam-preview-card"
    aria-label="文档分类与试卷题库导入预览"
  >
    <div class="exam-head">
      <div class="exam-head-main">
        <div class="exam-title-row">
          <FileText :size="15" class="exam-head-icon" />
          <h3 class="section-title">文档识别与导入预览</h3>
        </div>
        <div class="studio-location exam-filename">
          {{ document.filename }} · v{{ document.version }}
        </div>
      </div>
      <div class="exam-head-actions">
        <button
          type="button"
          class="btn btn-ghost btn-sm"
          :disabled="loading || importing"
          aria-label="重新识别文档"
          @click="void runAnalyze()"
        >
          <RefreshCw :size="13" :class="{ spin: loading }" />
          <span>重试</span>
        </button>
        <button
          type="button"
          class="btn btn-ghost btn-sm"
          :disabled="importing"
          @click="emit('close')"
        >
          关闭
        </button>
      </div>
    </div>

    <div v-if="loading" class="exam-state-row" role="status">
      <RefreshCw :size="16" class="spin exam-head-icon" />
      <span>正在识别文档分类与题目结构...</span>
    </div>

    <div v-else-if="error && !analysis" class="inline-error" role="alert">
      <span class="exam-err-inline">
        <AlertCircle :size="14" />
        <span>{{ error }}</span>
      </span>
      <button type="button" class="btn btn-ghost btn-sm" @click="void runAnalyze()">
        重试
      </button>
    </div>

    <template v-else-if="analysis">
      <div v-if="error" class="inline-error" role="alert">
        <span>{{ error }}</span>
        <button type="button" class="btn btn-ghost btn-sm" @click="error = null">
          关闭
        </button>
      </div>

      <div v-if="notice" class="inline-notice" role="status">
        <span>{{ notice }}</span>
        <button type="button" class="btn btn-ghost btn-sm" @click="notice = null">
          关闭
        </button>
      </div>

      <!-- Classification & summary pills -->
      <div class="exam-summary-box">
        <div class="studio-counts-row">
          <span class="pill" :class="typeMeta.pillClass">
            分类：{{ typeMeta.label }}
          </span>
          <span v-if="items.length > 0" class="pill pill-muted">
            识别 {{ items.length }} 题
          </span>
          <span v-if="answeredCount > 0" class="pill pill-green">
            含答案 {{ answeredCount }}
          </span>
          <span v-if="unansweredCount > 0" class="pill pill-amber">
            无答案 {{ unansweredCount }}
          </span>
          <span v-if="importedCount !== null" class="pill pill-green">
            <CheckCircle2 :size="11" />
            <span>已导入 {{ importedCount }} 题</span>
          </span>
        </div>
        <p class="exam-type-desc">{{ typeMeta.desc }}</p>
        <p v-if="analysis.imported">该版本已经导入，请在题库中核对。</p>
        <p v-if="document?.parseStatus === 'needs_review'">扫描或存疑资料导入后会挂起。请对照原件核对片段、解除冲突，再重新开启审核。</p>
      </div>

      <!-- Confirm import CTA -->
      <div v-if="canImport" class="exam-import-bar">
        <button
          type="button"
          class="btn btn-primary btn-block"
          :disabled="importing || loading"
          :aria-busy="importing"
          @click="void handleConfirmImport()"
        >
          <RefreshCw v-if="importing" :size="15" class="spin" />
          <ClipboardCheck v-else :size="15" />
          <span>
            {{
              importing
                ? '正在导入待审核队列...'
                : answeredCount > 0
                  ? `确认导入（含答案 ${answeredCount} / 共 ${items.length} 题）`
                  : `确认导入（共 ${items.length} 题）`
            }}
          </span>
        </button>
        <div v-if="unansweredCount > 0" class="studio-location">
          只导入有明确原文答案的题目。缺答案或编号重复的题目仅供预览。
        </div>
      </div>

      <!-- Preview list -->
      <template v-if="items.length > 0">
        <div
          v-if="answeredCount > 0 && unansweredCount > 0"
          class="chip-scroll"
          role="group"
          aria-label="预览条目筛选"
        >
          <button
            type="button"
            class="chip"
            :class="{ active: answerFilter === 'all' }"
            @click="answerFilter = 'all'; showAllItems = false"
          >
            全部 ({{ items.length }})
          </button>
          <button
            type="button"
            class="chip"
            :class="{ active: answerFilter === 'answered' }"
            @click="answerFilter = 'answered'; showAllItems = false"
          >
            含答案 ({{ answeredCount }})
          </button>
          <button
            type="button"
            class="chip"
            :class="{ active: answerFilter === 'unanswered' }"
            @click="answerFilter = 'unanswered'; showAllItems = false"
          >
            无答案 ({{ unansweredCount }})
          </button>
        </div>

        <div class="exam-item-list">
          <article
            v-for="entry in visibleItems"
            :key="`${entry.index}-${entry.item.title}`"
            class="studio-item exam-preview-item"
          >
            <div class="question-row-top">
              <div class="question-tags">
                <span class="pill pill-muted">#{{ entry.index + 1 }}</span>
                <span class="exam-item-title">{{ entry.item.title }}</span>
              </div>
              <span
                class="pill"
                :class="entry.item.answer ? 'pill-green' : 'pill-amber'"
              >
                {{ entry.item.answer ? '含答案' : '无答案' }}
              </span>
            </div>

            <div class="exam-field-block">
              <div class="exam-field-label">题干预览</div>
              <p class="exam-field-text">
                {{
                  displayText(
                    entry.item.question,
                    QUESTION_COLLAPSE_LEN,
                    Boolean(expandedQuestions[entry.index]),
                  )
                }}
              </p>
              <button
                v-if="isLongText(entry.item.question, QUESTION_COLLAPSE_LEN)"
                type="button"
                class="exam-expand-btn"
                @click="toggleQuestionExpand(entry.index)"
              >
                <ChevronDown v-if="expandedQuestions[entry.index]" :size="13" />
                <ChevronRight v-else :size="13" />
                <span>{{ expandedQuestions[entry.index] ? '收起题干' : '展开完整题干与背景' }}</span>
              </button>
            </div>

            <div v-if="entry.item.answer" class="exam-answer-box">
              <div class="exam-answer-label">参考答案（原文子串）</div>
              <p class="exam-field-text exam-answer-text">
                {{
                  displayText(
                    entry.item.answer,
                    ANSWER_COLLAPSE_LEN,
                    Boolean(expandedAnswers[entry.index]),
                  )
                }}
              </p>
              <button
                v-if="isLongText(entry.item.answer, ANSWER_COLLAPSE_LEN)"
                type="button"
                class="exam-expand-btn"
                @click="toggleAnswerExpand(entry.index)"
              >
                <ChevronDown v-if="expandedAnswers[entry.index]" :size="13" />
                <ChevronRight v-else :size="13" />
                <span>{{ expandedAnswers[entry.index] ? '收起答案' : '展开完整答案' }}</span>
              </button>
            </div>
            <div v-else class="exam-no-answer">
              未提取到明确参考答案（缺答案或重复编号，已留空）
            </div>
          </article>
        </div>

        <button
          v-if="hiddenCount > 0"
          type="button"
          class="btn btn-secondary btn-sm btn-block"
          @click="showAllItems = true"
        >
          展开其余 {{ hiddenCount }} 题（共 {{ filteredItems.length }} 题）
        </button>
        <button
          v-else-if="showAllItems && filteredItems.length > DEFAULT_VISIBLE_COUNT"
          type="button"
          class="btn btn-ghost btn-sm btn-block"
          @click="showAllItems = false"
        >
          收起预览列表
        </button>
      </template>
    </template>
  </section>
</template>

<style scoped>
.exam-preview-card {
  border-color: var(--border-strong);
}

.exam-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px;
}

.exam-head-main {
  min-width: 0;
  flex: 1;
}

.exam-title-row {
  display: flex;
  align-items: center;
  gap: 6px;
}

.exam-head-icon {
  color: var(--primary);
  flex-shrink: 0;
}

.exam-filename {
  margin-top: 2px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.exam-head-actions {
  display: flex;
  align-items: center;
  gap: 2px;
  flex-shrink: 0;
}

.exam-state-row {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 10px 12px;
  border-radius: var(--radius-sm);
  background: var(--bg-subtle);
  color: var(--text-sub);
  font-size: 13px;
}

.exam-err-inline {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}

.exam-summary-box {
  padding: 10px 12px;
  border-radius: var(--radius-sm);
  background: var(--bg-subtle);
  border: 1px solid var(--border);
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.exam-type-desc {
  margin: 0;
  font-size: 12px;
  line-height: 1.5;
  color: var(--text-sub);
}

.exam-import-bar {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.exam-item-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.exam-preview-item {
  gap: 6px;
}

.exam-item-title {
  font-size: 13px;
  font-weight: 700;
  color: var(--text-main);
  word-break: break-word;
}

.exam-field-block {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.exam-field-label {
  font-size: 11px;
  font-weight: 600;
  color: var(--text-muted);
}

.exam-field-text {
  margin: 0;
  font-size: 13px;
  line-height: 1.6;
  color: var(--text-main);
  white-space: pre-wrap;
  word-break: break-word;
}

.exam-answer-box {
  padding: 8px 10px;
  border-radius: var(--radius-sm);
  background: var(--success-bg);
  border: 1px solid #bfe6d2;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.exam-answer-label {
  font-size: 11px;
  font-weight: 700;
  color: var(--success);
}

.exam-answer-text {
  color: var(--text-main);
}

.exam-no-answer {
  padding: 6px 10px;
  border-radius: var(--radius-sm);
  background: var(--warning-bg);
  color: var(--warning);
  font-size: 12px;
  line-height: 1.45;
}

.exam-expand-btn {
  align-self: flex-start;
  display: inline-flex;
  align-items: center;
  gap: 3px;
  padding: 2px 4px;
  border-radius: 6px;
  font-size: 12px;
  font-weight: 600;
  color: var(--primary);
}

.exam-expand-btn:hover {
  background: var(--primary-soft);
}
</style>
