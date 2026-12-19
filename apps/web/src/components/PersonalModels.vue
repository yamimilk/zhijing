<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
type Role = 'generate' | 'review'
type Provider = 'deepseek' | 'openai' | 'gemini'
interface RoleCfg { provider: Provider; model: string; configured: boolean }
interface PersonalCfg { generate: RoleCfg | null; review: RoleCfg | null }

const ROLES: { id: Role; label: string }[] = [{ id: 'generate', label: '生成' }, { id: 'review', label: '审核' }]
const PROVIDERS: Provider[] = ['deepseek', 'openai', 'gemini']
const props = defineProps<{ pid?: string }>()
const emit = defineEmits<{ (e: 'changed'): void }>()

const open = ref(false), busy = ref(false), err = ref(''), msg = ref('')
const confirmDel = ref<Role | null>(null)
const cfg = ref<PersonalCfg>({ generate: null, review: null })
const form = reactive<{ role: Role; provider: Provider; model: string; apiKey: string }>({ role: 'generate', provider: 'deepseek', model: '', apiKey: '' })
let seq = 0

const pid = computed(() => props.pid?.trim() || '')
const isProject = computed(() => pid.value.length > 0)
const apiUrl = () => (isProject.value ? `/api/workspace/projects/${encodeURIComponent(pid.value)}/personal` : '/api/workspace/personal')
const roleLabel = (r: Role) => (r === 'generate' ? '生成' : '审核')
const statusCls = (c: RoleCfg | null) => (!c ? 'def' : c.configured ? 'ok' : 'warn')
const statusTag = (c: RoleCfg | null) => (!c ? '默认' : c.configured ? '已配' : '未配')
const statusVal = (c: RoleCfg | null) => (c ? `${c.provider}/${c.model}` : isProject.value ? '未设置，回退账号个人/预设' : '未设置，回退管理员预设')
const scopeNote = computed(() =>
  isProject.value
    ? '密钥由后端加密保存，不回显；优先级：项目个人 > 账号个人 > 管理员预设，未设角色自动回退；生成与审核模型名须不同。'
    : '账号级个人密钥由后端加密保存，不回显；优先级：项目个人 > 账号个人 > 管理员预设，未设角色回退管理员预设；生成与审核模型名须不同。',
)
const toRoleCfg = (c?: Partial<RoleCfg> | null): RoleCfg | null =>
  c && typeof c.provider === 'string' && typeof c.model === 'string'
    ? { provider: c.provider as Provider, model: c.model, configured: Boolean(c.configured) }
    : null
const setCfg = (d?: Partial<PersonalCfg> | null) => { cfg.value = { generate: toRoleCfg(d?.generate), review: toRoleCfg(d?.review) } }
const errText = (e: unknown, fb: string) => (e instanceof Error && e.message ? e.message : fb)

function pick(r: Role) {
  const cur = cfg.value[r]
  form.role = r
  form.provider = cur?.provider && PROVIDERS.includes(cur.provider) ? cur.provider : 'deepseek'
  form.model = cur?.model ?? ''
  form.apiKey = ''
  confirmDel.value = null; err.value = ''; msg.value = ''
}
async function request<T>(path: string, init?: RequestInit): Promise<T | null> {
  const res = await fetch(path, init)
  const data = await res.json().catch(() => null)
  const errMsg = data && typeof data === 'object' && 'error' in data && typeof (data as { error?: unknown }).error === 'string'
    ? (data as { error: string }).error.trim()
    : ''
  if (!res.ok) throw new Error(errMsg || `请求失败(${res.status})`)
  if (errMsg) throw new Error(errMsg)
  return data as T | null
}

