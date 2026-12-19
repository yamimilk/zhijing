<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from 'vue'
import PersonalModels from './PersonalModels.vue'
import type {
  QuestionKind,
  ReviewQuestionItem,
  ReviewQuestionStatus,
  WorkspaceDetail,
  WorkspaceProjectSummary,
} from '../types'

interface ExportBankItem {
  passageId: string
  quote: string
  startOffset: number
  endOffset: number
  chapterTitle: string
  keypointTitle: string
  kind?: string
  reason: string
}

interface ExportBankResponse {
  items: ExportBankItem[]
}

interface ImportBankError {
  row: number
  error: string
}

interface ImportBankResponse {
  count: number
  errors: ImportBankError[]
}

interface ModelProfile {
  id: string
  title: string
  model: string
  host: string
  configured: boolean
}

interface ModelsConfigResponse {
  profiles: ModelProfile[]
  generate: string
  review: string
}

interface ProbeResponse {
  ok: boolean
}

type SectionKey = 'project' | 'bank' | 'archived' | 'models'

const props = withDefaults(
  defineProps<{
    detail?: WorkspaceDetail | null
  }>(),
  {
    detail: null,
  },
)

const emit = defineEmits<{
  (e: 'refresh'): void
  (e: 'projects'): void
  (e: 'models'): void
}>()

// 面板与子区块折叠状态
const panelOpen = ref(true)
const openSections = reactive<Record<SectionKey, boolean>>({
  project: false,
  bank: false,
  archived: props.detail === null,
  models: false,
})

function toggleSection(key: SectionKey): void {
  const next = !openSections[key]
  openSections[key] = next
  if (next && key === 'archived' && !archivedLoaded.value && !archivedLoading.value) {
    void loadArchivedProjects()
  }
  if (next && key === 'models' && !modelsLoaded.value && !modelsLoading.value) {
    void loadModelsConfig()
  }
}

// 通用同源 JSON 请求封装，统一提取服务端 { error }
async function requestJson<T>(url: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers)
  if (!headers.has('Accept')) {
    headers.set('Accept', 'application/json')
  }
  if (init.body !== undefined && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json')
  }

  let response: Response
  try {
    response = await fetch(url, {
      credentials: 'same-origin',
      ...init,
      headers,
    })
  } catch (err) {
    const detail = err instanceof Error && err.message ? err.message : '网络连接失败'
    throw new Error(`请求失败：${detail}`)
  }

  const rawText = await response.text()
  let parsed: unknown = null
  if (rawText.trim()) {
    try {
      parsed = JSON.parse(rawText)
    } catch {
      if (!response.ok) {
        throw new Error(`请求失败（HTTP ${response.status}）`)
      }
      throw new Error('服务端返回了无法解析的 JSON 数据')
    }
  }

  const errorFromBody =
    parsed &&
    typeof parsed === 'object' &&
    'error' in parsed &&
    typeof (parsed as { error?: unknown }).error === 'string' &&
    (parsed as { error: string }).error.trim()
      ? (parsed as { error: string }).error.trim()
      : null

  if (!response.ok) {
    throw new Error(errorFromBody ?? `请求失败（HTTP ${response.status}）`)
  }
  if (errorFromBody) {
    throw new Error(errorFromBody)
  }

  return parsed as T
}

function toErrorMessage(err: unknown): string {
  if (err instanceof Error && err.message) {
    return err.message
  }
  return '操作失败，请稍后重试'
}

// =====================================================================
// 1. 当前项目设置（编辑 / 归档 / 删除）
// =====================================================================
const projectForm = reactive({
  title: '',
  description: '',
})
const deleteConfirmTitle = ref('')
const deleteBoxOpen = ref(false)
const projectBusy = ref(false)
const projectError = ref('')
const projectNotice = ref('')

const currentProject = computed(() => props.detail?.project ?? null)
const canDeleteProject = computed(
  () =>
    currentProject.value !== null &&
    deleteConfirmTitle.value === currentProject.value.title &&
    !projectBusy.value,
)

function syncProjectForm(): void {
  const proj = props.detail?.project ?? null
  projectForm.title = proj?.title ?? ''
  projectForm.description = proj?.description ?? ''
}

async function handleSaveProject(): Promise<void> {
  const proj = currentProject.value
  if (!proj) return

  const title = projectForm.title.trim()
  const description = projectForm.description.trim()
  if (!title) {
    projectError.value = '项目标题不能为空'
    return
  }

  projectBusy.value = true
  projectError.value = ''
  projectNotice.value = ''
  try {
    await requestJson(`/api/workspace/projects/${encodeURIComponent(proj.id)}`, {
      method: 'PATCH',
      body: JSON.stringify({
        title,
        description,
        archived: false,
      }),
    })
    projectNotice.value = '项目信息已保存'
    emit('projects')
    emit('refresh')
  } catch (err) {
    projectError.value = toErrorMessage(err)
  } finally {
    projectBusy.value = false
  }
}

async function handleArchiveProject(): Promise<void> {
  const proj = currentProject.value
  if (!proj) return

  const confirmed = window.confirm(
    `确认归档项目「${proj.title}」？未交卷的草稿会被清除，后台任务会取消。可从已归档项目恢复题库和历史。`,
  )
  if (!confirmed) return

  projectBusy.value = true
  projectError.value = ''
  projectNotice.value = ''
  try {
    await requestJson(`/api/workspace/projects/${encodeURIComponent(proj.id)}`, {
      method: 'PATCH',
      body: JSON.stringify({
        title: projectForm.title.trim() || proj.title,
        description: projectForm.description.trim(),
        archived: true,
      }),
    })
    projectNotice.value = `项目「${proj.title}」已归档`
    deleteConfirmTitle.value = ''
    deleteBoxOpen.value = false
    emit('projects')
    emit('refresh')
    void loadArchivedProjects()
  } catch (err) {
    projectError.value = toErrorMessage(err)
  } finally {
    projectBusy.value = false
  }
}

async function handleDeleteProject(): Promise<void> {
  const proj = currentProject.value
  if (!proj) return

  if (deleteConfirmTitle.value !== proj.title) {
    projectError.value = `请完整输入当前项目名称「${proj.title}」后再删除`
    return
  }

  projectBusy.value = true
  projectError.value = ''
  projectNotice.value = ''
  try {
    await requestJson(`/api/workspace/projects/${encodeURIComponent(proj.id)}`, {
      method: 'DELETE',
      body: JSON.stringify({
        confirmTitle: deleteConfirmTitle.value,
      }),
    })
    deleteConfirmTitle.value = ''
    deleteBoxOpen.value = false
    projectNotice.value = `项目「${proj.title}」已永久删除`
    emit('projects')
    emit('refresh')
  } catch (err) {
    projectError.value = toErrorMessage(err)
  } finally {
    projectBusy.value = false
  }
}

// =====================================================================
// 2. 题库批量管理、单题编辑与 JSON 导出/导入
// =====================================================================
const questions = computed<ReviewQuestionItem[]>(() => props.detail?.questions ?? [])

const chapterFilter = ref('')
const keywordFilter = ref('')
const selectedIds = ref<string[]>([])
const moveChapterTitle = ref('')

const editingQuestionId = ref<string | null>(null)
const editForm = reactive({
  chapterTitle: '',
  keypointTitle: '',
  reason: '',
})

const bankBusy = ref(false)
const bankError = ref('')
const bankNotice = ref('')
const importSummary = ref<ImportBankResponse | null>(null)
const importInputRef = ref<HTMLInputElement | null>(null)

