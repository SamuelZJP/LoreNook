<script setup lang="ts">
import { computed } from 'vue'
import { AlertTriangle, EyeOff, Loader2 } from 'lucide-vue-next'
import { illustrationApi, type Illustration } from '../api'
import { isActive, slotKey, slotLabel } from '../lib'
import { useChatIllustrations } from '../useChatIllustrations'
import DrawMenu from './DrawMenu.vue'

/** A round's images above its plate, grouped by item; picking one shows it above. Ends with `+` to draw more. */
const props = defineProps<{ roundId: string }>()
const c = useChatIllustrations()

const groups = computed(() => {
  const out: { key: string; name: string; slots: Illustration[] }[] = []
  for (const item of c.slotsOf(props.roundId)) {
    const key = item.item_id ?? `deleted:${item.item_name}`
    const last = out.at(-1)
    if (last?.key === key) last.slots.push(item)
    else out.push({ key, name: item.item_name || '插图', slots: [item] })
  }
  return out
})
const current = computed(() => {
  const item = c.selected(props.roundId)
  return item ? slotKey(item) : ''
})
const src = (item: Illustration) => illustrationApi.image(c.chatId.value, item.id)
</script>

<template>
  <div class="bar">
    <div class="strip" role="tablist" aria-label="本回合的插图">
      <div v-for="g in groups" :key="g.key" class="group">
        <span class="name">{{ g.name }}</span>
        <div class="thumbs">
          <button
            v-for="item in g.slots" :key="item.id" type="button" role="tab" class="thumb"
            :class="{ on: slotKey(item) === current, hidden: item.hidden }" :aria-selected="slotKey(item) === current"
            :title="slotLabel(item)" @click="c.select(item)"
          >
            <span class="pic">
              <img v-if="item.status === 'ready'" :src="src(item)" alt="" loading="lazy" decoding="async" />
              <Loader2 v-else-if="isActive(item)" class="spin" />
              <AlertTriangle v-else class="warn" />
              <EyeOff v-if="item.hidden" class="eye" />
            </span>
            <span v-if="item.role" class="who">{{ item.role }}</span>
          </button>
        </div>
      </div>
    </div>
    <DrawMenu :round-id="roundId" compact class="more" />
  </div>
</template>

<style scoped>
.bar { display: flex; align-items: flex-end; gap: var(--space-3); margin: 0 0 var(--space-1-5); }
/* The menu sits outside the scrolling row, which would clip it. */
.strip { display: flex; align-items: flex-end; gap: var(--space-3); min-width: 0; padding-bottom: var(--space-1); overflow-x: auto; scrollbar-width: thin; }
.more { flex-shrink: 0; margin-bottom: var(--space-1); }
.group { display: flex; flex-direction: column; gap: var(--space-1); flex-shrink: 0; }
.name { font-family: var(--font-reading); font-size: var(--text-xs); letter-spacing: 0.08em; color: var(--page-muted); white-space: nowrap; }
.thumbs { display: flex; gap: var(--space-1-5); }
.thumb { display: flex; flex-direction: column; align-items: center; gap: 2px; padding: 0; border: 0; background: none; cursor: pointer; font: inherit; }
.pic {
  position: relative; width: 48px; height: 32px; display: flex; align-items: center; justify-content: center; overflow: hidden;
  border-radius: var(--radius-xs); border: 1.5px solid transparent; background: var(--page-rule); color: var(--page-muted); opacity: 0.7;
  transition: opacity 0.15s, border-color 0.15s;
}
.thumb:hover .pic { opacity: 1; }
.thumb.on .pic { border-color: var(--page-em); opacity: 1; }
.thumb.hidden .pic { opacity: 0.35; }
.pic img { width: 100%; height: 100%; object-fit: cover; display: block; }
.pic svg { width: 14px; height: 14px; }
.pic .warn { color: var(--warn); }
.pic .eye { position: absolute; right: 2px; bottom: 2px; width: 11px; height: 11px; color: var(--page-text); }
.who { max-width: 56px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: var(--text-xs); color: var(--page-muted); }
.thumb.on .who { color: var(--page-em); }
.spin { animation: spin 1.2s linear infinite; }
@keyframes spin { to { transform: rotate(360deg); } }
@media (prefers-reduced-motion: reduce) { .spin { animation: none; } }
</style>
