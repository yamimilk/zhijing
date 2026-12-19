export interface UserInfo {
  id: string
  username: string
  displayName: string
}

export interface AuthSessionResponse {
  user: UserInfo
}

export interface ProjectSummary {
  id: string
  stableId: string
  version: number
  title: string
  isDemo?: boolean
  total: number
  done: number
  wrong: number
  star: number
}

export interface ChapterItem {
  id: string
  stableId: string
  title: string
}

export type QuestionKind = 'cloze' | 'single' | 'multi' | 'judge' | 'short' | 'card'

export interface QuestionItem {
  id: string
  stableId: string
  version: number
  chapterId: string
  before: string
  after: string
  kind?: QuestionKind
  options?: string[]
  proposal?: string
  done: boolean
  wrong: boolean
  star: boolean
}

export interface ProjectDetail {
  id: string
  stableId: string
  version: number
  title: string
  isDemo?: boolean
  chapters: ChapterItem[]
  questions: QuestionItem[]
}

export interface AnswerResponse {
  correct: boolean
  answer: string
  source: string
  location: string
  questionStableId: string
  version: number
}

export interface StarResponse {
  star: boolean
}

export type ReviewQuestionStatus =
  | 'draft'
  | 'pending_review'
  | 'approved'
  | 'rejected'
  | 'suspended'

export interface WorkspaceStatusCounts {
  draft: number
  pending_review: number
  approved: number
  rejected: number
  suspended: number
}

export interface WorkspaceProjectSummary {
  id: string
  stableId: string
  title: string
  description: string
  version: number
  passageCount: number
  counts: WorkspaceStatusCounts
  createdAt: string
}

export type ParseStatus = 'parsed' | 'needs_review' | 'failed'

export interface SourceDocumentItem {
  id: string
  projectId: string
  filename: string
  fileExt: string
  fileHash: string
  byteSize: number
  parserVersion: string
  parseStatus: ParseStatus
  parseError: string
  passageCount: number
  version: number
  createdAt: string
  updatedAt: string
}

export interface SourcePassageItem {
  id: string
  projectId: string
  documentId?: string | null
  chapterTitle: string
  location: string
  content: string
  sourceHash: string
  hasConflict: boolean
  conflictNote: string
  superseded?: boolean
  version: number
  createdAt: string
}

export interface ReviewAuditLogItem {
  id: string
  action: string
  fromStatus: string
  toStatus: string
  note: string
  createdAt: string
}

export interface ReviewQuestionItem {
  kind?: QuestionKind
  options?: string[]
  proposal?: string
  id: string
  stableId: string
  projectId: string
  passageId: string
  chapterTitle: string
  keypointTitle: string
  reason: string
  startOffset: number
  endOffset: number
  before: string
  answer: string
  after: string
  source: string
  location: string
  status: ReviewQuestionStatus
  reviewNote: string
  version: number
  evidenceOk: boolean
  publishable: boolean
  blockReasons: string[]
  createdAt: string
  updatedAt: string
  auditLogs: ReviewAuditLogItem[]
}

export interface WorkspaceDetail {
  project: WorkspaceProjectSummary
  documents: SourceDocumentItem[]
  passages: SourcePassageItem[]
  questions: ReviewQuestionItem[]
}

export interface UploadDocumentResponse {
  document: SourceDocumentItem
  passages: SourcePassageItem[]
  suspendedCount?: number
}

export type ExamDocType = 'material' | 'exam' | 'exam_with_answers' | 'bank'

export interface ExamAnalysisItem {
  title: string
  question: string
  answer: string
}

export interface ExamAnalysisResponse {
  version: number
  imported: boolean
  type: ExamDocType
  items: ExamAnalysisItem[]
}

export interface ExamImportResponse {
  count: number
}

export interface ExtractCandidatesResponse {
  created: ReviewQuestionItem[]
  skipped: number
  gapReason: string | null
}

export interface LlmStatusResponse {
  configured: boolean
  model: string
  host: string
  reason: string | null
}

export interface LlmRejectedCandidate {
  answer: string
  reason: string
}

export interface LlmGenerateCandidatesResponse {
  created: ReviewQuestionItem[]
  skipped: number
  rejected: LlmRejectedCandidate[]
  gapReason: string | null
  model: string
}

export type NavTab = 'practice' | 'bank' | 'review' | 'studio' | 'stats'

export type ReviewFilter = 'wrong' | 'star'

export type BankStatusFilter = 'all' | 'undone' | 'wrong' | 'star'

export type PracticeMode = 'continue' | 'random' | 'wrong' | 'star' | 'chapter' | 'single'

export interface PracticeSession {
  title: string
  mode: PracticeMode
  questionIds: string[]
  startIndex: number
}