const chapterOptions = computed<string[]>(() => {
  const set = new Set<string>()
  for (const q of questions.value) {
    if (q.chapterTitle.trim()) set.add(q.chapterTitle.trim())
  }
  for (const p of props.detail?.passages ?? []) {
    if (p.chapterTitle.trim()) set.add(p.chapterTitle.trim())
  }
  return Array.from(set).sort((a, b) => a.localeCompare(b, 'zh-Hans-CN'))
})

const filteredQuestions = computed<ReviewQuestionItem[]>(() => {
  const chapter = chapterFilter.value
  const kw = keywordFilter.value.trim().toLowerCase()
  return questions.value.filter((q) => {
    if (chapter && q.chapterTitle !== chapter) {
      return false
    }
    if (!kw) return true
    const haystack = `${q.chapterTitle} ${q.keypointTitle} ${q.answer} ${q.reason} ${q.before} ${q.after}`.toLowerCase()
    return haystack.includes(kw)
  })
})

const selectedSet = computed(() => new Set(selectedIds.value))

const allFilteredSelected = computed(
  () =>
    filteredQuestions.value.length > 0 &&
    filteredQuestions.value.every((q) => selectedSet.value.has(q.id)),
)

function toggleQuestionSelection(id: string): void {
  if (selectedSet.value.has(id)) {
    selectedIds.value = selectedIds.value.filter((item) => item !== id)
  } else {
    selectedIds.value = [...selectedIds.value, id]
  }
}

function toggleSelectAllFiltered(): void {
  if (allFilteredSelected.value) {
    const visibleIds = new Set(filteredQuestions.value.map((q) => q.id))
    selectedIds.value = selectedIds.value.filter((id) => !visibleIds.has(id))
  } else {
    const merged = new Set(selectedIds.value)
    for (const q of filteredQuestions.value) {
      merged.add(q.id)
    }
    selectedIds.value = Array.from(merged)
  }
}

function clearSelection(): void {
  selectedIds.value = []
}

function startEditQuestion(q: ReviewQuestionItem): void {
  if (editingQuestionId.value === q.id) {
    cancelEditQuestion()
    return
  }
  editingQuestionId.value = q.id
  editForm.chapterTitle = q.chapterTitle
  editForm.keypointTitle = q.keypointTitle
  editForm.reason = q.reason
  bankError.value = ''
  bankNotice.value = ''
}

function cancelEditQuestion(): void {
  editingQuestionId.value = null
  editForm.chapterTitle = ''
  editForm.keypointTitle = ''
  editForm.reason = ''
}