async function load() {
  const id = ++seq
  setCfg(); pick(form.role); busy.value = true
  try {
    const d = await request<PersonalCfg>(apiUrl())
    if (id === seq) { setCfg(d); pick(form.role) }
  } catch (e) { if (id === seq) err.value = errText(e, '加载失败') }
  finally { if (id === seq) busy.value = false }
}
async function save() {
  err.value = ''; msg.value = ''
  const m = form.model.trim(), k = form.apiKey.trim()
  if (!m || !k) { err.value = !m ? '请填写模型名' : '请填写 API Key'; return }
  const other = cfg.value[form.role === 'generate' ? 'review' : 'generate']
  if (other?.model && other.model.trim().toLowerCase() === m.toLowerCase()) { err.value = '生成与审核模型名必须不同'; return }
  form.apiKey = ''
  const id = ++seq; busy.value = true
  try {
    const d = await request<PersonalCfg>(apiUrl(), {
      method: 'PUT', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ role: form.role, provider: form.provider, model: m, apiKey: k }),
    })
    if (id !== seq) return
    if (d && ('generate' in d || 'review' in d)) setCfg(d)
    else cfg.value = { ...cfg.value, [form.role]: { provider: form.provider, model: m, configured: true } }
    form.model = cfg.value[form.role]?.model ?? m; form.apiKey = ''; confirmDel.value = null
    msg.value = `${roleLabel(form.role)}模型已保存`; emit('changed')
  } catch (e) { if (id === seq) err.value = errText(e, '保存失败') }
  finally { if (id === seq) busy.value = false }
}
async function remove(r: Role) {
  const id = ++seq; err.value = ''; msg.value = ''; busy.value = true
  try {
    const d = await request<Partial<PersonalCfg>>(`${apiUrl()}/${r}`, { method: 'DELETE' })
    if (id !== seq) return
    if (d && ('generate' in d || 'review' in d)) setCfg(d)
    else cfg.value = { ...cfg.value, [r]: null }
    confirmDel.value = null; if (form.role === r) pick(r)
    msg.value = `已移除${roleLabel(r)}配置`; emit('changed')
  } catch (e) { if (id === seq) err.value = errText(e, '删除失败') }
  finally { if (id === seq) busy.value = false }
}
watch(pid, load, { immediate: true })
watch(open, (v) => { if (!v) { form.apiKey = ''; confirmDel.value = null } })
</script>

<template>
  <section class="pm">
    <button type="button" class="pm-hd" :aria-expanded="open" @click="open = !open">
      <span class="pm-hd-left">
        <span class="pm-title">个人模型</span>
        <span class="pm-scope">{{ isProject ? '项目级' : '账号级' }}</span>
      </span>
      <span class="pm-badges">
        <span v-for="r in ROLES" :key="r.id" class="pm-b" :class="statusCls(cfg[r.id])">{{ r.label }}:{{ statusTag(cfg[r.id]) }}</span>
        <span class="pm-arr">{{ open ? '▾' : '▸' }}</span>
      </span>
    </button>
    <div v-if="open" class="pm-bd">
      <div v-for="r in ROLES" :key="r.id" class="pm-row" :class="{ active: form.role === r.id }">
        <button type="button" class="pm-info" @click="pick(r.id)">
          <b>{{ r.label }}</b><span class="pm-b" :class="statusCls(cfg[r.id])">{{ statusTag(cfg[r.id]) }}</span>
          <span class="pm-val">{{ statusVal(cfg[r.id]) }}</span>
        </button>
        <template v-if="cfg[r.id]">
          <button v-if="confirmDel !== r.id" type="button" class="pm-btn del" :disabled="busy" @click="confirmDel = r.id">删除</button>
          <span v-else class="pm-cfm">
            <button type="button" class="pm-btn del" :disabled="busy" @click="remove(r.id)">确认</button>
            <button type="button" class="pm-btn" :disabled="busy" @click="confirmDel = null">取消</button>
          </span>
        </template>
      </div>
      <form class="pm-form" @submit.prevent="save">
        <div class="pm-tabs">
          <button v-for="r in ROLES" :key="r.id" type="button" class="pm-tab" :class="{ on: form.role === r.id }" @click="pick(r.id)">配置{{ r.label }}模型</button>
        </div>
        <div class="pm-grid">
          <select v-model="form.provider" class="pm-in" aria-label="提供商" :disabled="busy">
            <option v-for="p in PROVIDERS" :key="p" :value="p">{{ p }}</option>
          </select>
          <input v-model.trim="form.model" class="pm-in" placeholder="模型名" :disabled="busy" autocomplete="off" />
        </div>
        <div class="pm-grid key">
          <input v-model="form.apiKey" type="password" class="pm-in" placeholder="API Key" :disabled="busy" autocomplete="new-password" />
          <button type="submit" class="pm-btn pri" :disabled="busy">{{ busy ? '处理中' : '保存' }}</button>
        </div>
      </form>
      <p v-if="err" class="pm-msg err" role="alert">{{ err }}</p>
      <p v-else-if="msg" class="pm-msg ok">{{ msg }}</p>
      <p class="pm-note">{{ scopeNote }}</p>
    </div>
  </section>
