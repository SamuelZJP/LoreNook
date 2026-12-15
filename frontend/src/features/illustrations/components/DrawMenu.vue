<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { ImagePlus, Plus } from 'lucide-vue-next'
import type { IllustrationSlot } from '../api'
import { useChatIllustrations } from '../useChatIllustrations'

/** Draw what a round doesn't have yet: one item, or everything. `compact` is the strip's `+`. */
const props = defineProps<{ roundId: string; compact?: boolean }>()
const c = useChatIllustrations()

const open = ref(false)
const root = ref<HTMLElement>()
const missing = ref<IllustrationSlot[] | null>(null)
const error = ref('')
async function toggle() {
  open.value = !open.value
  if (!open.value) return
  missing.value = null
  error.value = ''
  try {
    missing.value = await c.missingSlots(props.roundId)
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e)
  }
}
const entries = computed(() => c.items.value.map((item) => {
  const slots = (missing.value ?? []).filter((s) => s.item_id === item.id)
  const note = item.granularity === 'per_role' && slots.length ? ` · ${slots.length} 人` : ''
  return { item, slots, note }
}))
const all = computed(() => missing.value ?? [])
function draw(slots: IllustrationSlot[]) {
  open.value = false
  c.drawMissing(props.roundId, slots)
}

function closeOutside(e: PointerEvent) {
  if (!root.value?.contains(e.target as Node)) open.value = false
}
watch(open, (on) => {
  if (on) document.addEventListener('pointerdown', closeOutside)
  else document.removeEventListener('pointerdown', closeOutside)
})
onBeforeUnmount(() => document.removeEventListener('pointerdown', closeOutside))
</script>

<template>
  <div ref="root" class="draw">
    <button
      v-if="compact" class="plus" type="button" aria-label="补画插图" title="补画本回合还没有的图" :aria-expanded="open" @click="toggle"
    ><Plus /></button>
    <button v-else class="btn ghost small" type="button" :aria-expanded="open" @click="toggle"><ImagePlus /> 插图</button>
    <div v-if="open" class="menu" role="menu">
      <span v-if="error" class="note">{{ error }}</span>
      <span v-else-if="!missing" class="note">读取中…</span>
      <template v-else>
        <button
          v-for="e in entries" :key="e.item.id" type="button" role="menuitem" :disabled="!e.slots.length" @click="draw(e.slots)"
        >{{ e.item.name }}<span class="faint">{{ e.slots.length ? e.note : ' · 已有' }}</span></button>
        <span v-if="!entries.length" class="note">还没有图项</span>
        <button v-if="entries.filter((e) => e.slots.length).length > 1" type="button" role="menuitem" class="all" @click="draw(all)">全部补画</button>
      </template>
    </div>
  </div>
</template>

<style scoped>
.draw { position: relative; display: inline-flex; }
.plus {
  width: 32px; height: 32px; flex-shrink: 0; display: flex; align-items: center; justify-content: center; padding: 0;
  border: 1px dashed var(--page-border); border-radius: var(--radius-xs); background: none; color: var(--page-muted); cursor: pointer;
}
.plus:hover { color: var(--page-em); border-color: var(--page-muted); }
.plus svg { width: 16px; height: 16px; }
.menu {
  position: absolute; left: 0; top: calc(100% + 6px); z-index: 20; min-width: 180px; padding: var(--space-1);
  display: flex; flex-direction: column; border-radius: var(--radius-m); background: var(--bg-elev);
  border: 1px solid var(--border); box-shadow: var(--shadow-pop);
}
.menu button {
  display: flex; align-items: center; gap: var(--space-1); width: 100%; padding: var(--space-2) var(--space-3); border: 0; border-radius: var(--radius-s);
  background: none; font: inherit; font-size: var(--text-sm); color: var(--text); text-align: left; cursor: pointer; white-space: nowrap;
}
.menu button:hover:not(:disabled) { background: var(--bg-hover); }
.menu button:disabled { color: var(--text-faint); cursor: default; }
.menu .all { border-top: 1px solid var(--border); border-radius: 0 0 var(--radius-s) var(--radius-s); color: var(--accent); }
.faint { color: var(--text-faint); }
.note { padding: var(--space-2) var(--space-3); font-size: var(--text-sm); color: var(--text-faint); }
</style>
