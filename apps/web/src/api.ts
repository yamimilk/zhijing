import type {
  AnswerResponse,
  AuthSessionResponse,
  ExamAnalysisResponse,
  ExamImportResponse,
  ExtractCandidatesResponse,
  LlmGenerateCandidatesResponse,
  LlmStatusResponse,
  ProjectDetail,
  ProjectSummary,
  ReviewQuestionItem,
  SourcePassageItem,
  StarResponse,
  UploadDocumentResponse,
  WorkspaceDetail,
  WorkspaceProjectSummary,
} from './types'

export class ApiError extends Error {
  status?: number

  constructor(message: string, status?: number) {
    super(message)
    this.name = 'ApiError'
    this.status = status
  }
}

export function isUnauthorizedError(err: unknown): boolean {
  return err instanceof ApiError && err.status === 401
}

export function isAbortError(err: unknown): boolean {
  return err instanceof DOMException && err.name === 'AbortError'
}

interface ErrorPayload {
  error?: unknown
}

async function requestJson<T>(url: string, init?: RequestInit): Promise<T> {
  let response: Response
  try {
    const headers = new Headers(init?.headers)
    headers.set('Accept', 'application/json')
    if (
      init?.body !== undefined &&
      typeof init.body === 'string' &&
      !headers.has('Content-Type')
    ) {
      headers.set('Content-Type', 'application/json')
    }
    response = await fetch(url, { credentials: 'same-origin', ...init, headers })
  } catch (err: unknown) {
    if (isAbortError(err)) {
      throw err
    }
    throw new ApiError('网络连接失败，请检查服务是否启动后重试')
  }

  const rawText = await response.text()
  let parsed: unknown = null
  if (rawText) {
    try {
      parsed = JSON.parse(rawText)
    } catch {
      if (!response.ok) {
        throw new ApiError(`请求失败（HTTP ${response.status}）`, response.status)
      }
      throw new ApiError('服务端返回的数据格式无效', response.status)
    }
  }

  if (!response.ok) {
    const serverError =
      parsed && typeof parsed === 'object' && 'error' in parsed
        ? (parsed as ErrorPayload).error
        : undefined
    const message =
      typeof serverError === 'string' && serverError.trim().length > 0
        ? serverError
        : `请求失败（HTTP ${response.status}）`
    throw new ApiError(message, response.status)
  }

  return parsed as T
}

export function getErrorMessage(err: unknown, fallback = '加载失败，请重试'): string {
  if (err instanceof Error && err.message.trim().length > 0) {
    return err.message
  }
  return fallback
}

export function fetchCurrentUser(signal?: AbortSignal): Promise<AuthSessionResponse> {
  return requestJson<AuthSessionResponse>('/api/auth/me', { signal })
}

