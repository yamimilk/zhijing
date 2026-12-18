export interface ProjectSummary {
  id: string
  title: string
  total: number
  done: number
  wrong: number
  star: number
}

export interface ChapterItem {
  id: string
  title: string
}

export interface QuestionItem {
  id: string
  chapterId: string
  before: string
  after: string
  done: boolean
  wrong: boolean
  star: boolean
}

export interface ProjectDetail {
  id: string
  title: string
  chapters: ChapterItem[]
  questions: QuestionItem[]
}

export interface AnswerResponse {
  correct: boolean
  answer: string
  source: string
  location: string
}

export interface StarResponse {
  star: boolean
}

export type NavTab = 'practice' | 'bank' | 'review' | 'stats'

export type ReviewFilter = 'wrong' | 'star'

export type BankStatusFilter = 'all' | 'undone' | 'wrong' | 'star'

export type PracticeMode = 'continue' | 'random' | 'wrong' | 'star' | 'chapter' | 'single'

export interface PracticeSession {
  title: string
  mode: PracticeMode
  questionIds: string[]
  startIndex: number
}
