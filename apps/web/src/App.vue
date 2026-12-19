<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import {
  AlertCircle,
  ArrowRight,
  BarChart3,
  BookOpen,
  Check,
  ChevronDown,
  ChevronRight,
  ClipboardCheck,
  Layers,
  Library,
  LogOut,
  RefreshCw,
  RotateCcw,
  Search,
  Shuffle,
  Star,
  User,
} from '@lucide/vue'
import {
  fetchCurrentUser,
  fetchProjectDetail,
  fetchProjects,
  getErrorMessage,
  isAbortError,
  isUnauthorizedError,
  logoutAccount,
  updateQuestionStar,
} from './api'
import AuthView from './components/AuthView.vue'
import PracticeView from './components/PracticeView.vue'
import ReviewStudioView from './components/ReviewStudioView.vue'
import ExamPanel from './components/ExamPanel.vue'
import TrendPanel from './components/TrendPanel.vue'
import ProjectHome from './components/ProjectHome.vue'
import SpacedPanel from './components/SpacedPanel.vue'
import type {
  AuthSessionResponse,
  BankStatusFilter,
  NavTab,
  PracticeMode,
  PracticeSession,
  ProjectDetail,
  ProjectSummary,
  QuestionItem,
  ReviewFilter,
  UserInfo,
} from './types'

const currentUser = ref<UserInfo | null>(null)
const checkingAuth = ref<boolean>(true)
const authNotice = ref<string | null>(null)
const accountMenuOpen = ref<boolean>(false)
const loggingOut = ref<boolean>(false)
const pendingLogoutRetry = ref<boolean>(false)

const projects = ref<ProjectSummary[]>([])
const loadingProjects = ref<boolean>(false)
const projectsError = ref<string | null>(null)

const selectedProjectId = ref<string>('')
const projectDetail = ref<ProjectDetail | null>(null)
const loadingDetail = ref<boolean>(false)
const detailError = ref<string | null>(null)

const projectMenuOpen = ref<boolean>(false)
const studioTarget = ref('')
function openPersonalProject(pid: string) {
  selectedProjectId.value = pid
  studioTarget.value = pid
  activeTab.value = 'studio'
  void refreshProjectsSilently()
}

const activeTab = ref<NavTab>('practice')
const activeSession = ref<PracticeSession | null>(null)

// Bank filters
const bankQuery = ref<string>('')
const bankChapterId = ref<string>('all')
const bankStatus = ref<BankStatusFilter>('all')

// Review sub-tab
const reviewFilter = ref<ReviewFilter>('wrong')

// Star request state
const starringQuestionId = ref<string | null>(null)
const submittingAnswer = ref<boolean>(false)
const actionError = ref<string | null>(null)
const pendingStarRetry = ref<{ questionId: string; targetStar: boolean } | null>(null)

let authSessionSeq = 0
let projectsRequestSeq = 0
let detailRequestSeq = 0
let pendingSilentRefresh = false
let sessionAbortController: AbortController | null = null

const isMutationPending = computed<boolean>(
  () =>
    Boolean(starringQuestionId.value) ||
    submittingAnswer.value ||
    loggingOut.value,
)

const currentProjectSummary = computed<ProjectSummary | undefined>(() =>
  projects.value.find((item) => item.id === selectedProjectId.value),
)

const chaptersById = computed<Record<string, string>>(() => {
  const map: Record<string, string> = {}
  const detail = projectDetail.value
  if (!detail) return map
  for (const chapter of detail.chapters) {
    map[chapter.id] = chapter.title
  }
  return map
})

const questionsById = computed<Record<string, QuestionItem>>(() => {
  const map: Record<string, QuestionItem> = {}
  const detail = projectDetail.value
  if (!detail) return map
  for (const question of detail.questions) {
    map[question.id] = question
  }
  return map
})

const stats = computed(() => {
  const detail = projectDetail.value
  if (!detail) {
    const summary = currentProjectSummary.value
    const total = summary?.total ?? 0
    const done = summary?.done ?? 0
    const wrong = summary?.wrong ?? 0
    const star = summary?.star ?? 0
    const mastered = Math.max(0, done - wrong)
    return {
      total,
      done,
      wrong,
      star,
      mastered,
      progressPercent: total > 0 ? Math.round((done / total) * 100) : 0,
      accuracyPercent: done > 0 ? Math.round((mastered / done) * 100) : 0,
    }
  }

  let done = 0
  let wrong = 0
  let star = 0
  for (const q of detail.questions) {
    if (q.done) done += 1
    if (q.wrong) wrong += 1
    if (q.star) star += 1
  }
  const total = detail.questions.length
  const mastered = Math.max(0, done - wrong)
  return {
    total,
    done,
    wrong,
    star,
    mastered,
    progressPercent: total > 0 ? Math.round((done / total) * 100) : 0,
    accuracyPercent: done > 0 ? Math.round((mastered / done) * 100) : 0,
  }
})

const chapterStats = computed(() => {
  const detail = projectDetail.value
  if (!detail) return []
  return detail.chapters.map((chapter) => {
    const items = detail.questions.filter((q) => q.chapterId === chapter.id)
    const total = items.length
    const done = items.filter((q) => q.done).length
    const wrong = items.filter((q) => q.wrong).length
    const percent = total > 0 ? Math.round((done / total) * 100) : 0
    return {
      id: chapter.id,
      title: chapter.title,
      total,
      done,
      wrong,
      percent,
      questions: items,
    }
  })
})

const wrongQuestions = computed<QuestionItem[]>(() => {
  const detail = projectDetail.value
  if (!detail) return []
  return detail.questions.filter((q) => q.wrong)
})

const starredQuestions = computed<QuestionItem[]>(() => {
  const detail = projectDetail.value
  if (!detail) return []
  return detail.questions.filter((q) => q.star)
})

const reviewQuestions = computed<QuestionItem[]>(() =>
  reviewFilter.value === 'wrong' ? wrongQuestions.value : starredQuestions.value,
)

