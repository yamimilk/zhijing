<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import {
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  FilePlus2,
  FileText,
  FileUp,
  FolderPlus,
  History,
  PauseCircle,
  RefreshCw,
  ShieldCheck,
  Sparkles,
  Trash2,
  XCircle,
} from '@lucide/vue'
import {
  ApiError,
  createReviewQuestion,
  createSourcePassage,
  createWorkspaceProject,
  deleteSourcePassage,
  deleteWorkspaceDocument,
  extractPassageCandidates,
  fetchLlmStatus,
  fetchWorkspaceDetail,
  fetchWorkspaceProjects,
  generatePassageCandidates,
  getErrorMessage,
  isAbortError,
  isUnauthorizedError,
  replaceWorkspaceDocument,
  transitionReviewQuestion,
  updatePassageConflict,
  uploadWorkspaceDocument,
} from '../api'
import type {
  LlmRejectedCandidate,
  LlmStatusResponse,
  ParseStatus,
  ReviewQuestionItem,
  ReviewQuestionStatus,
  SourceDocumentItem,
  SourcePassageItem,
  WorkspaceDetail,
  WorkspaceProjectSummary,
} from '../types'
import LearningPanel, { type QuestionKind } from './LearningPanel.vue'
import PersonalModels from './PersonalModels.vue'
import ManagePanel from './ManagePanel.vue'
import ExamImportPanel from './ExamImportPanel.vue'

const props = defineProps<{
  userId: string
  preferredId?: string
}>()

const emit = defineEmits<{
  (e: 'unauthorized', message: string): void
  (e: 'projects-changed', preferredProjectId?: string): void
  (e: 'open-practice', projectId: string): void
}>()

const workspaceProjects = ref<WorkspaceProjectSummary[]>([])
const selectedProjectId = ref<string>('')
const detail = ref<WorkspaceDetail | null>(null)
const loadingList = ref<boolean>(true)
const loadingDetail = ref<boolean>(false)
const busy = ref<boolean>(false)
const studioError = ref<string | null>(null)
const studioNotice = ref<string | null>(null)

// Create project form
const newProjectTitle = ref<string>('')
const newProjectDesc = ref<string>('')

// Create passage form
const chapterTitle = ref<string>('')
const passageLocation = ref<string>('')
const passageContent = ref<string>('')

// Manual cloze form
const manualPassageId = ref<string>('')
const manualKeypoint = ref<string>('')
const manualAnswerText = ref<string>('')
const manualReason = ref<string>('')

// Document upload & replace refs
const uploadInputRef = ref<HTMLInputElement | null>(null)
const replaceInputRef = ref<HTMLInputElement | null>(null)
const replacingDocId = ref<string | null>(null)
const examInspectDoc = ref<SourceDocumentItem | null>(null)
const examInspectSeq = ref<number>(0)

// Review filter & per-question notes / audit expansion
const statusFilter = ref<'all' | ReviewQuestionStatus>('all')
const noteByQuestion = ref<Record<string, string>>({})
const expandedAudit = ref<Record<string, boolean>>({})

// Learning management panel integration
const learningPanelRef = ref<InstanceType<typeof LearningPanel> | null>(null)
const learningBlockByQuestion = ref<Record<string, string[]>>({})
const formattingQuestionId = ref<string | null>(null)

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

function getQuestionKind(q: ReviewQuestionItem): QuestionKind {
  const raw = (q as ReviewQuestionItem & { kind?: unknown }).kind
  if (typeof raw === 'string' && raw in QUESTION_KIND_META) {
    return raw as QuestionKind
  }
  return 'cloze'
}

function getCombinedBlockReasons(q: ReviewQuestionItem): string[] {
  const base = Array.isArray(q.blockReasons) ? q.blockReasons : []
  const extra = learningBlockByQuestion.value[q.id] ?? []
  if (extra.length === 0) return base
  const merged = [...base]
  for (const reason of extra) {
    if (!merged.includes(reason)) {
      merged.push(reason)
    }
  }
  return merged
}

function isQuestionPublishable(q: ReviewQuestionItem): boolean {
  return q.publishable && (learningBlockByQuestion.value[q.id]?.length ?? 0) === 0
}

// PR09: AI generation status & results
interface LlmGenerateResultState {
  passageId: string
  chapterTitle: string
  model: string
  created: ReviewQuestionItem[]
  skipped: number
  rejected: LlmRejectedCandidate[]
  gapReason: string | null
}

const llmStatus = ref<LlmStatusResponse | null>(null)
const loadingLlmStatus = ref<boolean>(true)
const llmStatusError = ref<string | null>(null)
const generatingPassageId = ref<string | null>(null)
const lastLlmResult = ref<LlmGenerateResultState | null>(null)

const LLM_CONFIRM_STORAGE_PREFIX = 'zhijing:llm-confirmed-host:v1:'
const confirmedHostFallback = new Map<string, string>()

let loadSeq = 0
let formOwnerProjectId = ''
let controller: AbortController | null = null
let llmStatusSeq = 0
let llmStatusController: AbortController | null = null
let aiGenSeq = 0
let aiGenController: AbortController | null = null
let projectSwitchSeq = 0
let isUnmounted = false

const PARSE_STATUS_LABELS: Record<ParseStatus, string> = {
  parsed: '解析成功',
  needs_review: '待核查',
  failed: '解析失败',
}

const STATUS_LABELS: Record<ReviewQuestionStatus, string> = {
  draft: '草稿',
  pending_review: '待审核',
  approved: '已发布',
  rejected: '已驳回',
  suspended: '已挂起',
}

const filteredQuestions = computed<ReviewQuestionItem[]>(() => {
  const list = detail.value?.questions ?? []
  if (statusFilter.value === 'all') return list
  return list.filter((item) => item.status === statusFilter.value)
})

const aiGenerating = computed<boolean>(() => generatingPassageId.value !== null)

const aiUnavailableReason = computed<string | null>(() => {
  if (loadingLlmStatus.value && !llmStatus.value) {
    return '正在检查 AI 模型状态...'
  }
  if (llmStatusError.value && !llmStatus.value) {
    return llmStatusError.value
  }
  if (!llmStatus.value) {
    return 'AI 模型状态未就绪'
  }
  if (!llmStatus.value.configured) {
    return llmStatus.value.reason?.trim() || '服务端尚未配置 AI 模型'
  }
  if (!llmStatus.value.host) {
    return '模型接收方地址缺失'
  }
  return null
})

function getConfirmStorageKey(userId: string): string {
  return `${LLM_CONFIRM_STORAGE_PREFIX}${encodeURIComponent(userId)}`
}

function hasConfirmedHost(userId: string, host: string): boolean {
  const uid = userId.trim()
  if (!uid || !host) return false
  const key = getConfirmStorageKey(uid)
  try {
    return window.localStorage.getItem(key) === host
  } catch {
    return confirmedHostFallback.get(key) === host
  }
}