</template>

<style scoped>
.pm { border: 1px solid #e2e8f0; border-radius: 10px; background: #fff; font-size: 13px; color: #1e293b; overflow: hidden; }
.pm * { box-sizing: border-box; }
.pm-hd { width: 100%; display: flex; align-items: center; justify-content: space-between; gap: 6px; padding: 9px 10px; border: 0; background: #f8fafc; cursor: pointer; text-align: left; }
.pm-hd-left { display: inline-flex; align-items: center; gap: 6px; min-width: 0; }
.pm-title { font-weight: 600; white-space: nowrap; } .pm-scope { font-size: 11px; color: #64748b; white-space: nowrap; } .pm-arr { color: #64748b; margin-left: 2px; }
.pm-badges, .pm-cfm { display: flex; align-items: center; gap: 4px; flex-wrap: wrap; justify-content: flex-end; }
.pm-bd, .pm-form { display: flex; flex-direction: column; gap: 6px; } .pm-bd { padding: 8px 10px; border-top: 1px solid #e2e8f0; }
.pm-row { display: flex; align-items: center; gap: 6px; padding: 4px 6px; border: 1px solid #e2e8f0; border-radius: 8px; } .pm-row.active { border-color: #3b82f6; background: #eff6ff; }
.pm-info { flex: 1; min-width: 0; display: flex; align-items: center; gap: 6px; border: 0; background: transparent; padding: 2px 0; cursor: pointer; color: inherit; text-align: left; }
.pm-val { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: #475569; font-size: 12px; }
.pm-b { padding: 1px 6px; border-radius: 99px; font-size: 11px; white-space: nowrap; } .pm-b.ok { background: #dcfce7; color: #166534; } .pm-b.warn { background: #fef3c7; color: #92400e; } .pm-b.def { background: #f1f5f9; color: #64748b; }
.pm-tabs { display: grid; grid-template-columns: 1fr 1fr; gap: 6px; } .pm-tab { padding: 6px; border: 1px solid #cbd5e1; border-radius: 7px; background: #fff; color: #475569; cursor: pointer; font-size: 12px; } .pm-tab.on { border-color: #2563eb; background: #2563eb; color: #fff; font-weight: 600; }
.pm-grid { display: grid; grid-template-columns: 102px minmax(0, 1fr); gap: 6px; } .pm-grid.key { grid-template-columns: minmax(0, 1fr) auto; }
.pm-in { width: 100%; min-width: 0; height: 34px; padding: 0 8px; border: 1px solid #cbd5e1; border-radius: 7px; font-size: 13px; background: #fff; }
.pm-btn { height: 28px; padding: 0 9px; border: 1px solid #cbd5e1; border-radius: 7px; background: #fff; color: #334155; font-size: 12px; cursor: pointer; white-space: nowrap; }
.pm-btn.pri { height: 34px; padding: 0 14px; border-color: #2563eb; background: #2563eb; color: #fff; font-weight: 600; } .pm-btn.del { border-color: #fecaca; background: #fef2f2; color: #b91c1c; } .pm-btn:disabled { opacity: .5; cursor: not-allowed; }
.pm-msg { margin: 0; font-size: 12px; } .pm-msg.err { color: #dc2626; } .pm-msg.ok { color: #15803d; } .pm-note { margin: 0; font-size: 11px; line-height: 1.4; color: #64748b; }
</style>