const filteredBankQuestions = computed<QuestionItem[]>(() => {
  const detail = projectDetail.value
  if (!detail) return []
  const keyword = bankQuery.value.trim().toLowerCase()
  return detail.questions.filter((q) => {
    if (bankChapterId.value !== 'all' && q.chapterId !== bankChapterId.value) {
      return false
    }
    if (bankStatus.value === 'undone' && q.done) return false
    if (bankStatus.value === 'wrong' && !q.wrong) return false
    if (bankStatus.value === 'star' && !q.star) return false
    if (keyword) {
      const chapterName = (chaptersById.value[q.chapterId] ?? '').toLowerCase()
      const text = `${q.before} ${q.after} ${chapterName}`.toLowerCase()
      if (!text.includes(keyword)) return false
    }
    return true
  })
})

function syncProjectSummaryFromDetail(): void {
  const detail = projectDetail.value
  if (!detail) return
  const total = detail.questions.length
  const done = detail.questions.filter((q) => q.done).length
  const wrong = detail.questions.filter((q) => q.wrong).length
  const star = detail.questions.filter((q) => q.star).length

  projects.value = projects.value.map((item) =>
    item.id === detail.id
      ? { ...item, title: detail.title, total, done, wrong, star }
      : item,
  )
}

function resetAuthenticatedState(notice: string | null = null): void {
  authSessionSeq += 1
  projectsRequestSeq += 1
  detailRequestSeq += 1
  pendingSilentRefresh = false
  sessionAbortController?.abort()
  sessionAbortController = null
  checkingAuth.value = false
  currentUser.value = null
  accountMenuOpen.value = false
  projectMenuOpen.value = false
  projects.value = []
  loadingProjects.value = false
  projectsError.value = null
  selectedProjectId.value = ''
  projectDetail.value = null
  loadingDetail.value = false
  detailError.value = null
  activeTab.value = 'practice'
  activeSession.value = null
  bankQuery.value = ''
  bankChapterId.value = 'all'
  bankStatus.value = 'all'
  reviewFilter.value = 'wrong'
  starringQuestionId.value = null
  submittingAnswer.value = false
  pendingLogoutRetry.value = false
  actionError.value = null
  pendingStarRetry.value = null
  authNotice.value = notice
}

function handleUnauthorized(
  message = '登录状态已失效，请重新登录',
  expectedSessionSeq?: number,
): void {
  if (
    expectedSessionSeq !== undefined &&
    expectedSessionSeq !== authSessionSeq
  ) {
    return
  }
  resetAuthenticatedState(message)
}

async function handleAuthenticated(session: AuthSessionResponse): Promise<void> {
  resetAuthenticatedState(null)
  sessionAbortController = new AbortController()
  currentUser.value = session.user
  await loadInitial()
}

async function checkInitialAuth(): Promise<void> {
  checkingAuth.value = true
  const sessionSeq = ++authSessionSeq
  sessionAbortController?.abort()
  const controller = new AbortController()
  sessionAbortController = controller
  try {
    const session = await fetchCurrentUser(controller.signal)
    if (sessionSeq !== authSessionSeq) return
    currentUser.value = session.user
    authNotice.value = null
    await loadInitial()
  } catch (err: unknown) {
    if (sessionSeq !== authSessionSeq || isAbortError(err)) return
    if (isUnauthorizedError(err)) {
      resetAuthenticatedState(null)
    } else {
      resetAuthenticatedState(getErrorMessage(err, '无法连接服务端，请稍后重试'))
    }
  } finally {
    if (sessionSeq === authSessionSeq) {
      checkingAuth.value = false
    }
  }
}

function toggleAccountMenu(): void {
  if (isMutationPending.value) return
  projectMenuOpen.value = false
  accountMenuOpen.value = !accountMenuOpen.value
}

async function handleLogout(): Promise<void> {
  if (isMutationPending.value) return
  const sessionSeq = authSessionSeq
  loggingOut.value = true
  accountMenuOpen.value = false
  actionError.value = null
  pendingStarRetry.value = null
  pendingLogoutRetry.value = false
  try {
    await logoutAccount()
    if (sessionSeq !== authSessionSeq) return
    resetAuthenticatedState('已退出登录')
  } catch (err: unknown) {
    if (sessionSeq !== authSessionSeq) return
    if (isUnauthorizedError(err)) {
      resetAuthenticatedState('登录状态已失效，请重新登录')
      return
    }
    actionError.value = `退出登录失败，当前会话可能仍然有效：${getErrorMessage(err, '请检查网络后重试')}`
    pendingLogoutRetry.value = true
  } finally {
    loggingOut.value = false
  }
}

async function loadProjectDetail(projectId: string): Promise<void> {
  const sessionSeq = authSessionSeq
  const seq = ++detailRequestSeq
  const signal = sessionAbortController?.signal
  loadingDetail.value = true
  detailError.value = null
  actionError.value = null
  pendingStarRetry.value = null
  pendingLogoutRetry.value = false

  try {
    const detail = await fetchProjectDetail(projectId, signal)
    if (sessionSeq !== authSessionSeq || seq !== detailRequestSeq) return
    projectDetail.value = detail
    syncProjectSummaryFromDetail()
  } catch (err: unknown) {
    if (sessionSeq !== authSessionSeq || seq !== detailRequestSeq || isAbortError(err)) {
      return
    }
    if (isUnauthorizedError(err)) {
      handleUnauthorized(getErrorMessage(err), sessionSeq)
      return
    }
    projectDetail.value = null
    detailError.value = getErrorMessage(err, '项目题目加载失败，请重试')
  } finally {
    if (sessionSeq === authSessionSeq && seq === detailRequestSeq) {
      loadingDetail.value = false
      if (pendingSilentRefresh && !loadingProjects.value) {
        pendingSilentRefresh = false
        void refreshProjectsSilently()
      }
    }
  }
}