function markHostConfirmed(userId: string, host: string): void {
  const uid = userId.trim()
  if (!uid || !host) return
  const key = getConfirmStorageKey(uid)
  try {
    window.localStorage.setItem(key, host)
  } catch {
    confirmedHostFallback.set(key, host)
  }
}

function buildConfirmMessage(host: string, model: string, isHostChanged: boolean): string {
  const prefix = isHostChanged ? '模型接收方已变更。' : ''
  const modelHint = model ? `（模型：${model}）` : ''
  return `${prefix}所选片段原文会发送到 ${host}${modelHint}，确认继续吗？`
}

function isAiButtonDisabled(passage: SourcePassageItem): boolean {
  return (
    busy.value ||
    aiGenerating.value ||
    Boolean(passage.superseded) ||
    !llmStatus.value?.configured ||
    !llmStatus.value?.host
  )
}

function getAiButtonTitle(passage: SourcePassageItem): string {
  if (passage.superseded) {
    return '旧版原件片段已隔离，不可生成'
  }
  if (aiGenerating.value) {
    return 'AI 正在生成候选，请稍候'
  }
  if (aiUnavailableReason.value) {
    return aiUnavailableReason.value
  }
  return `使用 ${llmStatus.value?.model || 'AI 模型'} 生成挖空候选（接收方：${llmStatus.value?.host}）`
}

const selectedManualPassage = computed<SourcePassageItem | undefined>(() =>
  (detail.value?.passages ?? []).find((p) => p.id === manualPassageId.value),
)

const manualMatchInfo = computed(() => {
  const passage = selectedManualPassage.value
  const answer = manualAnswerText.value
  if (!passage || !answer) {
    return { valid: false, message: '', startOffset: -1, endOffset: -1 }
  }
  const first = passage.content.indexOf(answer)
  if (first < 0) {
    return {
      valid: false,
      message: '答案片段未在选定原文中逐字出现，无法出题',
      startOffset: -1,
      endOffset: -1,
    }
  }
  const second = passage.content.indexOf(answer, first + 1)
  if (second >= 0) {
    return {
      valid: false,
      message: '该片段在原文中出现多次，请补全更精确的答案区间',
      startOffset: -1,
      endOffset: -1,
    }
  }
  const startCodePoint = Array.from(passage.content.slice(0, first)).length
  const answerCodePoints = Array.from(answer).length
  const endCodePoint = startCodePoint + answerCodePoints
  return {
    valid: true,
    message: `已唯一回读原文区间 [${startCodePoint}, ${endCodePoint})`,
    startOffset: startCodePoint,
    endOffset: endCodePoint,
  }
})

function handleError(err: unknown, fallback: string): void {
  if (isAbortError(err)) return
  if (isUnauthorizedError(err)) {
    emit('unauthorized', getErrorMessage(err, '登录状态已失效，请重新登录'))
    return
  }
  studioError.value = getErrorMessage(err, fallback)
}

function resetProjectScopedForms(): void {
  chapterTitle.value = ''
  passageLocation.value = ''
  passageContent.value = ''
  manualPassageId.value = ''
  manualKeypoint.value = ''
  manualAnswerText.value = ''
  manualReason.value = ''
  statusFilter.value = 'all'
  noteByQuestion.value = {}
  expandedAudit.value = {}
  replacingDocId.value = null
  examInspectDoc.value = null
  lastLlmResult.value = null
  learningBlockByQuestion.value = {}
  formattingQuestionId.value = null
}

async function loadLlmStatus(): Promise<LlmStatusResponse | null> {
  const seq = ++llmStatusSeq
  llmStatusController?.abort()
  llmStatusController = new AbortController()
  loadingLlmStatus.value = true
  llmStatusError.value = null
  try {
    const res = await fetchLlmStatus(llmStatusController.signal, selectedProjectId.value)
    if (seq !== llmStatusSeq || isUnmounted) return null
    llmStatus.value = res
    return res
  } catch (err: unknown) {
    if (seq !== llmStatusSeq || isUnmounted || isAbortError(err)) return null
    if (isUnauthorizedError(err)) {
      emit('unauthorized', getErrorMessage(err, '登录状态已失效，请重新登录'))
      return null
    }
    llmStatus.value = null
    llmStatusError.value = getErrorMessage(err, 'AI 模型状态加载失败')
    return null
  } finally {
    if (seq === llmStatusSeq && !isUnmounted) {
      loadingLlmStatus.value = false
    }
  }
}

async function loadDetail(pid: string, silent = false): Promise<void> {
  const seq = ++loadSeq
  controller?.abort()
  controller = new AbortController()
  const switchedProject = Boolean(formOwnerProjectId && formOwnerProjectId !== pid)
  if (switchedProject) {
    projectSwitchSeq += 1
    resetProjectScopedForms()
    studioNotice.value = null
  }
  formOwnerProjectId = pid
  if (!silent) {
    if (detail.value?.project.id !== pid) {
      detail.value = null
    }
    loadingDetail.value = true
    studioError.value = null
  }
  try {
    const res = await fetchWorkspaceDetail(pid, controller.signal)
    if (seq !== loadSeq) return
    detail.value = res
    const hasManualDraft = Boolean(
      manualKeypoint.value.trim() || manualAnswerText.value || manualReason.value.trim(),
    )
    if (res.passages.length === 0) {
      manualPassageId.value = ''
    } else if (manualPassageId.value) {
      if (!res.passages.some((p) => p.id === manualPassageId.value)) {
        manualPassageId.value = hasManualDraft ? '' : (res.passages[0]?.id ?? '')
      }
    } else if (!hasManualDraft) {
      manualPassageId.value = res.passages[0]?.id ?? ''
    }
  } catch (err: unknown) {
    if (seq !== loadSeq) return
    if (!silent) {
      detail.value = null
    }
    handleError(err, '审核工作台数据加载失败')
  } finally {
    if (seq === loadSeq && !silent) {
      loadingDetail.value = false
    }
  }
}

async function loadProjects(preferredId?: string): Promise<void> {
  loadingList.value = true
  studioError.value = null
  try {
    const list = await fetchWorkspaceProjects()
    workspaceProjects.value = list
    const target =
      (preferredId && list.some((p) => p.id === preferredId) && preferredId) ||
      (selectedProjectId.value &&
        list.some((p) => p.id === selectedProjectId.value) &&
        selectedProjectId.value) ||
      list[0]?.id ||
      ''
    selectedProjectId.value = target
    if (target) {
      await loadDetail(target)
    } else {
      if (formOwnerProjectId) {
        projectSwitchSeq += 1
        resetProjectScopedForms()
        studioNotice.value = null
      }
      formOwnerProjectId = ''
      detail.value = null
    }
  } catch (err: unknown) {
    handleError(err, '个人项目列表加载失败')
  } finally {
    loadingList.value = false
  }
}