export function registerAccount(payload: {
  username: string
  password: string
  displayName?: string
}): Promise<AuthSessionResponse> {
  return requestJson<AuthSessionResponse>('/api/auth/register', {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export function loginAccount(payload: {
  username: string
  password: string
}): Promise<AuthSessionResponse> {
  return requestJson<AuthSessionResponse>('/api/auth/login', {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export function logoutAccount(): Promise<{ ok: boolean }> {
  return requestJson<{ ok: boolean }>('/api/auth/logout', {
    method: 'POST',
  })
}

export function fetchProjects(signal?: AbortSignal): Promise<ProjectSummary[]> {
  return requestJson<ProjectSummary[]>('/api/projects', { signal })
}

export function fetchProjectDetail(
  projectId: string,
  signal?: AbortSignal,
): Promise<ProjectDetail> {
  return requestJson<ProjectDetail>(
    `/api/projects/${encodeURIComponent(projectId)}`,
    { signal },
  )
}

export function submitQuestionAnswer(
  projectId: string,
  questionId: string,
  answer: string,
  durationSeconds = 0,
): Promise<AnswerResponse> {
  return requestJson<AnswerResponse>(
    `/api/projects/${encodeURIComponent(projectId)}/questions/${encodeURIComponent(questionId)}/answer`,
    {
      method: 'POST',
      body: JSON.stringify({ answer, durationSeconds }),
    },
  )
}

export function updateQuestionStar(
  projectId: string,
  questionId: string,
  star: boolean,
): Promise<StarResponse> {
  return requestJson<StarResponse>(
    `/api/projects/${encodeURIComponent(projectId)}/questions/${encodeURIComponent(questionId)}/star`,
    {
      method: 'PUT',
      body: JSON.stringify({ star }),
    },
  )
}

export function fetchWorkspaceProjects(
  signal?: AbortSignal,
): Promise<WorkspaceProjectSummary[]> {
  return requestJson<WorkspaceProjectSummary[]>('/api/workspace/projects', { signal })
}

export function createWorkspaceProject(payload: {
  title: string
  description?: string
}): Promise<WorkspaceProjectSummary> {
  return requestJson<WorkspaceProjectSummary>('/api/workspace/projects', {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export function fetchWorkspaceDetail(
  projectId: string,
  signal?: AbortSignal,
): Promise<WorkspaceDetail> {
  return requestJson<WorkspaceDetail>(
    `/api/workspace/projects/${encodeURIComponent(projectId)}`,
    { signal },
  )
}

export function createSourcePassage(
  projectId: string,
  payload: { chapterTitle: string; location?: string; content: string },
): Promise<SourcePassageItem> {
  return requestJson<SourcePassageItem>(
    `/api/workspace/projects/${encodeURIComponent(projectId)}/passages`,
    {
      method: 'POST',
      body: JSON.stringify(payload),
    },
  )
}

export function updatePassageConflict(
  projectId: string,
  passageId: string,
  payload: { hasConflict: boolean; conflictNote?: string },
): Promise<{ passage: SourcePassageItem; suspendedCount: number }> {
  return requestJson<{ passage: SourcePassageItem; suspendedCount: number }>(
    `/api/workspace/projects/${encodeURIComponent(projectId)}/passages/${encodeURIComponent(passageId)}/conflict`,
    {
      method: 'PUT',
      body: JSON.stringify(payload),
    },
  )
}

export function deleteSourcePassage(
  projectId: string,
  passageId: string,
): Promise<{ ok: boolean; removedQuestions: number }> {
  return requestJson<{ ok: boolean; removedQuestions: number }>(
    `/api/workspace/projects/${encodeURIComponent(projectId)}/passages/${encodeURIComponent(passageId)}`,
    {
      method: 'DELETE',
    },
  )
}

export function extractPassageCandidates(
  projectId: string,
  passageId: string,
): Promise<ExtractCandidatesResponse> {
  return requestJson<ExtractCandidatesResponse>(
    `/api/workspace/projects/${encodeURIComponent(projectId)}/passages/${encodeURIComponent(passageId)}/extract`,
    {
      method: 'POST',
    },
  )
}

export function fetchLlmStatus(signal?: AbortSignal, pid?: string): Promise<LlmStatusResponse> {
  return requestJson<LlmStatusResponse>('/api/workspace/llm/status' + (pid ? '?pid=' + encodeURIComponent(pid) : ''), { signal })
}

export function generatePassageCandidates(
  projectId: string,
  passageId: string,
  payload: { confirmedHost: string },
  signal?: AbortSignal,
): Promise<LlmGenerateCandidatesResponse> {
  return requestJson<LlmGenerateCandidatesResponse>(
    `/api/workspace/projects/${encodeURIComponent(projectId)}/passages/${encodeURIComponent(passageId)}/generate`,
    {
      method: 'POST',
      body: JSON.stringify(payload),
      signal,
    },
  )
}

export function createReviewQuestion(
  projectId: string,
  payload: {
    passageId: string
    keypointTitle: string
    startOffset: number
    endOffset: number
    reason?: string
    submitForReview?: boolean
  },
): Promise<ReviewQuestionItem> {
  return requestJson<ReviewQuestionItem>(
    `/api/workspace/projects/${encodeURIComponent(projectId)}/questions`,
    {
      method: 'POST',
      body: JSON.stringify(payload),
    },
  )
}

export function transitionReviewQuestion(
  projectId: string,
  questionId: string,
  payload: { action: string; note?: string; expectedVersion?: number },
): Promise<ReviewQuestionItem> {
  return requestJson<ReviewQuestionItem>(
    `/api/workspace/projects/${encodeURIComponent(projectId)}/questions/${encodeURIComponent(questionId)}/transition`,
    {
      method: 'POST',
      body: JSON.stringify(payload),
    },
  )
}

export function uploadWorkspaceDocument(
  projectId: string,
  file: File,
): Promise<UploadDocumentResponse> {
  return requestJson<UploadDocumentResponse>(
    `/api/workspace/projects/${encodeURIComponent(projectId)}/documents?filename=${encodeURIComponent(file.name)}`,
    {
      method: 'POST',
      headers: {
        'Content-Type': file.type || 'application/octet-stream',
      },
      body: file,
    },
  )
}

export function replaceWorkspaceDocument(
  projectId: string,
  documentId: string,
  file: File,
): Promise<UploadDocumentResponse> {
  return requestJson<UploadDocumentResponse>(
    `/api/workspace/projects/${encodeURIComponent(projectId)}/documents/${encodeURIComponent(documentId)}/replace?filename=${encodeURIComponent(file.name)}`,
    {
      method: 'PUT',
      headers: {
        'Content-Type': file.type || 'application/octet-stream',
      },
      body: file,
    },
  )
}

export function deleteWorkspaceDocument(
  projectId: string,
  documentId: string,
): Promise<{ ok: boolean; removedQuestions: number }> {
  return requestJson<{ ok: boolean; removedQuestions: number }>(
    `/api/workspace/projects/${encodeURIComponent(projectId)}/documents/${encodeURIComponent(documentId)}`,
    {
      method: 'DELETE',
    },
  )
}

export function fetchDocumentExam(
  projectId: string,
  documentId: string,
  signal?: AbortSignal,
): Promise<ExamAnalysisResponse> {
  return requestJson<ExamAnalysisResponse>(
    `/api/workspace/projects/${encodeURIComponent(projectId)}/documents/${encodeURIComponent(documentId)}/exam`,
    { signal },
  )
}

export function importDocumentExam(
  projectId: string,
  documentId: string,
  version: number,
): Promise<ExamImportResponse> {
  return requestJson<ExamImportResponse>(
    `/api/workspace/projects/${encodeURIComponent(projectId)}/documents/${encodeURIComponent(documentId)}/exam?version=${version}`,
    {
      method: 'POST',
    },
  )
}