async function loadInitial(): Promise<void> {
  if (!currentUser.value) return
  const sessionSeq = authSessionSeq
  const listSeq = ++projectsRequestSeq
  const signal = sessionAbortController?.signal
  loadingProjects.value = true
  projectsError.value = null
  detailError.value = null

  try {
    const list = await fetchProjects(signal)
    if (sessionSeq !== authSessionSeq || listSeq !== projectsRequestSeq) return
    projects.value = list
    const first = list[0]
    if (first) {
      const targetId =
        selectedProjectId.value &&
        list.some((item) => item.id === selectedProjectId.value)
          ? selectedProjectId.value
          : first.id
      selectedProjectId.value = targetId
      await loadProjectDetail(targetId)
    } else {
      selectedProjectId.value = ''
      projectDetail.value = null
    }
  } catch (err: unknown) {
    if (sessionSeq !== authSessionSeq || listSeq !== projectsRequestSeq || isAbortError(err)) return
    if (isUnauthorizedError(err)) {
      handleUnauthorized(getErrorMessage(err), sessionSeq)
      return
    }
    projectsError.value = getErrorMessage(err, '项目列表加载失败，请重试')
  } finally {
    if (sessionSeq === authSessionSeq && listSeq === projectsRequestSeq) {
      loadingProjects.value = false
      if (pendingSilentRefresh && !loadingDetail.value) {
        pendingSilentRefresh = false
        void refreshProjectsSilently()
      }
    }
  }
}

function toggleProjectMenu(): void {
  if (isMutationPending.value) return
  accountMenuOpen.value = false
  projectMenuOpen.value = !projectMenuOpen.value
}

function selectProject(projectId: string): void {
  if (isMutationPending.value) return
  projectMenuOpen.value = false
  if (activeTab.value === 'studio') studioTarget.value = projectId
  if (projectId === selectedProjectId.value && projectDetail.value && !detailError.value) {
    return
  }
  selectedProjectId.value = projectId
  activeSession.value = null
  submittingAnswer.value = false
  bankChapterId.value = 'all'
  bankStatus.value = 'all'
  bankQuery.value = ''
  void loadProjectDetail(projectId)
}

function shuffleIds(ids: string[]): string[] {
  const list = [...ids]
  for (let i = list.length - 1; i > 0; i -= 1) {
    const j = Math.floor(Math.random() * (i + 1))
    const current = list[i]
    const swapTarget = list[j]
    if (current !== undefined && swapTarget !== undefined) {
      list[i] = swapTarget
      list[j] = current
    }
  }
  return list
}

function startSession(
  title: string,
  mode: PracticeMode,
  questionIds: string[],
  startIndex = 0,
): void {
  if (questionIds.length === 0) return
  actionError.value = null
  activeSession.value = {
    title,
    mode,
    questionIds,
    startIndex: Math.min(Math.max(0, startIndex), questionIds.length - 1),
  }
}

function startContinuePractice(): void {
  const detail = projectDetail.value
  if (!detail || detail.questions.length === 0) return
  const firstUndoneIndex = detail.questions.findIndex((q) => !q.done)
  startSession(
    '继续练习',
    'continue',
    detail.questions.map((q) => q.id),
    firstUndoneIndex >= 0 ? firstUndoneIndex : 0,
  )
}

function startRandomPractice(): void {
  const detail = projectDetail.value
  if (!detail || detail.questions.length === 0) return
  startSession(
    '随机练习',
    'random',
    shuffleIds(detail.questions.map((q) => q.id)),
    0,
  )
}

function startWrongPractice(customIds?: string[]): void {
  const ids =
    customIds && customIds.length > 0
      ? customIds
      : wrongQuestions.value.map((q) => q.id)
  if (ids.length === 0) {
    activeSession.value = null
    activeTab.value = 'review'
    reviewFilter.value = 'wrong'
    return
  }
  startSession('错题重练', 'wrong', ids, 0)
}

function startSpacedReview(ids: string[]): void {
  const available = ids.filter(id => questionsById.value[id])
  if (available.length !== ids.length || !available.length) {
    actionError.value = '可练题目已变化，请刷新复习计划'
    void refreshProjectsSilently()
    return
  }
  startSession('间隔复习', 'wrong', available)
}

function startStarPractice(): void {
  const ids = starredQuestions.value.map((q) => q.id)
  if (ids.length === 0) {
    activeSession.value = null
    activeTab.value = 'review'
    reviewFilter.value = 'star'
    return
  }
  startSession('收藏练习', 'star', ids, 0)
}

function startChapterPractice(chapterId: string, chapterTitle: string): void {
  const detail = projectDetail.value
  if (!detail) return
  const items = detail.questions.filter((q) => q.chapterId === chapterId)
  if (items.length === 0) return
  const firstUndone = items.findIndex((q) => !q.done)
  startSession(
    chapterTitle,
    'chapter',
    items.map((q) => q.id),
    firstUndone >= 0 ? firstUndone : 0,
  )
}

function startFromQuestionList(
  title: string,
  list: QuestionItem[],
  questionId: string,
): void {
  const index = list.findIndex((q) => q.id === questionId)
  startSession(
    title,
    'single',
    list.map((q) => q.id),
    index >= 0 ? index : 0,
  )
}

function restartCurrentSession(): void {
  const current = activeSession.value
  if (!current) return
  const ids =
    current.mode === 'random'
      ? shuffleIds(current.questionIds)
      : [...current.questionIds]
  startSession(current.title, current.mode, ids, 0)
}

function handleQuestionAnswered(payload: {
  questionId: string
  correct: boolean
}): void {
  const detail = projectDetail.value
  if (!detail) return
  const target = detail.questions.find((q) => q.id === payload.questionId)
  if (!target) return
  target.done = true
  target.wrong = !payload.correct
  syncProjectSummaryFromDetail()
}

function handleExitPractice(): void {
  if (isMutationPending.value) return
  activeSession.value = null
  submittingAnswer.value = false
}