async function postBankAction<T = unknown>(payload: Record<string, unknown>): Promise<T> {
  const proj = currentProject.value
  if (!proj) {
    throw new Error('当前没有选中的项目')
  }
  return requestJson<T>(`/api/workspace/projects/${encodeURIComponent(proj.id)}/bank`, {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

async function handleBatchMove(): Promise<void> {
  if (selectedIds.value.length === 0) {
    bankError.value = '请先勾选要移动章节的题目'
    return
  }
  const targetChapter = moveChapterTitle.value.trim()
  if (!targetChapter) {
    bankError.value = '请输入目标章节名称'
    return
  }

  bankBusy.value = true
  bankError.value = ''
  bankNotice.value = ''
  try {
    const count = selectedIds.value.length
    await postBankAction({
      action: 'move',
      ids: [...selectedIds.value],
      chapterTitle: targetChapter,
    })
    bankNotice.value = `已将 ${count} 道题目移至章节「${targetChapter}」`
    selectedIds.value = []
    moveChapterTitle.value = ''
    emit('refresh')
    emit('projects')
  } catch (err) {
    bankError.value = toErrorMessage(err)
  } finally {
    bankBusy.value = false
  }
}

async function handleBatchDelete(): Promise<void> {
  if (selectedIds.value.length === 0) {
    bankError.value = '请先勾选要删除的题目'
    return
  }
  const count = selectedIds.value.length
  const confirmed = window.confirm(`确认批量删除已选中的 ${count} 道题目？删除后不可恢复。`)
  if (!confirmed) return

  bankBusy.value = true
  bankError.value = ''
  bankNotice.value = ''
  try {
    const deleting = [...selectedIds.value]
    await postBankAction({
      action: 'delete',
      ids: deleting,
    })
    if (editingQuestionId.value && deleting.includes(editingQuestionId.value)) {
      cancelEditQuestion()
    }
    selectedIds.value = []
    bankNotice.value = `已删除 ${count} 道题目`
    emit('refresh')
    emit('projects')
  } catch (err) {
    bankError.value = toErrorMessage(err)
  } finally {
    bankBusy.value = false
  }
}

async function handleSaveQuestionEdit(): Promise<void> {
  if (!editingQuestionId.value) return

  const chapterTitle = editForm.chapterTitle.trim()
  const keypointTitle = editForm.keypointTitle.trim()
  const reason = editForm.reason.trim()

  if (!chapterTitle) {
    bankError.value = '章节名称不能为空'
    return
  }
  if (!keypointTitle) {
    bankError.value = '知识点标题不能为空'
    return
  }

  bankBusy.value = true
  bankError.value = ''
  bankNotice.value = ''
  try {
    await postBankAction({
      action: 'edit',
      ids: [editingQuestionId.value],
      chapterTitle,
      keypointTitle,
      reason,
    })
    cancelEditQuestion()
    bankNotice.value = '题目已修改，状态已重置为待审'
    emit('refresh')
    emit('projects')
  } catch (err) {
    bankError.value = toErrorMessage(err)
  } finally {
    bankBusy.value = false
  }
}

async function handleExportBank(): Promise<void> {
  const proj = currentProject.value
  if (!proj) return

  bankBusy.value = true
  bankError.value = ''
  bankNotice.value = ''
  try {
    const payload: Record<string, unknown> = { action: 'export' }
    if (selectedIds.value.length > 0) {
      payload.ids = [...selectedIds.value]
    }
    const data = await postBankAction<ExportBankResponse>(payload)
    const items = Array.isArray(data?.items) ? data.items : []

    const fileContent = JSON.stringify(
      {
        projectId: proj.id,
        projectTitle: proj.title,
        exportedAt: new Date().toISOString(),
        items,
      },
      null,
      2,
    )

    const blob = new Blob([fileContent], { type: 'application/json;charset=utf-8' })
    const url = URL.createObjectURL(blob)
    const link = document.createElement('a')
    const safeName = proj.title.replace(/[\\/:*?"<>|\s]+/g, '_').slice(0, 32) || proj.id
    const dateTag = new Date().toISOString().slice(0, 10)
    link.href = url
    link.download = `bank-${safeName}-${dateTag}.json`
    document.body.appendChild(link)
    link.click()
    document.body.removeChild(link)
    URL.revokeObjectURL(url)

    bankNotice.value = `已导出 ${items.length} 道题目 JSON（仅可导回当前项目）`
  } catch (err) {
    bankError.value = toErrorMessage(err)
  } finally {
    bankBusy.value = false
  }
}

function triggerImportPicker(): void {
  importInputRef.value?.click()
}

async function handleImportFileChange(event: Event): Promise<void> {
  const input = event.target as HTMLInputElement | null
  const file = input?.files?.[0]
  if (!file) return

  const proj = currentProject.value
  if (!proj) {
    bankError.value = '请先选择原项目后再导入'
    if (input) input.value = ''
    return
  }

  bankBusy.value = true
  bankError.value = ''
  bankNotice.value = ''
  importSummary.value = null

  try {
    const text = await file.text()
    let parsed: unknown
    try {
      parsed = JSON.parse(text)
    } catch {
      throw new Error('所选文件不是有效的 JSON 格式')
    }

    let items: unknown = null
    if (Array.isArray(parsed)) {
      items = parsed
    } else if (parsed && typeof parsed === 'object') {
      const record = parsed as Record<string, unknown>
      if (typeof record.projectId === 'string' && record.projectId && record.projectId !== proj.id) {
        throw new Error('该 JSON 文件属于其他项目，仅能导回原项目')
      }
      if (Array.isArray(record.items)) {
        items = record.items
      }
    }

    if (!Array.isArray(items)) {
      throw new Error('JSON 缺少有效的 items 数组')
    }
    if (items.length === 0) {
      throw new Error('JSON 中没有可导入的题目')
    }

    const result = await postBankAction<ImportBankResponse>({
      action: 'import',
      items,
    })

    const count = typeof result?.count === 'number' ? result.count : 0
    const errors = Array.isArray(result?.errors) ? result.errors : []
    importSummary.value = { count, errors }

    if (count > 0 && errors.length === 0) {
      bankNotice.value = `导入完成：成功导入 ${count} 道题目`
    } else if (count > 0 && errors.length > 0) {
      bankNotice.value = `部分导入完成：成功 ${count} 题，${errors.length} 项失败`
    } else if (errors.length > 0) {
      bankError.value = `导入未成功：共 ${errors.length} 项错误，请查看下方明细`
    } else {
      bankNotice.value = '导入完成：新增 0 道题目'
    }

    if (count > 0) {
      emit('refresh')
      emit('projects')
    }
  } catch (err) {
    bankError.value = toErrorMessage(err)
  } finally {
    bankBusy.value = false
    if (input) input.value = ''
  }
}

function statusLabel(status: ReviewQuestionStatus): string {
  switch (status) {
    case 'draft':
      return '草稿'
    case 'pending_review':
      return '待审'
    case 'approved':
      return '已通过'
    case 'rejected':
      return '已驳回'
    case 'suspended':
      return '已挂起'
    default:
      return status
  }
}

function kindLabel(kind?: QuestionKind): string {
  switch (kind) {
    case 'cloze':
      return '填空'
    case 'single':
      return '单选'
    case 'multi':
      return '多选'
    case 'judge':
      return '判断'
    case 'short':
      return '简答'
    case 'card':
      return '卡片'
    default:
      return '题目'
  }
}

// =====================================================================
// 3. 独立已归档项目列表（detail 为 null 时也可恢复）
// =====================================================================
const archivedProjects = ref<WorkspaceProjectSummary[]>([])
const archivedLoaded = ref(false)
const archivedLoading = ref(false)
const restoringId = ref<string | null>(null)
const archivedError = ref('')
const archivedNotice = ref('')

async function loadArchivedProjects(): Promise<void> {
  archivedLoading.value = true
  archivedError.value = ''
  try {
    const data = await requestJson<WorkspaceProjectSummary[]>(
      '/api/workspace/projects?archived=true',
      { method: 'GET' },
    )
    archivedProjects.value = Array.isArray(data) ? data : []
    archivedLoaded.value = true
  } catch (err) {
    archivedError.value = toErrorMessage(err)
  } finally {
    archivedLoading.value = false
  }
}

async function handleRestoreProject(proj: WorkspaceProjectSummary): Promise<void> {
  restoringId.value = proj.id
  archivedError.value = ''
  archivedNotice.value = ''
  try {
    await requestJson(`/api/workspace/projects/${encodeURIComponent(proj.id)}`, {
      method: 'PATCH',
      body: JSON.stringify({
        title: proj.title,
        description: proj.description,
        archived: false,
      }),
    })
    archivedProjects.value = archivedProjects.value.filter((item) => item.id !== proj.id)
    archivedNotice.value = `已恢复项目「${proj.title}」`
    emit('projects')
    emit('refresh')
  } catch (err) {
    archivedError.value = toErrorMessage(err)
  } finally {
    restoringId.value = null
  }
}

function totalQuestionCount(proj: WorkspaceProjectSummary): number {
  const c = proj.counts
  return (
    (c?.draft ?? 0) +
    (c?.pending_review ?? 0) +
    (c?.approved ?? 0) +
    (c?.rejected ?? 0) +
    (c?.suspended ?? 0)
  )
}

function formatDateCompact(iso: string): string {
  if (!iso) return ''
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return iso.slice(0, 10)
  const y = date.getFullYear()
  const m = String(date.getMonth() + 1).padStart(2, '0')
  const d = String(date.getDate()).padStart(2, '0')
  return `${y}-${m}-${d}`
}

// =====================================================================
// 4. 模型配置（账号级个人密钥 + 管理员预设配置）
// =====================================================================
const modelProfiles = ref<ModelProfile[]>([])
const selectedGenerate = ref('')
const selectedReview = ref('')
const savedGenerate = ref('')
const savedReview = ref('')

const modelsLoaded = ref(false)
const modelsLoading = ref(false)
const modelsSaving = ref(false)
const probingId = ref<string | null>(null)
const probeStatus = reactive<Record<string, { ok: boolean; text: string }>>({})
const modelsError = ref('')
const modelsNotice = ref('')

const modelsDirty = computed(
  () => selectedGenerate.value !== savedGenerate.value || selectedReview.value !== savedReview.value,
)

function handlePersonalModelsChanged(): void {
  emit('models')
}

async function loadModelsConfig(): Promise<void> {
  modelsLoading.value = true
  modelsError.value = ''
  try {
    const data = await requestJson<ModelsConfigResponse>('/api/workspace/models', {
      method: 'GET',
    })
    modelProfiles.value = Array.isArray(data?.profiles) ? data.profiles : []
    selectedGenerate.value = typeof data?.generate === 'string' ? data.generate : ''
    selectedReview.value = typeof data?.review === 'string' ? data.review : ''
    savedGenerate.value = selectedGenerate.value
    savedReview.value = selectedReview.value
    modelsLoaded.value = true
  } catch (err) {
    modelsError.value = toErrorMessage(err)
  } finally {
    modelsLoading.value = false
  }
}

async function handleSaveModels(): Promise<void> {
  modelsSaving.value = true
  modelsError.value = ''
  modelsNotice.value = ''
  try {
    const data = await requestJson<Partial<ModelsConfigResponse> | null>('/api/workspace/models', {
      method: 'PUT',
      body: JSON.stringify({
        generate: selectedGenerate.value,
        review: selectedReview.value,
      }),
    })
    if (data && Array.isArray(data.profiles)) {
      modelProfiles.value = data.profiles
    }
    if (data && typeof data.generate === 'string') {
      selectedGenerate.value = data.generate
    }
    if (data && typeof data.review === 'string') {
      selectedReview.value = data.review
    }
    savedGenerate.value = selectedGenerate.value
    savedReview.value = selectedReview.value
    modelsNotice.value = '预设模型分配已保存'
    emit('models')
  } catch (err) {
    modelsError.value = toErrorMessage(err)
  } finally {
    modelsSaving.value = false
  }
}

async function handleProbeModel(profile: ModelProfile): Promise<void> {
  const hostText = profile.host || '未指定主机'
  const confirmed = window.confirm(
    `确认向主机「${hostText}」发起连通性探测？\n仅发送合成测试文本，不包含项目或题库数据。`,
  )
  if (!confirmed) return

  probingId.value = profile.id
  modelsError.value = ''
  modelsNotice.value = ''
  delete probeStatus[profile.id]

  try {
    const res = await requestJson<ProbeResponse>('/api/workspace/models/probe', {
      method: 'POST',
      body: JSON.stringify({ id: profile.id, confirmedHost: profile.host }),
    })
    if (res && res.ok === true) {
      probeStatus[profile.id] = { ok: true, text: '探测通过' }
      modelsNotice.value = `预设「${profile.title}」连通探测成功`
    } else {
      probeStatus[profile.id] = { ok: false, text: '探测未通过' }
      modelsError.value = `预设「${profile.title}」探测未返回成功状态`
    }
  } catch (err) {
    const msg = toErrorMessage(err)
    probeStatus[profile.id] = { ok: false, text: msg }
    modelsError.value = `预设「${profile.title}」探测失败：${msg}`
  } finally {
    probingId.value = null
  }
}

// =====================================================================
// 响应 detail 变更与初始化
// =====================================================================
watch(
  () => props.detail?.project.id ?? null,
  (newId, oldId) => {
    syncProjectForm()
    if (newId !== oldId) {
      deleteConfirmTitle.value = ''
      deleteBoxOpen.value = false
      projectError.value = ''
      projectNotice.value = ''
      selectedIds.value = []
      chapterFilter.value = ''
      keywordFilter.value = ''
      moveChapterTitle.value = ''
      cancelEditQuestion()
      bankError.value = ''
      bankNotice.value = ''
      importSummary.value = null
    }
    if (newId === null) {
      openSections.archived = true
      if (oldId !== undefined) {
        void loadArchivedProjects()
      }
    }
  },
  { immediate: true },
)

watch(
  () => [props.detail?.project.title, props.detail?.project.description, props.detail?.project.version],
  () => {
    syncProjectForm()
  },
)

watch(
  () => props.detail?.questions,
  (list) => {
    const validIds = new Set((list ?? []).map((q) => q.id))
    if (selectedIds.value.length > 0) {
      selectedIds.value = selectedIds.value.filter((id) => validIds.has(id))
    }
    if (editingQuestionId.value && !validIds.has(editingQuestionId.value)) {
      cancelEditQuestion()
    }
  },
)

onMounted(() => {
  void loadArchivedProjects()
  void loadModelsConfig()
})
</script>

<template>
  <section class="manage-panel" aria-label="管理面板">
    <header class="mp-header">
      <button
        type="button"
        class="mp-header-toggle"
        :aria-expanded="panelOpen"
        @click="panelOpen = !panelOpen"
      >
        <span class="mp-header-title">
          <strong>管理面板</strong>
          <span class="mp-pill">
            {{ currentProject ? currentProject.title : '未选项目' }}
          </span>
        </span>
        <span class="mp-chevron" :class="{ open: panelOpen }" aria-hidden="true">▾</span>
      </button>
    </header>

    <div v-show="panelOpen" class="mp-body">
      <!-- ==================== 1. 当前项目设置 ==================== -->
      <div class="mp-section">
        <button
          type="button"
          class="mp-sec-head"
          :aria-expanded="openSections.project"
          @click="toggleSection('project')"
        >
          <span class="mp-sec-title">项目设置</span>
          <span class="mp-sec-meta">
            <span>{{ currentProject ? '编辑 / 归档 / 删除' : '无当前项目' }}</span>
            <span class="mp-chevron" :class="{ open: openSections.project }" aria-hidden="true">▾</span>
          </span>
        </button>

        <div v-if="openSections.project" class="mp-sec-body">
          <div v-if="!currentProject" class="mp-empty">
            当前未选择项目。如需找回已归档项目，请展开下方「已归档项目」。
          </div>

          <template v-else>
            <div v-if="projectError" class="mp-alert mp-alert-error" role="alert">
              <span>{{ projectError }}</span>
              <button type="button" class="mp-alert-close" aria-label="关闭错误" @click="projectError = ''">×</button>
            </div>
            <div v-if="projectNotice" class="mp-alert mp-alert-success" role="status">
              <span>{{ projectNotice }}</span>
              <button type="button" class="mp-alert-close" aria-label="关闭提示" @click="projectNotice = ''">×</button>
            </div>

            <div class="mp-field">
              <label class="mp-label" for="mp-proj-title">项目标题</label>
              <input
                id="mp-proj-title"
                v-model="projectForm.title"
                class="mp-input"
                type="text"
                maxlength="120"
                placeholder="输入项目标题"
                :disabled="projectBusy"
              />
            </div>

            <div class="mp-field">
              <label class="mp-label" for="mp-proj-desc">项目说明</label>
              <textarea
                id="mp-proj-desc"
                v-model="projectForm.description"
                class="mp-textarea"
                rows="2"
                maxlength="500"
                placeholder="可选，简述资料来源或学习目标"
                :disabled="projectBusy"
              />
            </div>

            <div class="mp-actions">
              <button
                type="button"
                class="mp-btn mp-btn-primary"
                :disabled="projectBusy"
                @click="handleSaveProject"
              >
                {{ projectBusy ? '处理中…' : '保存修改' }}
              </button>
              <button
                type="button"
                class="mp-btn"
                :disabled="projectBusy"
                @click="handleArchiveProject"
              >
                归档项目
              </button>
              <button
                type="button"
                class="mp-btn mp-btn-danger-ghost"
                :disabled="projectBusy"
                @click="deleteBoxOpen = !deleteBoxOpen"
              >
                {{ deleteBoxOpen ? '收起删除' : '删除项目' }}
              </button>
            </div>

            <div v-if="deleteBoxOpen" class="mp-danger-box">
              <p class="mp-danger-tip">
                删除不可恢复。请输入完整项目名
                <strong>{{ currentProject.title }}</strong>
                确认删除：
              </p>
              <input
                v-model="deleteConfirmTitle"
                class="mp-input"
                type="text"
                :placeholder="currentProject.title"
                autocomplete="off"
                :disabled="projectBusy"
              />
              <div class="mp-actions">
                <button
                  type="button"
                  class="mp-btn mp-btn-danger"
                  :disabled="!canDeleteProject"
                  @click="handleDeleteProject"
                >
                  {{ projectBusy ? '删除中…' : '确认永久删除' }}
                </button>
              </div>
            </div>
          </template>
        </div>
      </div>

      <!-- ==================== 2. 题库批量管理、编辑与导入导出 ==================== -->
      <div class="mp-section">
        <button
          type="button"
          class="mp-sec-head"
          :aria-expanded="openSections.bank"
          @click="toggleSection('bank')"
        >
          <span class="mp-sec-title">题库维护</span>
          <span class="mp-sec-meta">
            <span>{{ currentProject ? `${questions.length} 题` : '无当前项目' }}</span>
            <span class="mp-chevron" :class="{ open: openSections.bank }" aria-hidden="true">▾</span>
          </span>
        </button>

        <div v-if="openSections.bank" class="mp-sec-body">
          <div v-if="!currentProject" class="mp-empty">
            请先选择一个项目以管理题目、导入或导出题库。
          </div>

          <template v-else>
            <div v-if="bankError" class="mp-alert mp-alert-error" role="alert">
              <span>{{ bankError }}</span>
              <button type="button" class="mp-alert-close" aria-label="关闭错误" @click="bankError = ''">×</button>
            </div>
            <div v-if="bankNotice" class="mp-alert mp-alert-success" role="status">
              <span>{{ bankNotice }}</span>
              <button type="button" class="mp-alert-close" aria-label="关闭提示" @click="bankNotice = ''">×</button>
            </div>

            <!-- 导入导出栏 -->
            <div class="mp-subcard">
              <div class="mp-row-between">
                <span class="mp-subcard-title">JSON 备份与导回</span>
                <span class="mp-hint">仅限原项目导回</span>
              </div>
              <div class="mp-actions">
                <button
                  type="button"
                  class="mp-btn"
                  :disabled="bankBusy || questions.length === 0"
                  @click="handleExportBank"
                >
                  {{ selectedIds.length > 0 ? `导出所选(${selectedIds.length})` : '导出全部 JSON' }}
                </button>
                <button
                  type="button"
                  class="mp-btn"
                  :disabled="bankBusy"
                  @click="triggerImportPicker"
                >
                  上传 JSON 导入
                </button>
                <input
                  ref="importInputRef"
                  class="mp-file-input"
                  type="file"
                  accept="application/json,.json"
                  @change="handleImportFileChange"
                />
              </div>

              <div v-if="importSummary" class="mp-import-result">
                <div class="mp-import-head">
                  导入结果：成功 {{ importSummary.count }} 题，失败 {{ importSummary.errors.length }} 项
                </div>
                <ul v-if="importSummary.errors.length > 0" class="mp-error-list">
                  <li v-for="(item, idx) in importSummary.errors" :key="`${item.row}-${idx}`">
                    第 {{ item.row }} 项：{{ item.error }}
                  </li>
                </ul>
              </div>
            </div>

            <!-- 筛选与批量操作 -->
            <div class="mp-filter-row">
              <select
                v-model="chapterFilter"
                class="mp-select"
                aria-label="按章节筛选"
              >
                <option value="">全部章节</option>
                <option v-for="ch in chapterOptions" :key="ch" :value="ch">{{ ch }}</option>
              </select>
              <input
                v-model="keywordFilter"
                class="mp-input"
                type="search"
                placeholder="搜知识点 / 答案 / 理由"
                aria-label="搜索题目"
              />
            </div>

            <div class="mp-batch-bar">
              <div class="mp-actions">
                <button
                  type="button"
                  class="mp-btn mp-btn-xs"
                  :disabled="filteredQuestions.length === 0"
                  @click="toggleSelectAllFiltered"
                >
                  {{ allFilteredSelected ? '取消全选' : '全选当前' }}
                </button>
                <button
                  v-if="selectedIds.length > 0"
                  type="button"
                  class="mp-btn mp-btn-xs"
                  @click="clearSelection"
                >
                  清空({{ selectedIds.length }})
                </button>
                <button
                  type="button"
                  class="mp-btn mp-btn-xs mp-btn-danger-ghost"
                  :disabled="bankBusy || selectedIds.length === 0"
                  @click="handleBatchDelete"
                >
                  批量删除({{ selectedIds.length }})
                </button>
              </div>

              <div class="mp-move-row">
                <input
                  v-model="moveChapterTitle"
                  class="mp-input"
                  type="text"
                  list="mp-chapter-suggestions"
                  placeholder="输入目标章节名"
                  :disabled="bankBusy"
                />
                <datalist id="mp-chapter-suggestions">
                  <option v-for="ch in chapterOptions" :key="ch" :value="ch" />
                </datalist>
                <button
                  type="button"
                  class="mp-btn mp-btn-primary mp-btn-nowrap"
                  :disabled="bankBusy || selectedIds.length === 0 || !moveChapterTitle.trim()"
                  @click="handleBatchMove"
                >
                  移动章节
                </button>
              </div>
            </div>

            <!-- 题目列表 -->
            <div v-if="filteredQuestions.length === 0" class="mp-empty">
              {{ questions.length === 0 ? '当前项目暂无题目' : '没有符合筛选条件的题目' }}
            </div>

            <ul v-else class="mp-q-list">
              <li v-for="q in filteredQuestions" :key="q.id" class="mp-q-item">
                <div class="mp-q-row">
                  <label class="mp-q-check">
                    <input
                      type="checkbox"
                      :checked="selectedSet.has(q.id)"
                      :disabled="bankBusy"
                      @change="toggleQuestionSelection(q.id)"
                    />
                    <span class="mp-q-main">
                      <span class="mp-q-tags">
                        <span class="mp-tag">{{ q.chapterTitle || '未分章' }}</span>
                        <span class="mp-tag mp-tag-muted">{{ kindLabel(q.kind) }}</span>
                        <span class="mp-tag" :class="`mp-status-${q.status}`">{{ statusLabel(q.status) }}</span>
                      </span>
                      <span class="mp-q-title">{{ q.keypointTitle || q.answer || '(无标题)' }}</span>
                      <span v-if="q.reason" class="mp-q-reason">{{ q.reason }}</span>
                    </span>
                  </label>
                  <button
                    type="button"
                    class="mp-btn mp-btn-xs mp-btn-nowrap"
                    :disabled="bankBusy"
                    @click="startEditQuestion(q)"
                  >
                    {{ editingQuestionId === q.id ? '收起' : '编辑' }}
                  </button>
                </div>

                <!-- 单题编辑表单 -->
                <div v-if="editingQuestionId === q.id" class="mp-edit-box">
                  <div class="mp-hint">修改后该题将重新进入「待审」状态</div>
                  <div class="mp-field">
                    <label class="mp-label" :for="`mp-edit-ch-${q.id}`">章节名称</label>
                    <input
                      :id="`mp-edit-ch-${q.id}`"
                      v-model="editForm.chapterTitle"
                      class="mp-input"
                      type="text"
                      list="mp-chapter-suggestions"
                      placeholder="章节名称"
                      :disabled="bankBusy"
                    />
                  </div>
                  <div class="mp-field">
                    <label class="mp-label" :for="`mp-edit-kp-${q.id}`">知识点标题</label>
                    <input
                      :id="`mp-edit-kp-${q.id}`"
                      v-model="editForm.keypointTitle"
                      class="mp-input"
                      type="text"
                      placeholder="知识点标题"
                      :disabled="bankBusy"
                    />
                  </div>
                  <div class="mp-field">
                    <label class="mp-label" :for="`mp-edit-rs-${q.id}`">出题理由</label>
                    <textarea
                      :id="`mp-edit-rs-${q.id}`"
                      v-model="editForm.reason"
                      class="mp-textarea"
                      rows="2"
                      placeholder="考点说明或出题理由"
                      :disabled="bankBusy"
                    />
                  </div>
                  <div class="mp-actions">
                    <button
                      type="button"
                      class="mp-btn mp-btn-primary mp-btn-xs"
                      :disabled="bankBusy"
                      @click="handleSaveQuestionEdit"
                    >
                      {{ bankBusy ? '保存中…' : '保存并置为待审' }}
                    </button>
                    <button
                      type="button"
                      class="mp-btn mp-btn-xs"
                      :disabled="bankBusy"
                      @click="cancelEditQuestion"
                    >
                      取消
                    </button>
                  </div>
                </div>
              </li>
            </ul>
          </template>
        </div>
      </div>

      <!-- ==================== 3. 独立已归档项目列表 ==================== -->
      <div class="mp-section">
        <button
          type="button"
          class="mp-sec-head"
          :aria-expanded="openSections.archived"
          @click="toggleSection('archived')"
        >
          <span class="mp-sec-title">已归档项目</span>
          <span class="mp-sec-meta">
            <span v-if="archivedError && !openSections.archived" class="mp-meta-error">加载出错</span>
            <span v-else>{{ archivedLoaded ? `${archivedProjects.length} 个` : '可独立恢复' }}</span>
            <span class="mp-chevron" :class="{ open: openSections.archived }" aria-hidden="true">▾</span>
          </span>
        </button>

        <div v-if="openSections.archived" class="mp-sec-body">
          <div class="mp-row-between">
            <span class="mp-hint">未打开项目时也可直接恢复已归档项目</span>
            <button
              type="button"
              class="mp-btn mp-btn-xs"
              :disabled="archivedLoading"
              @click="loadArchivedProjects"
            >
              {{ archivedLoading ? '刷新中…' : '刷新' }}
            </button>
          </div>

          <div v-if="archivedError" class="mp-alert mp-alert-error" role="alert">
            <span>{{ archivedError }}</span>
            <button type="button" class="mp-alert-close" aria-label="关闭错误" @click="archivedError = ''">×</button>
          </div>
          <div v-if="archivedNotice" class="mp-alert mp-alert-success" role="status">
            <span>{{ archivedNotice }}</span>
            <button type="button" class="mp-alert-close" aria-label="关闭提示" @click="archivedNotice = ''">×</button>
          </div>

          <div v-if="archivedLoading && !archivedLoaded" class="mp-empty">正在加载已归档项目…</div>
          <div v-else-if="archivedProjects.length === 0" class="mp-empty">暂无已归档项目</div>

          <ul v-else class="mp-arch-list">
            <li v-for="proj in archivedProjects" :key="proj.id" class="mp-arch-item">
              <div class="mp-arch-info">
                <div class="mp-arch-title">{{ proj.title }}</div>
                <div v-if="proj.description" class="mp-arch-desc">{{ proj.description }}</div>
                <div class="mp-arch-meta">
                  <span>{{ proj.passageCount }} 段</span>
                  <span>{{ totalQuestionCount(proj) }} 题</span>
                  <span v-if="proj.createdAt">{{ formatDateCompact(proj.createdAt) }}</span>
                </div>
              </div>
              <button
                type="button"
                class="mp-btn mp-btn-primary mp-btn-xs mp-btn-nowrap"
                :disabled="restoringId === proj.id"
                @click="handleRestoreProject(proj)"
              >
                {{ restoringId === proj.id ? '恢复中…' : '恢复' }}
              </button>
            </li>
          </ul>
        </div>
      </div>

      <!-- ==================== 4. 模型配置（账号级个人密钥 + 管理员预设） ==================== -->
      <div class="mp-section">
        <button
          type="button"
          class="mp-sec-head"
          :aria-expanded="openSections.models"
          @click="toggleSection('models')"
        >
          <span class="mp-sec-title-wrap">
            <span class="mp-sec-title">模型配置</span>
            <small class="mp-sec-sub">账号个人 / 管理员预设</small>
          </span>
          <span class="mp-sec-meta">
            <span v-if="modelsError && !openSections.models" class="mp-meta-error">加载出错</span>
            <span v-else>{{ modelsLoaded ? `${modelProfiles.length} 个预设` : '账号与预设' }}</span>
            <span class="mp-chevron" :class="{ open: openSections.models }" aria-hidden="true">▾</span>
          </span>
        </button>

        <div v-if="openSections.models" class="mp-sec-body">
          <div class="mp-hint">
            生效优先级：项目个人 &gt; 账号个人 &gt; 管理员预设；未设置个人配置时自动回退下级。
          </div>

          <div class="mp-subcard">
            <div class="mp-row-between">
              <span class="mp-subcard-title">账号级个人密钥</span>
              <span class="mp-hint">未设回退管理员预设</span>
            </div>
            <PersonalModels @changed="handlePersonalModelsChanged" />
          </div>

          <div class="mp-subcard">
            <div class="mp-row-between">
              <span class="mp-subcard-title">管理员预设配置</span>
              <button
                type="button"
                class="mp-btn mp-btn-xs"
                :disabled="modelsLoading"
                @click="loadModelsConfig"
              >
                {{ modelsLoading ? '刷新中…' : '刷新' }}
              </button>
            </div>
            <div class="mp-hint">
              以下仅选择管理员提供的服务端预设 ID，不涉及个人密钥；账号与项目均未设置个人模型时作为默认回退生效。
            </div>

            <div v-if="modelsError" class="mp-alert mp-alert-error" role="alert">
              <span>{{ modelsError }}</span>
              <button type="button" class="mp-alert-close" aria-label="关闭错误" @click="modelsError = ''">×</button>
            </div>
            <div v-if="modelsNotice" class="mp-alert mp-alert-success" role="status">
              <span>{{ modelsNotice }}</span>
              <button type="button" class="mp-alert-close" aria-label="关闭提示" @click="modelsNotice = ''">×</button>
            </div>

            <div v-if="modelsLoading && !modelsLoaded" class="mp-empty">正在加载管理员预设…</div>

            <template v-else>
              <div class="mp-field">
                <label class="mp-label" for="mp-model-gen">出题模型（generate）</label>
                <select
                  id="mp-model-gen"
                  v-model="selectedGenerate"
                  class="mp-select"
                  :disabled="modelsSaving || modelProfiles.length === 0"
                >
                  <option value="" disabled>请选择预设</option>
                  <option v-for="p in modelProfiles" :key="p.id" :value="p.id">
                    {{ p.title }} · {{ p.model }}{{ p.configured ? '' : '（未配置）' }}
                  </option>
                </select>
              </div>

              <div class="mp-field">
                <label class="mp-label" for="mp-model-rev">审题模型（review）</label>
                <select
                  id="mp-model-rev"
                  v-model="selectedReview"
                  class="mp-select"
                  :disabled="modelsSaving || modelProfiles.length === 0"
                >
                  <option value="" disabled>请选择预设</option>
                  <option v-for="p in modelProfiles" :key="p.id" :value="p.id">
                    {{ p.title }} · {{ p.model }}{{ p.configured ? '' : '（未配置）' }}
                  </option>
                </select>
              </div>

              <div class="mp-actions">
                <button
                  type="button"
                  class="mp-btn mp-btn-primary"
                  :disabled="modelsSaving || !modelsDirty || modelProfiles.length === 0"
                  @click="handleSaveModels"
                >
                  {{ modelsSaving ? '保存中…' : '保存模型配置' }}
                </button>
              </div>

              <div v-if="modelProfiles.length === 0" class="mp-empty">服务端暂无可用模型预设</div>

              <ul v-else class="mp-profile-list">
                <li v-for="p in modelProfiles" :key="p.id" class="mp-profile-item">
                  <div class="mp-profile-top">
                    <div class="mp-profile-info">
                      <div class="mp-profile-title-row">
                        <strong>{{ p.title }}</strong>
                        <span
                          class="mp-tag"
                          :class="p.configured ? 'mp-tag-ok' : 'mp-tag-warn'"
                        >
                          {{ p.configured ? '已配置' : '未配置' }}
                        </span>
                        <span v-if="savedGenerate === p.id" class="mp-tag mp-tag-accent">出题</span>
                        <span v-if="savedReview === p.id" class="mp-tag mp-tag-accent">审题</span>
                      </div>
                      <div class="mp-profile-meta">模型：{{ p.model }}</div>
                      <div class="mp-profile-meta">主机：{{ p.host || '未设置' }}</div>
                    </div>
                    <button
                      type="button"
                      class="mp-btn mp-btn-xs mp-btn-nowrap"
                      :disabled="probingId !== null"
                      @click="handleProbeModel(p)"
                    >
                      {{ probingId === p.id ? '探测中…' : '探测' }}
                    </button>
                  </div>
                  <div
                    v-if="probeStatus[p.id]"
                    class="mp-probe-result"
                    :class="probeStatus[p.id].ok ? 'ok' : 'fail'"
                  >
                    {{ probeStatus[p.id].text }}
                  </div>
                </li>
              </ul>
            </template>
          </div>
        </div>
      </div>
    </div>
  </section>
</template>

<style scoped>
.manage-panel {
  --mp-bg: #ffffff;
  --mp-bg-subtle: #f6f8fa;
  --mp-bg-hover: #edf1f6;
  --mp-border: #dce2ea;
  --mp-text: #1f2937;
  --mp-text-muted: #5a6577;
  --mp-primary: #2563eb;
  --mp-primary-hover: #1d4ed8;
  --mp-primary-text: #ffffff;
  --mp-primary-soft: #eff6ff;
  --mp-danger: #dc2626;
  --mp-danger-hover: #b91c1c;
  --mp-danger-soft: #fef2f2;
  --mp-danger-border: #fecaca;
  --mp-success: #15803d;
  --mp-success-soft: #f0fdf4;
  --mp-success-border: #bbf7d0;
  --mp-warn: #b45309;
  --mp-warn-soft: #fffbeb;
  --mp-warn-border: #fde68a;
  --mp-input-bg: #ffffff;

  box-sizing: border-box;
  width: 100%;
  max-width: 100%;
  color: var(--mp-text);
  background: var(--mp-bg);
  border: 1px solid var(--mp-border);
  border-radius: 10px;
  font-size: 13px;
  line-height: 1.45;
  overflow: hidden;
}

.manage-panel *,
.manage-panel *::before,
.manage-panel *::after {
  box-sizing: border-box;
}

@media (prefers-color-scheme: dark) {
  .manage-panel {
    --mp-bg: #161b22;
    --mp-bg-subtle: #1f2630;
    --mp-bg-hover: #27303d;
    --mp-border: #303a48;
    --mp-text: #e6edf3;
    --mp-text-muted: #9aa7b8;
    --mp-primary: #3b82f6;
    --mp-primary-hover: #2563eb;
    --mp-primary-text: #ffffff;
    --mp-primary-soft: #172554;
    --mp-danger: #f87171;
    --mp-danger-hover: #ef4444;
    --mp-danger-soft: #2b1518;
    --mp-danger-border: #7f1d1d;
    --mp-success: #4ade80;
    --mp-success-soft: #12281c;
    --mp-success-border: #166534;
    --mp-warn: #fbbf24;
    --mp-warn-soft: #2b2110;
    --mp-warn-border: #78350f;
    --mp-input-bg: #0f141a;
  }
}

:global(.dark) .manage-panel,
:global([data-theme='dark']) .manage-panel {
  --mp-bg: #161b22;
  --mp-bg-subtle: #1f2630;
  --mp-bg-hover: #27303d;
  --mp-border: #303a48;
  --mp-text: #e6edf3;
  --mp-text-muted: #9aa7b8;
  --mp-primary: #3b82f6;
  --mp-primary-hover: #2563eb;
  --mp-primary-text: #ffffff;
  --mp-primary-soft: #172554;
  --mp-danger: #f87171;
  --mp-danger-hover: #ef4444;
  --mp-danger-soft: #2b1518;
  --mp-danger-border: #7f1d1d;
  --mp-success: #4ade80;
  --mp-success-soft: #12281c;
  --mp-success-border: #166534;
  --mp-warn: #fbbf24;
  --mp-warn-soft: #2b2110;
  --mp-warn-border: #78350f;
  --mp-input-bg: #0f141a;
}

:global([data-theme='light']) .manage-panel {
  --mp-bg: #ffffff;
  --mp-bg-subtle: #f6f8fa;
  --mp-bg-hover: #edf1f6;
  --mp-border: #dce2ea;
  --mp-text: #1f2937;
  --mp-text-muted: #5a6577;
  --mp-primary: #2563eb;
  --mp-primary-hover: #1d4ed8;
  --mp-primary-text: #ffffff;
  --mp-primary-soft: #eff6ff;
  --mp-danger: #dc2626;
  --mp-danger-hover: #b91c1c;
  --mp-danger-soft: #fef2f2;
  --mp-danger-border: #fecaca;
  --mp-success: #15803d;
  --mp-success-soft: #f0fdf4;
  --mp-success-border: #bbf7d0;
  --mp-warn: #b45309;
  --mp-warn-soft: #fffbeb;
  --mp-warn-border: #fde68a;
  --mp-input-bg: #ffffff;
}

.mp-header-toggle {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  width: 100%;
  padding: 10px 12px;
  background: var(--mp-bg-subtle);
  color: var(--mp-text);
  border: 0;
  font: inherit;
  text-align: left;
  cursor: pointer;
}

.mp-header-toggle:hover {
  background: var(--mp-bg-hover);
}

.mp-header-title {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
  flex-wrap: wrap;
}

.mp-pill {
  display: inline-block;
  max-width: 150px;
  padding: 1px 7px;
  border-radius: 999px;
  background: var(--mp-bg);
  border: 1px solid var(--mp-border);
  color: var(--mp-text-muted);
  font-size: 11px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.mp-chevron {
  display: inline-block;
  flex-shrink: 0;
  color: var(--mp-text-muted);
  transition: transform 0.15s ease;
}

.mp-chevron.open {
  transform: rotate(180deg);
}

.mp-body {
  border-top: 1px solid var(--mp-border);
}

.mp-section + .mp-section {
  border-top: 1px solid var(--mp-border);
}

.mp-sec-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  width: 100%;
  padding: 9px 12px;
  background: transparent;
  color: var(--mp-text);
  border: 0;
  font: inherit;
  text-align: left;
  cursor: pointer;
}

.mp-sec-head:hover {
  background: var(--mp-bg-subtle);
}

.mp-sec-title-wrap {
  display: inline-flex;
  align-items: baseline;
  gap: 6px;
  min-width: 0;
  flex-wrap: wrap;
}

.mp-sec-title {
  font-weight: 600;
  font-size: 13px;
  min-width: 0;
}

.mp-sec-sub {
  font-size: 11px;
  font-weight: 400;
  color: var(--mp-text-muted);
}

.mp-sec-meta {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  color: var(--mp-text-muted);
  font-size: 11px;
  flex-shrink: 0;
}

.mp-meta-error {
  color: var(--mp-danger);
  font-weight: 600;
}

.mp-sec-body {
  padding: 8px 10px 12px;
  display: flex;
  flex-direction: column;
  gap: 8px;
  background: var(--mp-bg);
}

.mp-field {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 0;
}

.mp-label {
  font-size: 12px;
  color: var(--mp-text-muted);
  font-weight: 500;
}

.mp-input,
.mp-textarea,
.mp-select {
  width: 100%;
  max-width: 100%;
  min-width: 0;
  padding: 6px 8px;
  border: 1px solid var(--mp-border);
  border-radius: 6px;
  background: var(--mp-input-bg);
  color: var(--mp-text);
  font: inherit;
  font-size: 13px;
}

.mp-textarea {
  resize: vertical;
  min-height: 52px;
}

.mp-input:focus,
.mp-textarea:focus,
.mp-select:focus {
  outline: 2px solid var(--mp-primary);
  outline-offset: -1px;
}

.mp-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}

.mp-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-height: 30px;
  padding: 4px 10px;
  border-radius: 6px;
  border: 1px solid var(--mp-border);
  background: var(--mp-bg-subtle);
  color: var(--mp-text);
  font: inherit;
  font-size: 12px;
  font-weight: 500;
  cursor: pointer;
}

.mp-btn:hover:not(:disabled) {
  background: var(--mp-bg-hover);
}

.mp-btn:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}

.mp-btn-xs {
  min-height: 26px;
  padding: 2px 8px;
  font-size: 11px;
}

.mp-btn-nowrap {
  white-space: nowrap;
  flex-shrink: 0;
}

.mp-btn-primary {
  background: var(--mp-primary);
  border-color: var(--mp-primary);
  color: var(--mp-primary-text);
}

.mp-btn-primary:hover:not(:disabled) {
  background: var(--mp-primary-hover);
  border-color: var(--mp-primary-hover);
}

.mp-btn-danger {
  background: var(--mp-danger);
  border-color: var(--mp-danger);
  color: #ffffff;
}

.mp-btn-danger:hover:not(:disabled) {
  background: var(--mp-danger-hover);
}

.mp-btn-danger-ghost {
  background: var(--mp-danger-soft);
  border-color: var(--mp-danger-border);
  color: var(--mp-danger);
}

.mp-alert {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px;
  padding: 7px 9px;
  border-radius: 6px;
  border: 1px solid transparent;
  font-size: 12px;
  overflow-wrap: anywhere;
}

.mp-alert-error {
  background: var(--mp-danger-soft);
  border-color: var(--mp-danger-border);
  color: var(--mp-danger);
}

.mp-alert-success {
  background: var(--mp-success-soft);
  border-color: var(--mp-success-border);
  color: var(--mp-success);
}

.mp-alert-close {
  border: 0;
  background: transparent;
  color: inherit;
  font-size: 15px;
  line-height: 1;
  padding: 0 2px;
  cursor: pointer;
  flex-shrink: 0;
}

.mp-danger-box {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 8px;
  border-radius: 6px;
  border: 1px solid var(--mp-danger-border);
  background: var(--mp-danger-soft);
}

.mp-danger-tip {
  margin: 0;
  font-size: 12px;
  color: var(--mp-danger);
  overflow-wrap: anywhere;
}

.mp-subcard {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 8px;
  border-radius: 6px;
  border: 1px solid var(--mp-border);
  background: var(--mp-bg-subtle);
}

.mp-subcard-title {
  font-size: 12px;
  font-weight: 600;
}

.mp-row-between {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  flex-wrap: wrap;
}

.mp-hint {
  font-size: 11px;
  color: var(--mp-text-muted);
}

.mp-file-input {
  display: none;
}

.mp-import-result {
  padding-top: 6px;
  border-top: 1px dashed var(--mp-border);
  font-size: 12px;
}

.mp-import-head {
  font-weight: 600;
}

.mp-error-list {
  margin: 4px 0 0;
  padding-left: 16px;
  color: var(--mp-danger);
  font-size: 11px;
  max-height: 120px;
  overflow-y: auto;
  overflow-wrap: anywhere;
}

.mp-filter-row {
  display: grid;
  grid-template-columns: 1fr;
  gap: 6px;
}

@media (min-width: 420px) {
  .mp-filter-row {
    grid-template-columns: 130px 1fr;
  }
}

.mp-batch-bar {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 7px 8px;
  border: 1px solid var(--mp-border);
  border-radius: 6px;
  background: var(--mp-bg-subtle);
}

.mp-move-row {
  display: flex;
  align-items: center;
  gap: 6px;
}

.mp-move-row .mp-input {
  flex: 1;
}

.mp-q-list,
.mp-arch-list,
.mp-profile-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.mp-q-list {
  max-height: 300px;
  overflow-y: auto;
}

.mp-q-item,
.mp-arch-item,
.mp-profile-item {
  border: 1px solid var(--mp-border);
  border-radius: 6px;
  padding: 7px 8px;
  background: var(--mp-bg);
}

.mp-q-row {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 6px;
}

.mp-q-check {
  display: flex;
  align-items: flex-start;
  gap: 6px;
  min-width: 0;
  flex: 1;
  cursor: pointer;
}

.mp-q-check input[type='checkbox'] {
  margin: 3px 0 0;
  flex-shrink: 0;
}

.mp-q-main {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.mp-q-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}

.mp-tag {
  display: inline-block;
  padding: 0 5px;
  border-radius: 4px;
  font-size: 10px;
  line-height: 1.6;
  background: var(--mp-bg-subtle);
  border: 1px solid var(--mp-border);
  color: var(--mp-text);
  max-width: 100%;
  overflow-wrap: anywhere;
}

.mp-tag-muted {
  color: var(--mp-text-muted);
}

.mp-tag-ok {
  background: var(--mp-success-soft);
  border-color: var(--mp-success-border);
  color: var(--mp-success);
}

.mp-tag-warn {
  background: var(--mp-warn-soft);
  border-color: var(--mp-warn-border);
  color: var(--mp-warn);
}

.mp-tag-accent {
  background: var(--mp-primary-soft);
  border-color: var(--mp-primary);
  color: var(--mp-primary);
}

.mp-status-approved {
  background: var(--mp-success-soft);
  border-color: var(--mp-success-border);
  color: var(--mp-success);
}

.mp-status-pending_review {
  background: var(--mp-warn-soft);
  border-color: var(--mp-warn-border);
  color: var(--mp-warn);
}

.mp-status-rejected,
.mp-status-suspended {
  background: var(--mp-danger-soft);
  border-color: var(--mp-danger-border);
  color: var(--mp-danger);
}

.mp-q-title {
  font-size: 12px;
  font-weight: 500;
  overflow-wrap: anywhere;
}

.mp-q-reason {
  font-size: 11px;
  color: var(--mp-text-muted);
  overflow-wrap: anywhere;
}

.mp-edit-box {
  margin-top: 8px;
  padding-top: 8px;
  border-top: 1px dashed var(--mp-border);
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.mp-arch-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.mp-arch-info {
  min-width: 0;
  flex: 1;
}

.mp-arch-title {
  font-size: 12px;
  font-weight: 600;
  overflow-wrap: anywhere;
}

.mp-arch-desc {
  font-size: 11px;
  color: var(--mp-text-muted);
  overflow-wrap: anywhere;
}

.mp-arch-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 2px;
  font-size: 11px;
  color: var(--mp-text-muted);
}

.mp-profile-top {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px;
}

.mp-profile-info {
  min-width: 0;
  flex: 1;
}

.mp-profile-title-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 4px;
  font-size: 12px;
}

.mp-profile-meta {
  margin-top: 2px;
  font-size: 11px;
  color: var(--mp-text-muted);
  overflow-wrap: anywhere;
  word-break: break-word;
}

.mp-probe-result {
  margin-top: 5px;
  padding: 3px 6px;
  border-radius: 4px;
  font-size: 11px;
  overflow-wrap: anywhere;
}

.mp-probe-result.ok {
  background: var(--mp-success-soft);
  color: var(--mp-success);
}

.mp-probe-result.fail {
  background: var(--mp-danger-soft);
  color: var(--mp-danger);
}

.mp-empty {
  padding: 10px 8px;
  text-align: center;
  font-size: 12px;
  color: var(--mp-text-muted);
  background: var(--mp-bg-subtle);
  border-radius: 6px;
}
</style>
