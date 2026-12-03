<script setup lang="ts">
import { ref } from 'vue'
import { request, type Schemas } from '@/api/client'
import InfoTip from '@/components/InfoTip.vue'
import { toast } from '@/composables/toast'

type AccountSettings = Schemas['AccountSettings']
const MAX = 10

// Saved on the account, so it follows the user across browsers.
const retries = ref<number | null>(null)
request<AccountSettings>('/api/auth/settings').then(
  (settings) => { retries.value = settings.model_retries },
  (e) => toast(`读取模型重试次数失败：${(e as Error).message}`, 'error'),
)

async function save(event: Event) {
  const input = event.target as HTMLInputElement
  const value = Math.min(MAX, Math.max(0, Math.round(Number(input.value) || 0)))
  input.value = String(value)
  if (value === retries.value) return
  try {
    const saved = await request<AccountSettings>('/api/auth/settings', { method: 'PUT', body: { model_retries: value } })
    retries.value = saved.model_retries
    toast('已保存')
  } catch (e) {
    input.value = String(retries.value ?? '')
    toast(`保存失败：${(e as Error).message}`, 'error')
  }
}
</script>

<template>
  <section class="card retries">
    <span class="name">模型重试次数 <InfoTip>模型调用失败或返回内容无法解析时自动重试，全部失败才报错。配置错误和 4xx 请求错误不重试。</InfoTip></span>
    <input
      class="input count" type="number" min="0" :max="MAX" step="1" aria-label="模型重试次数"
      :value="retries ?? ''" :disabled="retries === null" @change="save"
    />
  </section>
</template>

<style scoped>
.retries {
  display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: var(--space-2) var(--space-4);
  min-height: 56px; padding: var(--space-2) var(--space-4);
}
.name { display: inline-flex; align-items: center; gap: var(--space-1); font-weight: 500; }
.count { width: 88px; font-variant-numeric: tabular-nums; }
</style>