function handleSubmittingChange(submitting: boolean): void {
  submittingAnswer.value = submitting
  if (submitting) {
    projectMenuOpen.value = false
  }
}

async function applyStarToggle(
  questionId: string,
  targetStar: boolean,
): Promise<void> {
  const detail = projectDetail.value
  if (!detail || starringQuestionId.value) return
  const target = detail.questions.find((q) => q.id === questionId)
  if (!target) return

  const requestSessionSeq = authSessionSeq
  const requestProjectId = detail.id
  const requestDetailSeq = detailRequestSeq

  starringQuestionId.value = questionId
  projectMenuOpen.value = false
  actionError.value = null
  pendingStarRetry.value = null
  pendingLogoutRetry.value = false

  try {
    const result = await updateQuestionStar(requestProjectId, questionId, targetStar)
    if (
      requestSessionSeq !== authSessionSeq ||
      requestDetailSeq !== detailRequestSeq ||
      projectDetail.value?.id !== requestProjectId
    ) {
      return
    }
    const currentTarget = projectDetail.value.questions.find(
      (q) => q.id === questionId,
    )
    if (!currentTarget) return
    currentTarget.star = result.star
    syncProjectSummaryFromDetail()
  } catch (err: unknown) {
    if (
      requestSessionSeq !== authSessionSeq ||
      requestDetailSeq !== detailRequestSeq ||
      projectDetail.value?.id !== requestProjectId
    ) {
      return
    }
    if (isUnauthorizedError(err)) {
      handleUnauthorized(getErrorMessage(err), requestSessionSeq)
      return
    }
    actionError.value = getErrorMessage(err, '收藏状态更新失败，请重试')
    pendingStarRetry.value = { questionId, targetStar }
  } finally {
    if (requestSessionSeq === authSessionSeq) {
      starringQuestionId.value = null
    }
  }
}

function handleToggleStar(questionId: string): void {
  const q = questionsById.value[questionId]
  if (!q) return
  void applyStarToggle(questionId, !q.star)
}

function retryPendingStar(): void {
  const pending = pendingStarRetry.value
  if (!pending) return
  void applyStarToggle(pending.questionId, pending.targetStar)
}

function switchTab(tab: NavTab): void {
  activeSession.value = null
  studioTarget.value = projectDetail.value?.isDemo === false ? projectDetail.value.id : ''
  activeTab.value = tab
}

async function handleOpenPracticeForProject(projectId: string): Promise<void> {
  activeSession.value = null
  activeTab.value = 'practice'
  selectedProjectId.value = projectId
  await loadInitial()
}

async function refreshProjectsSilently(): Promise<void> {
  if (!currentUser.value) return
  if (loadingProjects.value || loadingDetail.value) {
    pendingSilentRefresh = true
    return
  }
  const sessionSeq = authSessionSeq
  const listSeq = ++projectsRequestSeq
  const signal = sessionAbortController?.signal
  try {
    const list = await fetchProjects(signal)
    if (sessionSeq !== authSessionSeq || listSeq !== projectsRequestSeq) return
    projects.value = list
    const targetId =
      selectedProjectId.value &&
      list.some((item) => item.id === selectedProjectId.value)
        ? selectedProjectId.value
        : list[0]?.id ?? ''
    selectedProjectId.value = targetId
    if (targetId) {
      if (loadingDetail.value) {
        pendingSilentRefresh = true
        return
      }
      const detailSnapshot = detailRequestSeq
      const detail = await fetchProjectDetail(targetId, signal)
      if (sessionSeq !== authSessionSeq || listSeq !== projectsRequestSeq) return
      if (loadingDetail.value) {
        pendingSilentRefresh = true
        return
      }
      if (detailRequestSeq !== detailSnapshot) {
        void refreshProjectsSilently()
        return
      }
      projectDetail.value = detail
      syncProjectSummaryFromDetail()
    } else if (!loadingDetail.value) {
      projectDetail.value = null
    }
  } catch (err: unknown) {
    if (sessionSeq !== authSessionSeq || listSeq !== projectsRequestSeq || isAbortError(err)) return
    if (isUnauthorizedError(err)) {
      handleUnauthorized(getErrorMessage(err), sessionSeq)
    }
  }
}

function resetBankFilters(): void {
  bankQuery.value = ''
  bankChapterId.value = 'all'
  bankStatus.value = 'all'
}

onMounted(() => {
  void checkInitialAuth()
})
</script>

