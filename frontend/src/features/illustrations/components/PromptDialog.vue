<script setup lang="ts">
import ModalDialog from '@/components/ModalDialog.vue'
import type { Illustration } from '../api'
import { slotLabel } from '../lib'

defineProps<{ illustration: Illustration }>()
const emit = defineEmits<{ close: [] }>()
</script>

<template>
  <ModalDialog :title="`${slotLabel(illustration) || '插图'} · 提示词`" width="640px" @close="emit('close')">
    <div class="stack">
      <div v-for="(value, name) in illustration.prompt ?? {}" :key="name" class="field">
        <label><code>{{ name }}</code></label>
        <pre class="value">{{ value || '（空）' }}</pre>
      </div>
      <p v-if="illustration.focus.length" class="hint">{{ illustration.role ? '人物' : '主要人物' }}：{{ illustration.focus.map((p) => p.name).join('、') }}</p>
      <p class="hint">种子 {{ illustration.seed }} · {{ illustration.width }}×{{ illustration.height }}</p>
    </div>
  </ModalDialog>
</template>

<style scoped>
.value { padding: var(--space-2) var(--space-3); background: var(--bg-sunken); border-radius: var(--radius-s); font-size: var(--text-sm); line-height: 1.6; user-select: text; }
</style>
