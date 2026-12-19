<script setup lang="ts">
import { computed, ref } from 'vue'
import type { ProjectSummary } from '../types'

const props = defineProps<{ projects: ProjectSummary[] }>()
const emit = defineEmits<{ (e: 'open', id: string): void }>()

const steps = ['上传资料', '配置个人模型', '生成记忆题', '原文审核', '背诵'] as const
const title = ref('')
const creating = ref(false)
const error = ref('')

const personalProjects = computed(() => props.projects.filter((p) => !p.isDemo))

async function createProject() {
  const name = title.value.trim()
  if (!name || creating.value) return
  creating.value = true
  error.value = ''
  try {
    const res = await fetch('/api/workspace/projects', {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ title: name }),
    })
    const data: { id?: string; detail?: string; message?: string; error?: string } =
      await res.json().catch(() => ({}))
    const id = typeof data?.id === 'string' ? data.id.trim() : ''
    if (!res.ok || !id) {
      throw new Error(data?.detail || data?.message || data?.error || '创建失败，请重试')
    }
    title.value = ''
    emit('open', id)
  } catch (err) {
    error.value = err instanceof Error ? err.message : '网络异常，请重试'
  } finally {
    creating.value = false
  }
}
</script>

<template>
  <section class="ph-card" aria-label="我的学习项目">
    <div class="ph-head">
      <h2 class="ph-title">我的学习项目</h2>
      <span class="ph-badge">{{ personalProjects.length }} 个</span>
    </div>
    <ol class="ph-steps" aria-label="学习流程">
      <li v-for="(s, i) in steps" :key="s" class="ph-step">
        <span>{{ s }}</span><i v-if="i < steps.length - 1" aria-hidden="true">→</i>
      </li>
    </ol>
    <form class="ph-form" @submit.prevent="createProject">
      <input v-model="title" class="ph-input" type="text" maxlength="60" placeholder="新建学习项目，如：民法典背诵" :disabled="creating" />
      <button class="ph-btn" type="submit" :disabled="creating || !title.trim()">{{ creating ? '创建中' : '新建' }}</button>
    </form>
    <p v-if="error" class="ph-err" role="alert">{{ error }}</p>
    <ul v-if="personalProjects.length" class="ph-list">
      <li v-for="p in personalProjects" :key="p.id">
        <button type="button" class="ph-item" @click="emit('open', p.id)">
          <span class="ph-item-main">
            <strong class="ph-name">{{ p.title }}</strong>
            <small class="ph-meta">{{ p.total ? `${p.done}/${p.total}题` : '待上传资料' }}<template v-if="p.wrong"> · 错{{ p.wrong }}</template><template v-if="p.star"> · 藏{{ p.star }}</template></small>
          </span>
          <span class="ph-go">资料工作台 ›</span>
        </button>
      </li>
    </ul>
    <p v-else class="ph-empty">暂无个人项目，新建后进入资料工作台开始准备题库</p>
  </section>
</template>

<style scoped>
.ph-card { box-sizing: border-box; margin: 0 0 12px; padding: 14px; border-radius: 16px; background: linear-gradient(180deg, #fff 0%, #f8fafc 100%); border: 1px solid #e2e8f0; box-shadow: 0 4px 14px rgba(15, 23, 42, .05); color: #0f172a; }
.ph-card * { box-sizing: border-box; }
.ph-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; margin-bottom: 8px; }
.ph-title { margin: 0; font-size: 15px; font-weight: 700; letter-spacing: -.01em; }
.ph-badge { padding: 2px 8px; border-radius: 999px; background: #eff6ff; color: #1d4ed8; font-size: 11px; font-weight: 600; }
.ph-steps { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 3px; list-style: none; margin: 0 0 10px; padding: 7px 9px; border-radius: 10px; background: #f1f5f9; font-size: 11px; line-height: 1.4; color: #475569; }
.ph-step { display: inline-flex; align-items: center; gap: 3px; white-space: nowrap; }
.ph-step i { font-style: normal; color: #94a3b8; }
.ph-form { display: flex; gap: 8px; }
.ph-input { flex: 1; min-width: 0; height: 38px; padding: 0 12px; border: 1px solid #cbd5e1; border-radius: 10px; background: #fff; font-size: 14px; color: #0f172a; outline: none; }
.ph-input:focus { border-color: #2563eb; box-shadow: 0 0 0 3px rgba(37, 99, 235, .12); }
.ph-btn { flex-shrink: 0; height: 38px; padding: 0 14px; border: 0; border-radius: 10px; background: #2563eb; color: #fff; font-size: 13px; font-weight: 600; cursor: pointer; }
.ph-btn:disabled { opacity: .5; cursor: not-allowed; }
.ph-err { margin: 6px 0 0; font-size: 12px; color: #dc2626; }
.ph-list { list-style: none; margin: 10px 0 0; padding: 0; display: grid; gap: 6px; }
.ph-item { width: 100%; display: flex; align-items: center; justify-content: space-between; gap: 10px; padding: 10px 12px; border: 1px solid #e2e8f0; border-radius: 12px; background: #fff; text-align: left; cursor: pointer; transition: border-color .15s, background .15s; }
.ph-item:hover, .ph-item:active { border-color: #93c5fd; background: #f8fbff; }
.ph-item-main { min-width: 0; display: flex; flex-direction: column; gap: 2px; }
.ph-name { font-size: 14px; font-weight: 600; color: #0f172a; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.ph-meta { font-size: 11px; color: #64748b; }
.ph-go { flex-shrink: 0; padding: 4px 8px; border-radius: 8px; background: #eff6ff; color: #1d4ed8; font-size: 12px; font-weight: 600; }
.ph-empty { margin: 10px 0 0; font-size: 12px; color: #64748b; text-align: center; }
</style>