<template>
  <div class="app-shell">
    <!-- Top bar: Project switcher, demo tag & account menu -->
    <header class="top-bar">
      <div
        v-if="currentUser"
        class="project-switcher-wrap"
        @keydown.esc="projectMenuOpen = false"
      >
        <button
          type="button"
          class="project-trigger"
          aria-haspopup="listbox"
          :aria-expanded="projectMenuOpen"
          aria-label="切换刷题项目"
          :disabled="loadingProjects || projects.length === 0 || isMutationPending"
          @click="toggleProjectMenu"
        >
          <span class="brand-mark">知</span>
          <span class="project-trigger-text">
            {{
              projectDetail?.title ||
              currentProjectSummary?.title ||
              (loadingProjects ? '加载项目中...' : '知径刷题')
            }}
          </span>
          <ChevronDown
            :size="16"
            class="project-chevron"
            :class="{ open: projectMenuOpen }"
          />
        </button>

        <div
          v-if="projectMenuOpen"
          class="dropdown-backdrop"
          @click="projectMenuOpen = false"
        />
        <div
          v-if="projectMenuOpen"
          class="project-menu"
          role="listbox"
          aria-label="项目列表"
        >
          <div class="project-menu-header">切换刷题项目</div>
          <button
            v-for="item in projects"
            :key="item.id"
            type="button"
            role="option"
            class="project-option"
            :class="{ active: item.id === selectedProjectId }"
            :aria-selected="item.id === selectedProjectId"
            :disabled="isMutationPending"
            @click="selectProject(item.id)"
          >
            <div class="project-option-main">
              <div class="project-option-title">{{ item.title }}</div>
              <div class="project-option-meta">
                已做 {{ item.done }}/{{ item.total }} · 错题 {{ item.wrong }} · 收藏
                {{ item.star }}
              </div>
            </div>
            <Check
              v-if="item.id === selectedProjectId"
              :size="16"
              style="color: var(--primary); flex-shrink: 0"
            />
          </button>
        </div>
      </div>

      <div v-else class="brand-pill">
        <span class="brand-mark">知</span>
        <span class="project-trigger-text">知径</span>
      </div>

      <div class="top-bar-right">
        <span class="demo-badge">
          <span class="demo-dot" />
          {{
            currentUser && projectDetail && projectDetail.isDemo === false
              ? '个人项目'
              : '演示资料'
          }}
        </span>

        <div
          v-if="currentUser"
          class="account-menu-wrap"
          @keydown.esc="accountMenuOpen = false"
        >
          <button
            type="button"
            class="account-trigger"
            aria-haspopup="menu"
            :aria-expanded="accountMenuOpen"
            aria-label="账号与会话"
            :disabled="isMutationPending"
            @click="toggleAccountMenu"
          >
            <User :size="15" />
            <span class="account-name">{{ currentUser.displayName }}</span>
          </button>

          <div
            v-if="accountMenuOpen"
            class="dropdown-backdrop"
            @click="accountMenuOpen = false"
          />
          <div
            v-if="accountMenuOpen"
            class="account-menu"
            role="menu"
            aria-label="账号菜单"
          >
            <div class="account-menu-head">
              <div class="account-menu-name">{{ currentUser.displayName }}</div>
              <div class="account-menu-sub">@{{ currentUser.username }}</div>
            </div>
            <button
              type="button"
              role="menuitem"
              class="account-menu-item danger"
              :disabled="isMutationPending"
              @click="handleLogout"
            >
              <LogOut :size="15" />
              <span>退出登录</span>
            </button>
          </div>
        </div>
      </div>
    </header>

    <!-- Main scrollable body -->
    <main
      class="page-body"
      :class="{ 'practice-mode': Boolean(activeSession) || !currentUser }"
    >
      <!-- Checking initial session -->
      <div v-if="checkingAuth" class="card state-card">
        <div class="state-icon">
          <RefreshCw :size="22" class="spin" />
        </div>
        <h2 class="state-title">正在校验登录状态...</h2>
        <p class="state-desc">正在连接服务端确认当前账号会话</p>
      </div>

      <!-- Unauthenticated: Login / Register -->
      <AuthView
        v-else-if="!currentUser"
        :notice="authNotice"
        @authenticated="handleAuthenticated"
      />

      <!-- Authenticated workspace -->
      <template v-else>
        <!-- Star/logout error toast -->
        <div v-if="actionError" class="inline-error" role="alert">
          <span>{{ actionError }}</span>
          <div style="display: flex; gap: 6px; flex-shrink: 0">
            <button
              v-if="pendingLogoutRetry"
              type="button"
              class="btn btn-secondary btn-sm"
              :disabled="isMutationPending"
              @click="handleLogout"
            >
              重试退出
            </button>
            <button
              v-else-if="pendingStarRetry"
              type="button"
              class="btn btn-secondary btn-sm"
              @click="retryPendingStar"
            >
              重试
            </button>
            <button
              type="button"
              class="btn btn-ghost btn-sm"
              @click="actionError = null; pendingLogoutRetry = false"
            >
              关闭
            </button>
          </div>
        </div>

        <!-- Loading initial projects -->
        <div v-if="loadingProjects" class="card state-card">
          <div class="state-icon">
            <RefreshCw :size="22" class="spin" />
          </div>
          <h2 class="state-title">正在加载题库...</h2>
          <p class="state-desc">正在连接服务端获取项目与练习进度</p>
        </div>

        <!-- Projects load failed -->
        <div v-else-if="projectsError" class="card state-card" role="alert">
          <div class="state-icon error">
            <AlertCircle :size="24" />
          </div>
          <h2 class="state-title">项目加载失败</h2>
          <p class="state-desc">{{ projectsError }}</p>
          <button type="button" class="btn btn-primary" @click="loadInitial">
            <RefreshCw :size="15" />
            <span>重试</span>
          </button>
        </div>

        <!-- Empty project list -->
        <div v-else-if="projects.length === 0" class="card state-card">
          <div class="state-icon">
            <Layers :size="24" />
          </div>
          <h2 class="state-title">暂无刷题项目</h2>
          <p class="state-desc">服务端当前未返回任何项目数据。</p>
          <button type="button" class="btn btn-primary" @click="loadInitial">
            <RefreshCw :size="15" />
            <span>刷新重试</span>
          </button>
        </div>

        <!-- Loading selected project detail -->
        <div v-else-if="loadingDetail" class="card state-card">
          <div class="state-icon">
            <RefreshCw :size="22" class="spin" />
          </div>
          <h2 class="state-title">正在加载项目题目...</h2>
          <p class="state-desc">
            正在获取「{{ currentProjectSummary?.title ?? '当前项目' }}」的章节与题目
          </p>
        </div>

        <!-- Project detail load failed -->
        <div v-else-if="detailError || !projectDetail" class="card state-card" role="alert">
          <div class="state-icon error">
            <AlertCircle :size="24" />
          </div>
          <h2 class="state-title">题目加载失败</h2>
          <p class="state-desc">{{ detailError || '未能获取项目详情，请重试' }}</p>
          <button
            type="button"
            class="btn btn-primary"
            @click="loadProjectDetail(selectedProjectId)"
          >
            <RefreshCw :size="15" />
            <span>重试</span>
          </button>
        </div>

        <!-- Active Practice Session -->
        <PracticeView
          v-else-if="activeSession"
          :key="currentUser.id"
          :project-id="projectDetail.id"
          :session="activeSession"
          :questions-by-id="questionsById"
          :chapters-by-id="chaptersById"
          :starring-question-id="starringQuestionId"
          @exit="handleExitPractice"
          @answered="handleQuestionAnswered"
          @toggle-star="handleToggleStar"
          @retry-wrong="startWrongPractice"
          @restart="restartCurrentSession"
          @submitting-change="handleSubmittingChange"
          @unauthorized="handleUnauthorized"
        />

      <!-- Tab 1: 练习 (首页) -->
      <template v-else-if="activeTab === 'practice'">
        <ProjectHome :projects="projects" @open="openPersonalProject" />
        <!-- Green mountain hero banner -->
        <section class="hero-banner" aria-label="练习概览">
          <img
            src="/hill.svg"
            alt=""
            class="hero-hill"
            aria-hidden="true"
          />
          <div class="hero-scrim" aria-hidden="true" />
          <div class="hero-content">
            <div class="hero-top">
              <div>
                <div class="hero-kicker">知径 · 通用刷题</div>
                <h1 class="hero-title">{{ projectDetail.title }}</h1>
              </div>
              <div class="hero-percent-box">
                <div class="hero-percent">{{ stats.progressPercent }}%</div>
                <div class="hero-percent-label">总体进度</div>
              </div>
            </div>

            <div class="hero-progress-wrap">
              <div class="hero-progress-track">
                <div
                  class="hero-progress-fill"
                  :style="{ width: `${stats.progressPercent}%` }"
                />
              </div>
              <div class="hero-progress-meta">
                <span>已完成 {{ stats.done }} / {{ stats.total }} 题</span>
                <span>错题 {{ stats.wrong }} · 收藏 {{ stats.star }}</span>
              </div>
            </div>

            <button
              type="button"
              class="hero-cta"
              :disabled="stats.total === 0"
              @click="startContinuePractice"
            >
              <span>继续练习</span>
              <ArrowRight :size="16" />
            </button>
          </div>
        </section>

        <ExamPanel :key="projectDetail.id" :project="projectDetail" @refresh="void refreshProjectsSilently()" />

        <!-- 3 quick entry cards -->
        <section class="quick-grid" aria-label="快捷入口">
          <button
            type="button"
            class="quick-card"
            :disabled="stats.total === 0"
            @click="startRandomPractice"
          >
            <span class="quick-icon random">
              <Shuffle :size="18" />
            </span>
            <span class="quick-title">随机练习</span>
            <span class="quick-sub">{{ stats.total }} 题乱序</span>
          </button>

          <button
            type="button"
            class="quick-card"
            @click="startWrongPractice()"
          >
            <span class="quick-icon wrong">
              <RotateCcw :size="18" />
            </span>
            <span class="quick-title">错题</span>
            <span class="quick-sub">{{ stats.wrong }} 题待练</span>
          </button>

          <button type="button" class="quick-card" @click="startStarPractice">
            <span class="quick-icon star">
              <Star :size="18" />
            </span>
            <span class="quick-title">收藏</span>
            <span class="quick-sub">{{ stats.star }} 题已存</span>
          </button>
        </section>

        <!-- Chapter list with progress -->
        <section aria-label="章节列表">
          <div class="section-header" style="margin-bottom: 10px">
            <h2 class="section-title">章节进度</h2>
            <span class="section-meta">共 {{ chapterStats.length }} 章</span>
          </div>

          <div v-if="chapterStats.length === 0" class="card state-card">
            <p class="state-desc">当前项目暂无章节数据。</p>
          </div>

          <div v-else class="chapter-list">
            <button
              v-for="chapter in chapterStats"
              :key="chapter.id"
              type="button"
              class="chapter-card"
              :disabled="chapter.total === 0"
              @click="startChapterPractice(chapter.id, chapter.title)"
            >
              <div class="chapter-row">
                <span class="chapter-name">{{ chapter.title }}</span>
                <span class="chapter-right">
                  <span>{{ chapter.done }}/{{ chapter.total }}</span>
                  <ChevronRight :size="16" />
                </span>
              </div>

              <div class="progress-track">
                <div
                  class="progress-fill"
                  :style="{ width: `${chapter.percent}%` }"
                />
              </div>

              <div class="chapter-foot">
                <span>进度 {{ chapter.percent }}%</span>
                <span v-if="chapter.wrong > 0" class="pill pill-red">
                  错题 {{ chapter.wrong }}
                </span>
                <span
                  v-else-if="chapter.total > 0 && chapter.done === chapter.total"
                  class="pill pill-green"
                >
                  已全部完成
                </span>
                <span v-else>点击开始</span>
              </div>
            </button>
          </div>
        </section>
      </template>

      <!-- Tab 2: 题库 -->
      <template v-else-if="activeTab === 'bank'">
        <div class="search-box">
          <Search :size="16" style="color: var(--text-muted); flex-shrink: 0" />
          <input
            v-model="bankQuery"
            type="search"
            placeholder="搜索题干关键词或章节..."
            aria-label="搜索题库"
          />
        </div>

        <div class="chip-scroll" role="group" aria-label="章节筛选">
          <button
            type="button"
            class="chip"
            :class="{ active: bankChapterId === 'all' }"
            @click="bankChapterId = 'all'"
          >
            全部章节
          </button>
          <button
            v-for="chapter in projectDetail.chapters"
            :key="chapter.id"
            type="button"
            class="chip"
            :class="{ active: bankChapterId === chapter.id }"
            @click="bankChapterId = chapter.id"
          >
            {{ chapter.title }}
          </button>
        </div>

        <div class="chip-scroll" role="group" aria-label="状态筛选">
          <button
            type="button"
            class="chip"
            :class="{ active: bankStatus === 'all' }"
            @click="bankStatus = 'all'"
          >
            全部 ({{ stats.total }})
          </button>
          <button
            type="button"
            class="chip"
            :class="{ active: bankStatus === 'undone' }"
            @click="bankStatus = 'undone'"
          >
            未做 ({{ Math.max(0, stats.total - stats.done) }})
          </button>
          <button
            type="button"
            class="chip"
            :class="{ active: bankStatus === 'wrong' }"
            @click="bankStatus = 'wrong'"
          >
            错题 ({{ stats.wrong }})
          </button>
          <button
            type="button"
            class="chip"
            :class="{ active: bankStatus === 'star' }"
            @click="bankStatus = 'star'"
          >
            收藏 ({{ stats.star }})
          </button>
        </div>

        <div class="section-header">
          <h2 class="section-title">题目列表</h2>
          <span class="section-meta">{{ filteredBankQuestions.length }} 题</span>
        </div>

        <div v-if="filteredBankQuestions.length === 0" class="card state-card">
          <div class="state-icon">
            <Library :size="22" />
          </div>
          <h3 class="state-title">没有匹配的题目</h3>
          <p class="state-desc">尝试切换筛选条件或清空搜索关键词。</p>
          <button
            type="button"
            class="btn btn-secondary btn-sm"
            @click="resetBankFilters"
          >
            重置筛选
          </button>
        </div>

        <div v-else class="question-list">
          <article
            v-for="q in filteredBankQuestions"
            :key="q.id"
            class="question-row-card"
          >
            <div class="question-row-top">
              <div class="question-tags">
                <span class="pill pill-muted">
                  {{ chaptersById[q.chapterId] ?? '未分组' }}
                </span>
                <span v-if="q.wrong" class="pill pill-red">错题</span>
                <span v-else-if="q.done" class="pill pill-green">已掌握</span>
                <span v-else class="pill pill-muted">未做</span>
              </div>

              <button
                type="button"
                class="star-icon-btn"
                :class="{ starred: q.star }"
                :disabled="Boolean(starringQuestionId)"
                :aria-label="q.star ? '取消收藏' : '收藏题目'"
                @click="handleToggleStar(q.id)"
              >
                <Star :size="15" :fill="q.star ? 'currentColor' : 'none'" />
              </button>
            </div>

            <button
              type="button"
              class="question-preview-btn"
              @click="startFromQuestionList('题库练习', filteredBankQuestions, q.id)"
            >
              <span>{{ q.before }}</span>
              <span class="inline-blank-preview">____</span>
              <span>{{ q.after }}</span>
            </button>
          </article>
        </div>
      </template>

      <!-- Tab 3: 复习 -->
      <template v-else-if="activeTab === 'review'">
        <SpacedPanel
          :key="currentUser.id + ':' + projectDetail.id"
          :project="projectDetail"
          @practice="startSpacedReview"
        />
        <div class="segmented" role="tablist" aria-label="复习分类">
          <button
            type="button"
            role="tab"
            class="segment-btn"
            :class="{ active: reviewFilter === 'wrong' }"
            :aria-selected="reviewFilter === 'wrong'"
            @click="reviewFilter = 'wrong'"
          >
            <RotateCcw :size="15" />
            <span>错题本 ({{ wrongQuestions.length }})</span>
          </button>
          <button
            type="button"
            role="tab"
            class="segment-btn"
            :class="{ active: reviewFilter === 'star' }"
            :aria-selected="reviewFilter === 'star'"
            @click="reviewFilter = 'star'"
          >
            <Star :size="15" />
            <span>收藏夹 ({{ starredQuestions.length }})</span>
          </button>
        </div>

        <button
          v-if="reviewQuestions.length > 0"
          type="button"
          class="btn btn-primary btn-block"
          @click="
            reviewFilter === 'wrong'
              ? startWrongPractice()
              : startStarPractice()
          "
        >
          <span>
            {{
              reviewFilter === 'wrong'
                ? `开始错题重练（${wrongQuestions.length} 题）`
                : `练习收藏题目（${starredQuestions.length} 题）`
            }}
          </span>
          <ArrowRight :size="16" />
        </button>

        <div v-if="reviewQuestions.length === 0" class="card state-card">
          <div class="state-icon">
            <RotateCcw v-if="reviewFilter === 'wrong'" :size="22" />
            <Star v-else :size="22" />
          </div>
          <h3 class="state-title">
            {{ reviewFilter === 'wrong' ? '暂无错题记录' : '暂无收藏题目' }}
          </h3>
          <p class="state-desc">
            {{
              reviewFilter === 'wrong'
                ? '答错或点击“不会”的题目会自动收录到这里，方便集中重练。'
                : '练习或浏览题库时点击星标，即可收藏重点题目。'
            }}
          </p>
          <button
            type="button"
            class="btn btn-primary btn-sm"
            @click="activeTab = 'practice'"
          >
            去练习
          </button>
        </div>

        <div v-else class="question-list">
          <article
            v-for="q in reviewQuestions"
            :key="q.id"
            class="question-row-card"
          >
            <div class="question-row-top">
              <div class="question-tags">
                <span class="pill pill-muted">
                  {{ chaptersById[q.chapterId] ?? '未分组' }}
                </span>
                <span v-if="q.wrong" class="pill pill-red">错题</span>
                <span v-if="q.star" class="pill pill-amber">已收藏</span>
              </div>

              <button
                type="button"
                class="star-icon-btn"
                :class="{ starred: q.star }"
                :disabled="Boolean(starringQuestionId)"
                :aria-label="q.star ? '取消收藏' : '收藏题目'"
                @click="handleToggleStar(q.id)"
              >
                <Star :size="15" :fill="q.star ? 'currentColor' : 'none'" />
              </button>
            </div>

            <button
              type="button"
              class="question-preview-btn"
              @click="
                startFromQuestionList(
                  reviewFilter === 'wrong' ? '错题重练' : '收藏练习',
                  reviewQuestions,
                  q.id,
                )
              "
            >
              <span>{{ q.before }}</span>
              <span class="inline-blank-preview">____</span>
              <span>{{ q.after }}</span>
            </button>
          </article>
        </div>
      </template>

      <!-- Tab 4: 审核工作台 -->
      <ReviewStudioView
        :preferred-id="studioTarget"
        :user-id="currentUser.id"
        v-else-if="activeTab === 'studio'"
        :key="`studio-${currentUser.id}`"
        @unauthorized="handleUnauthorized"
        @projects-changed="void refreshProjectsSilently()"
        @open-practice="handleOpenPracticeForProject"
      />

      <!-- Tab 5: 统计 -->
      <template v-else-if="activeTab === 'stats'">
        <TrendPanel :key="projectDetail.id" :project="projectDetail" />
        <section class="card stats-hero-card" aria-label="掌握统计">
          <div class="chapter-row">
            <div>
              <div class="kpi-label">当前项目学习概览</div>
              <h2 class="section-title" style="margin-top: 2px">
                {{ projectDetail.title }}
              </h2>
            </div>
            <span class="pill pill-green">掌握率 {{ stats.accuracyPercent }}%</span>
          </div>

          <div class="progress-track" style="height: 8px">
            <div
              class="progress-fill"
              :style="{ width: `${stats.progressPercent}%` }"
            />
          </div>

          <div class="chapter-foot">
            <span>已完成 {{ stats.done }} / {{ stats.total }} 题</span>
            <span>进度 {{ stats.progressPercent }}%</span>
          </div>
        </section>

        <section class="stats-kpi-grid" aria-label="核心指标">
          <div class="card kpi-card">
            <span class="kpi-label">总题数</span>
            <span class="kpi-value">{{ stats.total }}</span>
          </div>
          <div class="card kpi-card">
            <span class="kpi-label">已掌握</span>
            <span class="kpi-value accent">{{ stats.mastered }}</span>
          </div>
          <div class="card kpi-card">
            <span class="kpi-label">待攻克错题</span>
            <span class="kpi-value danger">{{ stats.wrong }}</span>
          </div>
          <div class="card kpi-card">
            <span class="kpi-label">收藏题目</span>
            <span class="kpi-value warning">{{ stats.star }}</span>
          </div>
        </section>

        <section aria-label="章节完成度">
          <div class="section-header" style="margin-bottom: 10px">
            <h2 class="section-title">章节完成度</h2>
            <span class="section-meta">点击章节去练习</span>
          </div>
          <div class="chapter-list">
            <button
              v-for="chapter in chapterStats"
              :key="chapter.id"
              type="button"
              class="chapter-card"
              :disabled="chapter.total === 0"
              @click="startChapterPractice(chapter.id, chapter.title)"
            >
              <div class="chapter-row">
                <span class="chapter-name">{{ chapter.title }}</span>
                <span class="chapter-right">{{ chapter.percent }}%</span>
              </div>
              <div class="progress-track">
                <div
                  class="progress-fill"
                  :style="{ width: `${chapter.percent}%` }"
                />
              </div>
              <div class="chapter-foot">
                <span>已做 {{ chapter.done }} / {{ chapter.total }}</span>
                <span>错题 {{ chapter.wrong }}</span>
              </div>
            </button>
          </div>
        </section>

        <section v-if="projects.length > 1" aria-label="全部项目进度">
          <div class="section-header" style="margin-bottom: 10px">
            <h2 class="section-title">全部项目</h2>
            <span class="section-meta">点击切换</span>
          </div>
          <div class="chapter-list">
            <button
              v-for="item in projects"
              :key="item.id"
              type="button"
              class="project-stat-row"
              :class="{ active: item.id === selectedProjectId }"
              :disabled="isMutationPending"
              @click="selectProject(item.id)"
            >
              <div class="project-option-main">
                <div class="project-option-title">{{ item.title }}</div>
                <div class="project-option-meta">
                  已做 {{ item.done }}/{{ item.total }} · 错题 {{ item.wrong }} · 收藏
                  {{ item.star }}
                </div>
              </div>
              <span class="pill pill-green">
                {{ item.total > 0 ? Math.round((item.done / item.total) * 100) : 0 }}%
              </span>
            </button>
          </div>
        </section>
      </template>
      </template>
    </main>

    <!-- Bottom navigation: 练习 / 题库 / 复习 / 统计 -->
    <nav
      v-if="currentUser && !checkingAuth && !activeSession"
      class="bottom-nav"
      aria-label="主导航"
    >
      <button
        type="button"
        class="nav-item"
        :class="{ active: activeTab === 'practice' }"
        :aria-current="activeTab === 'practice' ? 'page' : undefined"
        @click="switchTab('practice')"
      >
        <BookOpen :size="20" />
        <span>练习</span>
      </button>

      <button
        type="button"
        class="nav-item"
        :class="{ active: activeTab === 'bank' }"
        :aria-current="activeTab === 'bank' ? 'page' : undefined"
        @click="switchTab('bank')"
      >
        <Library :size="20" />
        <span>题库</span>
      </button>

      <button
        type="button"
        class="nav-item"
        :class="{ active: activeTab === 'review' }"
        :aria-current="activeTab === 'review' ? 'page' : undefined"
        @click="switchTab('review')"
      >
        <RotateCcw :size="20" />
        <span>复习</span>
        <span v-if="stats.wrong > 0" class="nav-badge">
          {{ stats.wrong > 99 ? '99+' : stats.wrong }}
        </span>
      </button>

      <button
        type="button"
        class="nav-item"
        :class="{ active: activeTab === 'studio' }"
        :aria-current="activeTab === 'studio' ? 'page' : undefined"
        @click="switchTab('studio')"
      >
        <ClipboardCheck :size="20" />
        <span>审核</span>
      </button>

      <button
        type="button"
        class="nav-item"
        :class="{ active: activeTab === 'stats' }"
        :aria-current="activeTab === 'stats' ? 'page' : undefined"
        @click="switchTab('stats')"
      >
        <BarChart3 :size="20" />
        <span>统计</span>
      </button>
    </nav>
  </div>
</template>
