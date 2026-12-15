<script setup lang="ts">
import { computed } from 'vue'
import { Image as ImageIcon } from 'lucide-vue-next'
import type { RoundRead } from '@/api/endpoints'
import { useChatIllustrations } from '../useChatIllustrations'
import { isActive } from '../lib'
import RoundPlate from './RoundPlate.vue'

/**
 * A round's plate, or nothing. Place at the head of the round's reading page, before its scene line.
 * While the panel is docked the plate lives there, and the page keeps a small marker instead.
 */
const props = defineProps<{ round: RoundRead }>()
const emit = defineEmits<{ show: [] }>()
const c = useChatIllustrations()
const slots = computed(() => c.slotsOf(props.round.id))
const hidden = computed(() => c.allHidden(props.round.id))

const label = computed(() => {
  const list = slots.value
  const count = list.length > 1 ? ` ${list.length} 张` : ''
  if (hidden.value) return `插图已隐藏 · 显示`
  if (list.some(isActive)) return `插图绘制中${count}`
  if (list.every((i) => i.status === 'failed')) return '插图未能生成'
  return `插图${count}`
})
const showing = computed(() => c.current.value === props.round.id)
function markRef(el: unknown) {
  c.mark(props.round.id, el instanceof HTMLElement ? el : null)
}
// A hidden round's marker brings its images back; any marker then shows the round's plate in the panel.
function show() {
  if (hidden.value) c.setHidden(slots.value, false)
  c.show(props.round.id)
  emit('show')
}
</script>

<template>
  <template v-if="slots.length">
    <button
      v-if="c.docked.value" :ref="markRef" class="marker" :class="{ showing }" type="button"
      :title="hidden ? '恢复显示这一回合的插图' : showing ? '右侧正在显示这一回合的插图' : '在右侧显示这一回合的插图'" @click="show"
    >
      <ImageIcon /><span>{{ label }}</span>
    </button>
    <RoundPlate v-else :round-id="round.id" />
  </template>
</template>

<style scoped>
.marker {
  display: inline-flex; align-items: center; gap: var(--space-1); margin-bottom: var(--space-2); padding: 2px var(--space-2);
  border: 0; border-radius: var(--radius-pill); background: var(--bg-sunken); color: var(--text-faint);
  font: inherit; font-size: var(--text-xs); cursor: pointer; transition: color 0.15s, background 0.15s;
}
.marker:hover { color: var(--text); background: var(--bg-hover); }
.marker.showing { color: var(--accent); background: var(--accent-soft); }
.marker svg { width: 13px; height: 13px; }
</style>