async function handleCreateProject(): Promise<void> {
  if (busy.value) return
  const title = newProjectTitle.value.trim()
  if (!title) {
    studioError.value = '请输入个人项目名称'
    return
  }
  busy.value = true
  studioError.value = null
  studioNotice.value = null
  try {
    const created = await createWorkspaceProject({
      title,
      description: newProjectDesc.value.trim(),
    })
    newProjectTitle.value = ''
    newProjectDesc.value = ''
    studioNotice.value = `已创建个人项目「${created.title}」`
    await loadProjects(created.id)
    emit('projects-changed')
  } catch (err: unknown) {
    handleError(err, '创建项目失败')
  } finally {
    busy.value = false
  }
}

function formatBytes(size: number): string {
  if (size < 1024) return `${size} B`
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`
  return `${(size / (1024 * 1024)).toFixed(2)} MB`
}

function openExamInspect(doc: SourceDocumentItem): void {
  examInspectDoc.value = doc
  examInspectSeq.value += 1
}

async function handleExamImported(payload: {
  documentId: string
  filename: string
  count: number
}): Promise<void> {
  const pid = detail.value?.project.id
  studioError.value = null
  studioNotice.value =
    payload.count > 0
      ? `已从「${payload.filename}」导入 ${payload.count} 道题目，请检查审核状态`
      : `「${payload.filename}」本次未新增待审核题目`
  if (pid && formOwnerProjectId === pid) {
    await loadDetail(pid)
    emit('projects-changed')
  }
}

async function handleDocumentFileSelected(event: Event): Promise<void> {
  const input = event.target as HTMLInputElement | null
  const file = input?.files?.[0]
  if (input) input.value = ''
  const pid = detail.value?.project.id
  if (!file || !pid || busy.value) return
  busy.value = true
  studioError.value = null
  studioNotice.value = null
  try {
    const res = await uploadWorkspaceDocument(pid, file)
    if (res.document.parseStatus === 'parsed') {
      studioNotice.value = `已上传并解析「${res.document.filename}」，生成 ${res.passages.length} 条只读原文片段`
    } else if (res.document.parseStatus === 'needs_review') {
      studioNotice.value = `「${res.document.filename}」已标记为待核查：${res.document.parseError}`
    } else {
      studioNotice.value = `「${res.document.filename}」解析失败已隔离：${res.document.parseError}`
    }
    if (formOwnerProjectId === pid) {
      await loadDetail(pid)
      if (res.document.parseStatus !== 'failed') {
        openExamInspect(res.document)
      }
    }
  } catch (err: unknown) {
    handleError(err, '资料上传解析失败')
  } finally {
    busy.value = false
  }
}

function triggerReplaceDocument(doc: SourceDocumentItem): void {
  if (busy.value) return
  replacingDocId.value = doc.id
  replaceInputRef.value?.click()
}

async function handleReplaceFileSelected(event: Event): Promise<void> {
  const input = event.target as HTMLInputElement | null
  const file = input?.files?.[0]
  if (input) input.value = ''
  const pid = detail.value?.project.id
  const docId = replacingDocId.value
  replacingDocId.value = null
  if (!file || !pid || !docId || busy.value) return
  busy.value = true
  studioError.value = null
  studioNotice.value = null
  try {
    const res = await replaceWorkspaceDocument(pid, docId, file)
    const suspendHint =
      res.suspendedCount && res.suspendedCount > 0
        ? `，已自动挂起 ${res.suspendedCount} 道旧版本题目`
        : ''
    studioNotice.value = `已替换为 v${res.document.version}（${PARSE_STATUS_LABELS[res.document.parseStatus]}，新增 ${res.passages.length} 条片段${suspendHint}）`
    if (formOwnerProjectId === pid) {
      lastLlmResult.value = null
      await loadDetail(pid)
      if (res.document.parseStatus !== 'failed') {
        openExamInspect(res.document)
      } else if (examInspectDoc.value?.id === docId) {
        examInspectDoc.value = null
      }
    }
    emit('projects-changed')
  } catch (err: unknown) {
    handleError(err, '替换资料失败')
  } finally {
    busy.value = false
  }
}

async function handleDeleteDocument(doc: SourceDocumentItem): Promise<void> {
  const pid = detail.value?.project.id
  if (!pid || busy.value) return
  busy.value = true
  studioError.value = null
  studioNotice.value = null
  try {
    const res = await deleteWorkspaceDocument(pid, doc.id)
    studioNotice.value = `已删除原件「${doc.filename}」并撤销 ${res.removedQuestions} 道依赖题目`
    if (formOwnerProjectId === pid) {
      if (examInspectDoc.value?.id === doc.id) {
        examInspectDoc.value = null
      }
      lastLlmResult.value = null
      await loadDetail(pid)
    }
    emit('projects-changed')
  } catch (err: unknown) {
    handleError(err, '删除原件失败')
  } finally {
    busy.value = false
  }
}

async function handleCreatePassage(): Promise<void> {
  const pid = detail.value?.project.id
  if (!pid || busy.value) return
  const chapter = chapterTitle.value.trim()
  const content = passageContent.value.trim()
  if (!chapter || !content) {
    studioError.value = '请填写章节名称和原文内容'
    return
  }
  busy.value = true
  studioError.value = null
  studioNotice.value = null
  try {
    const created = await createSourcePassage(pid, {
      chapterTitle: chapter,
      location: passageLocation.value.trim(),
      content,
    })
    chapterTitle.value = ''
    passageLocation.value = ''
    passageContent.value = ''
    manualPassageId.value = created.id
    studioNotice.value = '已保存只读原文片段，可执行规则抽题或手工圈选挖空'
    await loadDetail(pid)
  } catch (err: unknown) {
    handleError(err, '保存原文片段失败')
  } finally {
    busy.value = false
  }
}

async function handleExtract(passage: SourcePassageItem): Promise<void> {
  const pid = detail.value?.project.id
  if (!pid || busy.value) return
  busy.value = true
  studioError.value = null
  studioNotice.value = null
  try {
    const res = await extractPassageCandidates(pid, passage.id)
    if (res.gapReason) {
      studioNotice.value = res.gapReason
    } else {
      studioNotice.value = `规则抽取新增 ${res.created.length} 道候选（跳过重复 ${res.skipped} 道）`
    }
    await loadDetail(pid)
  } catch (err: unknown) {
    handleError(err, '规则抽取失败')
  } finally {
    busy.value = false
  }
}

async function handleGenerateAi(passage: SourcePassageItem): Promise<void> {
  const pid = detail.value?.project.id
  if (!pid || passage.superseded || busy.value || aiGenerating.value) return

  const status = llmStatus.value
  if (!status?.configured || !status.host) {
    studioError.value = aiUnavailableReason.value ?? 'AI 模型未配置，无法生成候选'
    return
  }

  let confirmedHost = status.host
  const uid = props.userId
  if (!hasConfirmedHost(uid, confirmedHost)) {
    let accepted = false
    try {
      accepted = window.confirm(buildConfirmMessage(confirmedHost, status.model, false))
    } catch (err: unknown) {
      handleError(err, '无法打开外发确认对话框')
      return
    }
    if (!accepted) {
      return
    }
    markHostConfirmed(uid, confirmedHost)
  }

  const switchSeq = projectSwitchSeq
  const reqSeq = ++aiGenSeq
  aiGenController = new AbortController()
  const currentController = aiGenController
  generatingPassageId.value = passage.id
  if (lastLlmResult.value?.passageId === passage.id) {
    lastLlmResult.value = null
  }
  studioError.value = null
  studioNotice.value = null

  const isActiveContext = (): boolean =>
    !isUnmounted &&
    formOwnerProjectId === pid &&
    selectedProjectId.value === pid &&
    projectSwitchSeq === switchSeq

  try {
    let allowHostRetry = true
    while (true) {
      try {
        const res = await generatePassageCandidates(
          pid,
          passage.id,
          { confirmedHost },
          currentController.signal,
        )
        if (!isActiveContext()) return

        const created = Array.isArray(res.created) ? res.created : []
        const rejected = Array.isArray(res.rejected) ? res.rejected : []
        const skipped = typeof res.skipped === 'number' ? res.skipped : 0
        const gapReason =
          typeof res.gapReason === 'string' && res.gapReason.trim().length > 0
            ? res.gapReason
            : null
        const model =
          typeof res.model === 'string' && res.model.trim().length > 0
            ? res.model
            : (llmStatus.value?.model ?? '')

        lastLlmResult.value = {
          passageId: passage.id,
          chapterTitle: passage.chapterTitle,
          model,
          created,
          skipped,
          rejected,
          gapReason,
        }

        if (gapReason) {
          studioNotice.value = gapReason
        } else {
          const rejectedHint = rejected.length > 0 ? `，拦截 ${rejected.length} 道` : ''
          studioNotice.value = `AI 生成新增 ${created.length} 道候选（跳过重复 ${skipped} 道${rejectedHint}）`
        }

        await loadDetail(pid)
        return
      } catch (err: unknown) {
        if (isAbortError(err)) return
        if (isUnauthorizedError(err)) {
          if (!isUnmounted) {
            handleError(err, '登录状态已失效，请重新登录')
          }
          return
        }
        if (!isActiveContext()) return

        if (err instanceof ApiError && err.status === 503) {
          studioError.value = getErrorMessage(err, 'AI 模型未配置，无法生成候选')
          await loadLlmStatus()
          return
        }

        if (err instanceof ApiError && err.status === 429) {
          studioError.value = getErrorMessage(err, '已有 AI 生成任务正在进行，请稍候再试')
          return
        }

        if (err instanceof ApiError && err.status === 409) {
          const freshStatus = await loadLlmStatus()
          if (!isActiveContext()) return

          if (!freshStatus) {
            if (llmStatusError.value) {
              studioError.value = getErrorMessage(err, '模型状态冲突，请刷新后重试')
            }
            return
          }

          if (!freshStatus.configured || !freshStatus.host) {
            studioError.value =
              freshStatus.reason?.trim() || getErrorMessage(err, 'AI 模型当前未配置')
            return
          }

          if (freshStatus.host !== confirmedHost) {
            if (!allowHostRetry) {
              studioError.value = getErrorMessage(err, '模型接收方持续变更，请稍后重试')
              return
            }
            allowHostRetry = false
            const nextHost = freshStatus.host
            let reconfirmed = false
            try {
              reconfirmed = window.confirm(
                buildConfirmMessage(nextHost, freshStatus.model, true),
              )
            } catch (confirmErr: unknown) {
              handleError(confirmErr, '无法打开外发确认对话框')
              return
            }
            if (!isActiveContext()) return
            if (!reconfirmed) {
              studioNotice.value = `模型接收方已变更为 ${nextHost}，已取消本次 AI 生成`
              return
            }
            markHostConfirmed(props.userId, nextHost)
            confirmedHost = nextHost
            continue
          }

          const conflictMsg = getErrorMessage(
            err,
            '原文片段在生成期间已发生变化，候选未入库，请核对后重试',
          )
          await loadDetail(pid)
          if (isActiveContext() && !studioError.value) {
            studioError.value = conflictMsg
          }
          return
        }

        handleError(err, 'AI 生成候选失败，请稍后重试')
        return
      }
    }
  } finally {
    if (reqSeq === aiGenSeq) {
      generatingPassageId.value = null
      if (aiGenController === currentController) {
        aiGenController = null
      }
    }
  }
}

async function handleToggleConflict(passage: SourcePassageItem): Promise<void> {
  const pid = detail.value?.project.id
  if (!pid || busy.value) return
  busy.value = true
  studioError.value = null
  studioNotice.value = null
  try {
    const nextConflict = !passage.hasConflict
    const res = await updatePassageConflict(pid, passage.id, {
      hasConflict: nextConflict,
      conflictNote: nextConflict ? '发现例外条款或版本冲突，待人工核对' : '',
    })
    studioNotice.value = nextConflict
      ? `已标记原文冲突，自动挂起 ${res.suspendedCount} 道关联题目`
      : '已解除原文冲突标记，可重新审核挂起题目'
    await loadDetail(pid)
    emit('projects-changed')
  } catch (err: unknown) {
    handleError(err, '更新冲突状态失败')
  } finally {
    busy.value = false
  }
}

async function handleDeletePassage(passage: SourcePassageItem): Promise<void> {
  const pid = detail.value?.project.id
  if (!pid || busy.value) return
  busy.value = true
  studioError.value = null
  studioNotice.value = null
  try {
    const res = await deleteSourcePassage(pid, passage.id)
    if (lastLlmResult.value?.passageId === passage.id) {
      lastLlmResult.value = null
    }
    studioNotice.value = `已删除原文并撤销 ${res.removedQuestions} 道依赖题目`
    await loadDetail(pid)
    emit('projects-changed')
  } catch (err: unknown) {
    handleError(err, '删除原文失败')
  } finally {
    busy.value = false
  }
}

async function handleCreateManualQuestion(): Promise<void> {
  const pid = detail.value?.project.id
  const match = manualMatchInfo.value
  if (!pid || !manualPassageId.value || !match.valid || busy.value) return
  const keypoint = manualKeypoint.value.trim()
  if (!keypoint) {
    studioError.value = '请填写考点名称'
    return
  }
  busy.value = true
  studioError.value = null
  studioNotice.value = null
  try {
    await createReviewQuestion(pid, {
      passageId: manualPassageId.value,
      keypointTitle: keypoint,
      startOffset: match.startOffset,
      endOffset: match.endOffset,
      reason: manualReason.value.trim(),
      submitForReview: true,
    })
    manualKeypoint.value = ''
    manualAnswerText.value = ''
    manualReason.value = ''
    studioNotice.value = '已创建并通过原文回读检查，进入待审核队列'
    await loadDetail(pid)
  } catch (err: unknown) {
    handleError(err, '创建题目失败')
  } finally {
    busy.value = false
  }
}

async function handleTransition(
  question: ReviewQuestionItem,
  action: 'submit' | 'approve' | 'reject' | 'suspend' | 'reopen',
): Promise<void> {
  const pid = detail.value?.project.id
  if (!pid || busy.value) return
  busy.value = true
  studioError.value = null
  studioNotice.value = null
  try {
    const note = (noteByQuestion.value[question.id] ?? '').trim()
    const updated = await transitionReviewQuestion(pid, question.id, {
      action,
      note,
      expectedVersion: question.version,
    })
    noteByQuestion.value[question.id] = ''
    studioNotice.value = `题目「${updated.keypointTitle}」状态已更新为：${STATUS_LABELS[updated.status]}`
    await loadDetail(pid)
    if (action === 'approve' || action === 'suspend') {
      emit('projects-changed')
    }
  } catch (err: unknown) {
    handleError(err, '审核状态变更失败')
  } finally {
    busy.value = false
  }
}

function toggleAudit(qid: string): void {
  expandedAudit.value = {
    ...expandedAudit.value,
    [qid]: !expandedAudit.value[qid],
  }
}

async function refreshManagedProjects(): Promise<void> {
  await loadProjects()
}

async function refreshModelChoices(): Promise<void> {
  await loadLlmStatus()
  handleLearningRefresh()
}

watch(() => props.preferredId, id => { if (id) void loadProjects(id) })
watch(selectedProjectId, () => { void loadLlmStatus() })

function handleLearningRefresh(): void {
  const pid = detail.value?.project.id
  if (!pid || formOwnerProjectId !== pid) return
  void loadDetail(pid, true)
}

function handleLearningUnauthorized(message: string): void {
  emit('unauthorized', message)
}

function handleLearningBlockers(blockers: Record<string, string[]>): void {
  learningBlockByQuestion.value = blockers
}

async function handleStudioQuestionFormat(
  question: ReviewQuestionItem,
  event: Event,
): Promise<void> {
  const select = event.target as HTMLSelectElement | null
  if (!select) return
  const prevKind = getQuestionKind(question)
  const rawNext = select.value
  const nextKind: QuestionKind =
    rawNext in QUESTION_KIND_META ? (rawNext as QuestionKind) : 'cloze'
  if (nextKind === prevKind) return
  if (question.status !== 'pending_review') {
    select.value = prevKind
    return
  }
  const panel = learningPanelRef.value
  if (!panel) {
    select.value = prevKind
    return
  }
  formattingQuestionId.value = question.id
  try {
    const ok = await panel.formatQuestion(question.id, nextKind)
    if (!ok) {
      select.value = prevKind
    }
  } finally {
    if (formattingQuestionId.value === question.id) {
      formattingQuestionId.value = null
    }
  }
}

watch(
  () => props.userId,
  (nextId, prevId) => {
    if (nextId !== prevId) {
      projectSwitchSeq += 1
      lastLlmResult.value = null
      void loadLlmStatus()
    }
  },
)

onMounted(() => {
  void loadProjects(props.preferredId)
  void loadLlmStatus()
})

onBeforeUnmount(() => {
  isUnmounted = true
  loadSeq += 1
  llmStatusSeq += 1
  aiGenSeq += 1
  projectSwitchSeq += 1
  controller?.abort()
  llmStatusController?.abort()
  aiGenController?.abort()
})
</script>

<template>
  <section class="studio-page" aria-label="考点抽取与审核工作台">
    <div v-if="studioNotice" class="inline-notice" role="status">
      <span>{{ studioNotice }}</span>
      <button type="button" class="btn btn-ghost btn-sm" @click="studioNotice = null">
        关闭
      </button>
    </div>

    <div v-if="studioError" class="inline-error" role="alert">
      <span>{{ studioError }}</span>
      <button type="button" class="btn btn-ghost btn-sm" @click="studioError = null">
        关闭
      </button>
    </div>

    <!-- Personal project selector & creator -->
    <section class="card studio-card" aria-label="个人项目">
      <div class="section-header">
        <h2 class="section-title">个人项目与审核流</h2>
        <span
          class="pill"
          :class="llmStatus?.configured ? 'pill-green' : 'pill-muted'"
        >
          {{
            loadingLlmStatus && !llmStatus
              ? '检查 AI 状态...'
              : llmStatus?.configured
                ? `AI 可用 · ${llmStatus.model || '已配置'}`
                : 'AI 未配置 · 规则校验'
          }}
        </span>
      </div>

      <div class="studio-llm-status-bar" role="status">
        <span v-if="llmStatus?.configured && llmStatus.host" class="studio-location">
          AI 接收方：{{ llmStatus.host }}（模型：{{ llmStatus.model }}）
        </span>
        <span v-else-if="aiUnavailableReason" class="studio-location">
          AI 生成不可用：{{ aiUnavailableReason }}
        </span>
        <button
          v-if="llmStatusError && !loadingLlmStatus"
          type="button"
          class="btn btn-ghost btn-sm"
          @click="void loadLlmStatus()"
        >
          <RefreshCw :size="13" />
          <span>重试状态</span>
        </button>
      </div>

      <div v-if="workspaceProjects.length > 0" class="chip-scroll" role="group" aria-label="选择个人项目">
        <button
          v-for="p in workspaceProjects"
          :key="p.id"
          type="button"
          class="chip"
          :class="{ active: p.id === selectedProjectId }"
          @click="selectedProjectId = p.id; void loadDetail(p.id)"
        >
          {{ p.title }}（已发布 {{ p.counts.approved }}）
        </button>
      </div>

      <form class="studio-form" @submit.prevent="handleCreateProject">
        <input
          v-model="newProjectTitle"
          type="text"
          class="answer-input"
          name="newProjectTitle"
          placeholder="新建个人项目名称（如：合成法规练习）"
          :disabled="busy"
        />
        <div class="studio-inline-row">
          <input
            v-model="newProjectDesc"
            type="text"
            class="answer-input"
            name="newProjectDesc"
            placeholder="项目说明（选填）"
            :disabled="busy"
          />
          <button type="submit" class="btn btn-primary btn-sm" :disabled="busy">
            <FolderPlus :size="15" />
            <span>新建项目</span>
          </button>
        </div>
      </form>
    </section>

    <ManagePanel
      v-show="!loadingList && !loadingDetail"
      :key="detail?.project.id ?? 'empty'"
      :detail="detail"
      @refresh="void refreshManagedProjects()"
      @projects="emit('projects-changed')"
      @models="void refreshModelChoices()"
    />
    <div v-if="loadingList || loadingDetail" class="card state-card">
      <div class="state-icon">
        <RefreshCw :size="20" class="spin" />
      </div>
      <p class="state-desc">正在加载审核工作台...</p>
    </div>

    <div v-else-if="!detail" class="card state-card">
      <div class="state-icon">
        <ShieldCheck :size="22" />
      </div>
      <h3 class="state-title">先创建一个个人项目</h3>
      <p class="state-desc">
        录入原文片段后可通过规则抽取、AI 生成或手工圈选生成挖空题，经程序回读核验与人工审核后发布到个人练习题库。
      </p>
    </div>

    <template v-else>
      <!-- Summary bar & quick jump to practice -->
      <section class="card studio-card">
        <div class="chapter-row">
          <div>
            <div class="kpi-label">当前审核项目</div>
            <h3 class="section-title" style="margin-top: 2px">{{ detail.project.title }}</h3>
          </div>
          <button
            type="button"
            class="btn btn-primary btn-sm"
            :disabled="detail.project.counts.approved === 0"
            @click="emit('open-practice', detail.project.id)"
          >
            <span>去练习 ({{ detail.project.counts.approved }})</span>
            <ArrowRight :size="14" />
          </button>
        </div>
        <div class="studio-counts-row">
          <span class="pill pill-muted">资料 {{ detail.documents.length }}</span>
          <span class="pill pill-muted">原文 {{ detail.passages.length }}</span>
          <span class="pill pill-amber">待审 {{ detail.project.counts.pending_review }}</span>
          <span class="pill pill-green">已发布 {{ detail.project.counts.approved }}</span>
          <span class="pill pill-red">挂起 {{ detail.project.counts.suspended }}</span>
        </div>
      </section>

      <!-- Learning management panel -->
      <!-- Document library upload & parser (P3-3) -->
      <section class="card studio-card" aria-label="资料库上传与解析">
        <div class="section-header">
          <h3 class="section-title">上传学习资料</h3>
          <span class="section-meta">TXT / MD / DOCX / PDF · ≤50MB</span>
        </div>

        <input
          ref="uploadInputRef"
          type="file"
          accept=".txt,.md,.markdown,.docx,.pdf"
          aria-label="上传学习资料文件"
          style="display: none"
          @change="handleDocumentFileSelected"
        />
        <input
          ref="replaceInputRef"
          type="file"
          accept=".txt,.md,.markdown,.docx,.pdf"
          aria-label="替换资料文件"
          style="display: none"
          @change="handleReplaceFileSelected"
        />

        <button
          type="button"
          class="btn btn-primary btn-block"
          :disabled="busy"
          @click="uploadInputRef?.click()"
        >
          <FileUp :size="15" />
          <span>上传并解析资料</span>
        </button>
        <div class="studio-location">
          原件按哈希冻结并存于本机私有目录（不提交 Git），单文件上限 50MB；扫描件 OCR 文本需人工确认后再入库发布，加密件与表格风险项自动隔离。
        </div>

        <div v-if="detail.documents.length > 0" class="studio-list">
          <article
            v-for="doc in detail.documents"
            :key="doc.id"
            class="studio-item"
          >
            <div class="question-row-top">
              <div class="question-tags">
                <span class="pill pill-muted">v{{ doc.version }}</span>
                <span
                  class="pill"
                  :class="{
                    'pill-green': doc.parseStatus === 'parsed',
                    'pill-amber': doc.parseStatus === 'needs_review',
                    'pill-red': doc.parseStatus === 'failed',
                  }"
                >
                  {{ PARSE_STATUS_LABELS[doc.parseStatus] }}
                </span>
                <span class="pill pill-muted">{{ formatBytes(doc.byteSize) }}</span>
              </div>
              <button
                type="button"
                class="btn btn-ghost btn-sm"
                :aria-label="`删除原件 ${doc.filename}`"
                :disabled="busy"
                @click="handleDeleteDocument(doc)"
              >
                <Trash2 :size="14" />
              </button>
            </div>
            <div class="studio-keypoint">{{ doc.filename }}</div>
            <div class="studio-location">
              哈希 {{ doc.fileHash.slice(0, 12) }} · 提取 {{ doc.passageCount }} 段 · 解析器 {{ doc.parserVersion }}
            </div>
            <div v-if="doc.parseError" class="studio-block-box" role="status">
              {{ doc.parseError }}
            </div>
            <div v-if="doc.parseStatus === 'needs_review'" class="studio-location">
              扫描件 OCR 或待核查文本需人工核对原文后再确认出题与发布。
            </div>
            <div class="studio-action-bar">
              <button
                v-if="doc.parseStatus !== 'failed'"
                type="button"
                class="btn btn-primary btn-sm"
                :disabled="busy"
                @click="openExamInspect(doc)"
              >
                <FileText :size="14" />
                <span>识别与导入</span>
              </button>
              <button
                type="button"
                class="btn btn-secondary btn-sm"
                :disabled="busy"
                @click="triggerReplaceDocument(doc)"
              >
                <RefreshCw :size="14" />
                <span>替换重试</span>
              </button>
            </div>
          </article>
        </div>
      </section>

      <ExamImportPanel
        :project-id="detail.project.id"
        :document="examInspectDoc"
        :trigger-seq="examInspectSeq"
        @close="examInspectDoc = null"
        @imported="void handleExamImported($event)"
        @unauthorized="handleLearningUnauthorized"
      />

      <!-- Add read-only source passage -->
      <PersonalModels :key="detail.project.id" :pid="detail.project.id" @changed="refreshModelChoices" />
      <LearningPanel
        :key="detail.project.id"
        ref="learningPanelRef"
        :project-id="detail.project.id"
        :passages="detail.passages"
        :questions="detail.questions"
        @refresh="handleLearningRefresh"
        @unauthorized="handleLearningUnauthorized"
        @blockers-changed="handleLearningBlockers"
      />

      <section class="card studio-card" aria-label="录入原文片段">
        <div class="section-header">
          <h3 class="section-title">1. 录入只读原文片段</h3>
          <span class="section-meta">逐字证据基线</span>
        </div>

        <form class="studio-form" @submit.prevent="handleCreatePassage">
          <div class="studio-inline-row">
            <input
              v-model="chapterTitle"
              type="text"
              class="answer-input"
              name="chapterTitle"
              placeholder="章节名称（如：期限规则）"
              :disabled="busy"
            />
            <input
              v-model="passageLocation"
              type="text"
              class="answer-input"
              name="passageLocation"
              placeholder="出处定位（选填）"
              :disabled="busy"
            />
          </div>
          <textarea
            v-model="passageContent"
            class="answer-input studio-textarea"
            name="passageContent"
            rows="3"
            placeholder="粘贴学习资料原文片段（支持【术语】、称为/是指定义、数量时限自动抽取，或后续手工圈选）..."
            :disabled="busy"
          />
          <button type="submit" class="btn btn-secondary btn-block" :disabled="busy">
            <FilePlus2 :size="15" />
            <span>保存原文片段</span>
          </button>
        </form>

        <div v-if="detail.passages.length > 0" class="studio-list">
          <article
            v-for="p in detail.passages"
            :key="p.id"
            class="studio-item"
          >
            <div class="question-row-top">
              <div class="question-tags">
                <span class="pill pill-muted">{{ p.chapterTitle }}</span>
                <span v-if="p.superseded" class="pill pill-red">旧版已隔离</span>
                <span v-else-if="p.hasConflict" class="pill pill-red">存在冲突</span>
                <span v-else class="pill pill-green">证据可用</span>
              </div>
              <button
                type="button"
                class="btn btn-ghost btn-sm"
                :aria-label="`删除原文 ${p.chapterTitle}`"
                :disabled="busy"
                @click="handleDeletePassage(p)"
              >
                <Trash2 :size="14" />
              </button>
            </div>
            <div class="studio-location">{{ p.location }}</div>
            <p class="studio-source-text">{{ p.content }}</p>
            <div class="studio-action-bar">
              <button
                type="button"
                class="btn btn-primary btn-sm"
                :disabled="busy || Boolean(p.superseded)"
                @click="handleExtract(p)"
              >
                <Sparkles :size="14" />
                <span>规则抽取候选</span>
              </button>
              <button
                type="button"
                class="btn btn-primary btn-sm"
                :disabled="isAiButtonDisabled(p)"
                :aria-busy="generatingPassageId === p.id"
                :title="getAiButtonTitle(p)"
                @click="handleGenerateAi(p)"
              >
                <RefreshCw v-if="generatingPassageId === p.id" :size="14" class="spin" />
                <Sparkles v-else :size="14" />
                <span>{{ generatingPassageId === p.id ? 'AI 生成中...' : 'AI 生成' }}</span>
              </button>
              <button
                type="button"
                class="btn btn-secondary btn-sm"
                :disabled="busy || Boolean(p.superseded)"
                @click="handleToggleConflict(p)"
              >
                <AlertTriangle :size="14" />
                <span>{{ p.superseded ? '已由新版替代' : p.hasConflict ? '解除冲突' : '标记冲突' }}</span>
              </button>
            </div>
            <div
              v-if="aiUnavailableReason && !p.superseded"
              class="studio-location studio-llm-hint"
            >
              AI 生成已禁用：{{ aiUnavailableReason }}
            </div>
            <div
              v-if="lastLlmResult && lastLlmResult.passageId === p.id"
              class="studio-llm-result"
              role="status"
              aria-label="AI 生成与校验结果"
            >
              <div class="question-row-top">
                <div class="question-tags">
                  <span class="pill pill-muted">AI 生成结果</span>
                  <span v-if="lastLlmResult.model" class="pill pill-muted">
                    {{ lastLlmResult.model }}
                  </span>
                </div>
                <button
                  type="button"
                  class="btn btn-ghost btn-sm"
                  @click="lastLlmResult = null"
                >
                  关闭
                </button>
              </div>
              <div class="studio-counts-row">
                <span
                  class="pill"
                  :class="lastLlmResult.created.length > 0 ? 'pill-green' : 'pill-muted'"
                >
                  新建 {{ lastLlmResult.created.length }}
                </span>
                <span class="pill pill-muted">跳过 {{ lastLlmResult.skipped }}</span>
                <span
                  class="pill"
                  :class="lastLlmResult.rejected.length > 0 ? 'pill-red' : 'pill-muted'"
                >
                  拦截 {{ lastLlmResult.rejected.length }}
                </span>
              </div>
              <div v-if="lastLlmResult.gapReason" class="studio-block-box">
                {{ lastLlmResult.gapReason }}
              </div>
              <div v-if="lastLlmResult.created.length > 0" class="studio-llm-section">
                <div class="studio-llm-section-title">
                  已入库审核结果（{{ lastLlmResult.created.length }}）
                </div>
                <ul class="studio-audit-list studio-llm-list">
                  <li v-for="item in lastLlmResult.created" :key="item.id">
                    <strong>{{ item.keypointTitle }}</strong>（{{ item.answer }}）·
                    {{ STATUS_LABELS[item.status] ?? item.status }} ·
                    {{ item.publishable ? '回读通过' : '发布受阻' }}
                    <span v-if="item.blockReasons && item.blockReasons.length > 0">
                      （{{ item.blockReasons.join('；') }}）
                    </span>
                  </li>
                </ul>
              </div>
              <div v-if="lastLlmResult.rejected.length > 0" class="studio-llm-section">
                <div class="studio-llm-section-title">
                  被拦截候选（{{ lastLlmResult.rejected.length }}）
                </div>
                <ul class="studio-audit-list studio-llm-list">
                  <li
                    v-for="(item, idx) in lastLlmResult.rejected"
                    :key="`${idx}-${item.answer}`"
                  >
                    <strong>{{ item.answer || '（无效候选）' }}</strong>：{{ item.reason }}
                  </li>
                </ul>
              </div>
            </div>
          </article>
        </div>
      </section>

      <!-- Manual cloze creator with live verbatim verification -->
      <section v-if="detail.passages.length > 0" class="card studio-card" aria-label="手工圈选出题">
        <div class="section-header">
          <h3 class="section-title">2. 手工圈选原文出题</h3>
          <span class="section-meta">程序逐字回读</span>
        </div>

        <form class="studio-form" @submit.prevent="handleCreateManualQuestion">
          <select
            v-model="manualPassageId"
            class="answer-input"
            aria-label="选择原文片段"
            :disabled="busy"
          >
            <option value="" disabled>请选择原文片段</option>
            <option v-for="p in detail.passages" :key="p.id" :value="p.id">
              {{ p.chapterTitle }} · {{ p.content.slice(0, 24) }}
            </option>
          </select>
          <div class="studio-inline-row">
            <input
              v-model="manualKeypoint"
              type="text"
              class="answer-input"
              name="manualKeypoint"
              placeholder="考点名称"
              :disabled="busy"
            />
            <input
              v-model="manualAnswerText"
              type="text"
              class="answer-input"
              name="manualAnswerText"
              placeholder="精确挖空答案原文"
              :disabled="busy"
            />
          </div>
          <input
            v-model="manualReason"
            type="text"
            class="answer-input"
            name="manualReason"
            placeholder="入选理由（选填）"
            :disabled="busy"
          />
          <div
            v-if="manualMatchInfo.message"
            class="studio-verify-hint"
            :class="{ ok: manualMatchInfo.valid, bad: !manualMatchInfo.valid }"
          >
            {{ manualMatchInfo.message }}
          </div>
          <button
            type="submit"
            class="btn btn-secondary btn-block"
            :disabled="busy || !manualMatchInfo.valid || !manualKeypoint.trim()"
          >
            <span>生成并提交待审核</span>
          </button>
        </form>
      </section>

      <!-- Review queue & state machine -->
      <section class="card studio-card" aria-label="审核队列">
        <div class="section-header">
          <h3 class="section-title">3. 审核与发布队列</h3>
          <span class="section-meta">{{ filteredQuestions.length }} 题</span>
        </div>

        <div class="chip-scroll" role="group" aria-label="审核状态筛选">
          <button
            type="button"
            class="chip"
            :class="{ active: statusFilter === 'all' }"
            @click="statusFilter = 'all'"
          >
            全部 ({{ detail.questions.length }})
          </button>
          <button
            v-for="st in (['pending_review', 'approved', 'draft', 'suspended', 'rejected'] as ReviewQuestionStatus[])"
            :key="st"
            type="button"
            class="chip"
            :class="{ active: statusFilter === st }"
            @click="statusFilter = st"
          >
            {{ STATUS_LABELS[st] }} ({{ detail.project.counts[st] }})
          </button>
        </div>

        <div v-if="filteredQuestions.length === 0" class="state-desc" style="padding: 12px 0">
          当前筛选下暂无候选题目。
        </div>

        <div v-else class="studio-list">
          <article
            v-for="q in filteredQuestions"
            :key="q.id"
            class="studio-item"
          >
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
                  {{ STATUS_LABELS[q.status] }}
                </span>
                <span class="pill pill-muted">v{{ q.version }}</span>
                <span class="pill pill-muted">
                  {{ QUESTION_KIND_META[getQuestionKind(q)].label }}
                </span>
              </div>
              <span class="pill" :class="isQuestionPublishable(q) ? 'pill-green' : 'pill-red'">
                {{ isQuestionPublishable(q) ? '回读通过' : '发布受阻' }}
              </span>
            </div>

            <div class="studio-keypoint">{{ q.keypointTitle }}</div>
            <p class="studio-preview">
              <span>{{ q.before }}</span>
              <mark class="studio-highlight">{{ q.answer }}</mark>
              <span>{{ q.after }}</span>
              <span v-if="q.options?.length"><br />备选项 · {{ q.options.join('、') }}</span>
              <span v-if="q.proposal"><br />判断拟填 · {{ q.proposal }}</span>
            </p>
            <div class="studio-kind-row">
              <label class="studio-location" :for="`studio-kind-${q.id}`">题型</label>
              <select
                :id="`studio-kind-${q.id}`"
                class="answer-input studio-kind-select"
                :value="getQuestionKind(q)"
                :disabled="
                  busy ||
                  formattingQuestionId === q.id ||
                  q.status !== 'pending_review'
                "
                :aria-label="`切换题目 ${q.keypointTitle} 的题型`"
                @change="handleStudioQuestionFormat(q, $event)"
              >
                <option v-for="k in QUESTION_KIND_LIST" :key="k" :value="k">
                  {{ QUESTION_KIND_META[k].label }} · {{ QUESTION_KIND_META[k].desc }}
                </option>
              </select>
              <span v-if="q.status !== 'pending_review'" class="studio-location">
                仅待审可切
              </span>
            </div>
            <div v-if="q.reason" class="studio-location">入选理由：{{ q.reason }}</div>
            <div v-if="getCombinedBlockReasons(q).length > 0" class="studio-block-box" role="alert">
              拦截原因：{{ getCombinedBlockReasons(q).join('；') }}
            </div>

            <input
              v-model="noteByQuestion[q.id]"
              type="text"
              class="answer-input studio-note-input"
              placeholder="审核备注或争议说明（选填）"
              :disabled="busy"
            />

            <div class="studio-action-bar">
              <button
                v-if="q.status === 'draft'"
                type="button"
                class="btn btn-primary btn-sm"
                :disabled="busy"
                @click="handleTransition(q, 'submit')"
              >
                <span>提交审核</span>
              </button>
              <button
                v-if="q.status === 'pending_review'"
                type="button"
                class="btn btn-primary btn-sm"
                :disabled="busy || !isQuestionPublishable(q)"
                @click="handleTransition(q, 'approve')"
              >
                <CheckCircle2 :size="14" />
                <span>通过发布</span>
              </button>
              <button
                v-if="q.status === 'pending_review' || q.status === 'draft'"
                type="button"
                class="btn btn-secondary btn-sm"
                :disabled="busy"
                @click="handleTransition(q, 'reject')"
              >
                <XCircle :size="14" />
                <span>驳回</span>
              </button>
              <button
                v-if="q.status === 'approved' || q.status === 'pending_review'"
                type="button"
                class="btn btn-secondary btn-sm"
                :disabled="busy"
                @click="handleTransition(q, 'suspend')"
              >
                <PauseCircle :size="14" />
                <span>挂起争议</span>
              </button>
              <button
                v-if="q.status === 'rejected' || q.status === 'suspended'"
                type="button"
                class="btn btn-secondary btn-sm"
                :disabled="busy"
                @click="handleTransition(q, 'reopen')"
              >
                <span>重新开启</span>
              </button>
              <button
                type="button"
                class="btn btn-ghost btn-sm"
                @click="toggleAudit(q.id)"
              >
                <History :size="14" />
                <span>日志 ({{ q.auditLogs.length }})</span>
              </button>
            </div>

            <ul v-if="expandedAudit[q.id]" class="studio-audit-list">
              <li v-for="log in q.auditLogs" :key="log.id">
                <strong>{{ log.action }}</strong>：{{ log.fromStatus }} → {{ log.toStatus }}
                <span v-if="log.note">（{{ log.note }}）</span>
              </li>
            </ul>
          </article>
        </div>
      </section>
    </template>
  </section>
</template>

<style scoped>
.studio-llm-status-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 10px;
  max-width: 100%;
  overflow-wrap: anywhere;
  word-break: break-word;
}

.studio-llm-hint {
  margin-top: 6px;
  overflow-wrap: anywhere;
  word-break: break-word;
}

.studio-llm-result {
  margin-top: 10px;
  padding: 10px;
  border-radius: 10px;
  border: 1px solid rgba(148, 163, 184, 0.35);
  background: rgba(148, 163, 184, 0.08);
  display: flex;
  flex-direction: column;
  gap: 8px;
  box-sizing: border-box;
  max-width: 100%;
  min-width: 0;
  overflow-wrap: anywhere;
  word-break: break-word;
}

.studio-llm-section {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 0;
}

.studio-llm-section-title {
  font-size: 12px;
  font-weight: 600;
  opacity: 0.85;
}

.studio-llm-list {
  margin: 0;
  padding-left: 16px;
  overflow-wrap: anywhere;
  word-break: break-word;
}

.studio-llm-list li {
  line-height: 1.5;
  overflow-wrap: anywhere;
  word-break: break-word;
}

.studio-kind-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  margin-top: 6px;
  max-width: 100%;
  min-width: 0;
}

.studio-kind-select {
  flex: 1 1 180px;
  min-width: 0;
  max-width: 100%;
  box-sizing: border-box;
}
</style>
