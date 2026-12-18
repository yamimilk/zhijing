<script setup lang="ts">
import { ref } from 'vue'
import { AlertCircle, LogIn, RefreshCw, ShieldCheck, UserPlus } from '@lucide/vue'
import { getErrorMessage, loginAccount, registerAccount } from '../api'
import type { AuthSessionResponse } from '../types'

defineProps<{
  notice: string | null
}>()

const emit = defineEmits<{
  (e: 'authenticated', session: AuthSessionResponse): void
}>()

const mode = ref<'login' | 'register'>('login')
const username = ref<string>('')
const displayName = ref<string>('')
const password = ref<string>('')
const confirmPassword = ref<string>('')
const submitting = ref<boolean>(false)
const formError = ref<string | null>(null)

function switchMode(next: 'login' | 'register'): void {
  if (submitting.value || mode.value === next) return
  mode.value = next
  formError.value = null
  password.value = ''
  confirmPassword.value = ''
}

async function handleSubmit(): Promise<void> {
  if (submitting.value) return
  formError.value = null

  const normalizedUser = username.value.trim()
  if (!normalizedUser) {
    formError.value = '请输入用户名'
    return
  }
  if (!password.value) {
    formError.value = '请输入密码'
    return
  }

  if (mode.value === 'register') {
    if (password.value.length < 6) {
      formError.value = '密码长度至少 6 位'
      return
    }
    if (password.value !== confirmPassword.value) {
      formError.value = '两次输入的密码不一致'
      return
    }
  }

  submitting.value = true
  try {
    const result =
      mode.value === 'register'
        ? await registerAccount({
            username: normalizedUser,
            password: password.value,
            displayName: displayName.value.trim() || undefined,
          })
        : await loginAccount({
            username: normalizedUser,
            password: password.value,
          })
    emit('authenticated', result)
  } catch (err: unknown) {
    formError.value = getErrorMessage(
      err,
      mode.value === 'register' ? '注册失败，请重试' : '登录失败，请检查用户名或密码',
    )
  } finally {
    submitting.value = false
  }
}
</script>

<template>
  <section class="auth-page" aria-label="账号登录与注册">
    <div class="hero-banner auth-hero">
      <img src="/hill.svg" alt="" class="hero-hill" aria-hidden="true" />
      <div class="hero-scrim" aria-hidden="true" />
      <div class="hero-content">
        <div class="hero-kicker">知径 · 通用资料刷题</div>
        <h1 class="hero-title">独立账号，进度隔离</h1>
        <p class="auth-hero-sub">
          练习记录、错题本与收藏夹按当前账号隔离存储，每道题可追溯至原句出处。
        </p>
      </div>
    </div>

    <div class="card auth-card">
      <div class="segmented" role="tablist" aria-label="认证方式">
        <button
          type="button"
          role="tab"
          class="segment-btn"
          :class="{ active: mode === 'login' }"
          :aria-selected="mode === 'login'"
          :disabled="submitting"
          @click="switchMode('login')"
        >
          <LogIn :size="15" />
          <span>登录</span>
        </button>
        <button
          type="button"
          role="tab"
          class="segment-btn"
          :class="{ active: mode === 'register' }"
          :aria-selected="mode === 'register'"
          :disabled="submitting"
          @click="switchMode('register')"
        >
          <UserPlus :size="15" />
          <span>注册账号</span>
        </button>
      </div>

      <div v-if="notice" class="inline-notice" role="status">
        <AlertCircle :size="15" style="flex-shrink: 0" />
        <span>{{ notice }}</span>
      </div>

      <div v-if="formError" class="inline-error" role="alert">
        <span>{{ formError }}</span>
      </div>

      <form class="auth-form" @submit.prevent="handleSubmit">
        <label class="field-group">
          <span class="field-label">用户名</span>
          <input
            v-model="username"
            type="text"
            class="answer-input"
            name="username"
            autocomplete="username"
            placeholder="3–32 位字母/数字/下划线，例如 alice"
            :disabled="submitting"
            required
          />
        </label>

        <label v-if="mode === 'register'" class="field-group">
          <span class="field-label">显示昵称（选填）</span>
          <input
            v-model="displayName"
            type="text"
            class="answer-input"
            name="displayName"
            autocomplete="nickname"
            placeholder="留空则默认使用用户名"
            :disabled="submitting"
          />
        </label>

        <label class="field-group">
          <span class="field-label">密码</span>
          <input
            v-model="password"
            type="password"
            class="answer-input"
            name="password"
            :autocomplete="mode === 'register' ? 'new-password' : 'current-password'"
            placeholder="请输入至少 6 位密码"
            :disabled="submitting"
            required
          />
        </label>

        <label v-if="mode === 'register'" class="field-group">
          <span class="field-label">确认密码</span>
          <input
            v-model="confirmPassword"
            type="password"
            class="answer-input"
            name="confirmPassword"
            autocomplete="new-password"
            placeholder="请再次输入密码"
            :disabled="submitting"
            required
          />
        </label>

        <button
          type="submit"
          class="btn btn-primary btn-block"
          :disabled="submitting"
        >
          <RefreshCw v-if="submitting" :size="15" class="spin" />
          <span>
            {{
              submitting
                ? mode === 'register'
                  ? '注册中...'
                  : '登录中...'
                : mode === 'register'
                  ? '创建账号并进入'
                  : '登录'
            }}
          </span>
        </button>
      </form>

      <div class="auth-footnote">
        <ShieldCheck :size="14" style="flex-shrink: 0" />
        <span>当前为本机多账号模式，题库为演示资料；仅当前登录账号可读写个人进度。</span>
      </div>
    </div>
  </section>
</template>
