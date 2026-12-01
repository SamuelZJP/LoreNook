<script setup lang="ts">
import { computed, ref } from 'vue'
import { useQuery } from '@tanstack/vue-query'
import { RefreshCw, ChevronRight, ChevronsUpDown, Sparkles } from 'lucide-vue-next'
import { api, type ChatDetail, type ChatMemory } from '@/api/endpoints'
import ErrorBox from '../ErrorBox.vue'
import InfoTip from '../InfoTip.vue'
import { contentBody } from '@/lib/sections'

/** `timeline` replaces the assembled history for the current request; what differs is highlighted.
 * A world card's main roles each have their own memory on the same track, shown when picked. */
const props = defineProps<{ chat: ChatDetail; timeline?: ChatMemory | null; preparing?: string }>()
const roles = computed(() => props.chat.character.roles ?? [])
// '' is the world's memory.
const role = ref('')
const memory = useQuery({
  queryKey: computed(() => ['memory', props.chat.id, role.value]),
  queryFn: () => api.memory(props.chat.id, role.value || undefined),
})

type Item = NonNullable<typeof memory.data.value>['items'][number]
const shown = computed(() => (role.value ? memory.data.value : props.timeline ?? memory.data.value))
const items = computed(() => shown.value?.items ?? [])
const counts = computed(() => ({
  episode: items.value.filter((i) => i.kind === 'episode').length,
  summary: items.value.filter((i) => i.kind === 'summary').length,
  round: items.value.filter((i) => i.kind === 'round').length,
  action: items.value.filter((i) => i.kind === 'action').length,
}))

const keyOf = (item: Item) => item.kind + item.id
const expanded = computed(() => {
  if (role.value || !props.timeline || !memory.data.value) return new Set<string>()
  const assembled = new Set(memory.data.value.items.map(keyOf))
  return new Set(items.value.map(keyOf).filter((k) => !assembled.has(k)))
})
const open = ref(new Set<string>())
function toggle(item: Item) {
  const next = new Set(open.value)
  const k = keyOf(item)
  if (!next.delete(k)) next.add(k)
  open.value = next
}
const allOpen = computed(() => items.value.length > 0 && items.value.every((i) => open.value.has(keyOf(i))))
function toggleAll() {
  open.value = allOpen.value ? new Set() : new Set(items.value.map(keyOf))
}

const kindLabel = { episode: '情节', summary: '摘要', round: '完整', action: '行动' } as const
function rangeOf(item: Item) {
  return item.kind === 'episode' ? `第 ${item.start_round_no}–${item.end_round_no} 回合` : `第 ${item.round_no} 回合`
}
function previewOf(item: Item) {
  if (item.kind === 'episode') return item.title
  if (item.kind === 'summary' || item.kind === 'action') return item.summary
  return item.user_input || '（空）'
}
</script>

<template>
  <div class="stack">
    <div class="row">
      <h3>记忆</h3>
      <InfoTip v-if="!role">AI 写作时能看到的往事。较早的回合会压缩成摘要或情节；发送时与当前剧情相关的会临时展开。</InfoTip>
      <InfoTip v-else>这个角色自己的记忆：在场的回合与世界相同，不在场的回合是它自己的行动；它没有全程在场的情节换成它自己的情节。</InfoTip>
      <span class="grow" />
      <select v-if="roles.length" v-model="role" class="select role-pick" aria-label="查看谁的记忆">
        <option value="">世界</option>
        <option v-for="name in roles" :key="name" :value="name">{{ name }}</option>
      </select>
      <button class="btn ghost icon small" type="button" :title="allOpen ? '全部收起' : '全部展开'" :disabled="!items.length" @click="toggleAll"><ChevronsUpDown /></button>
      <button class="btn ghost icon small" type="button" title="刷新" @click="memory.refetch()"><RefreshCw /></button>
    </div>
    <ErrorBox v-if="memory.error.value" :error="memory.error.value" />
    <template v-if="shown">
      <div class="row wrap">
        <span class="badge">{{ shown.total_rounds }} 回合</span>
        <span class="legend episode">情节 {{ counts.episode }}</span>
        <span class="legend summary">摘要 {{ counts.summary }}</span>
        <span class="legend round">完整 {{ counts.round }}</span>
        <span v-if="role" class="legend action">行动 {{ counts.action }}</span>
        <span v-if="preparing && !role" class="badge">{{ preparing }}</span>
        <span v-else-if="expanded.size" class="badge accent"><Sparkles class="spark" /> 本次展开 {{ expanded.size }}</span>
      </div>
      <div v-if="!items.length" class="empty">还没有已归档的回合</div>
      <ol class="items">
        <li v-for="item in items" :key="keyOf(item)" :class="[item.kind, { open: open.has(keyOf(item)), expanded: expanded.has(keyOf(item)) }]">
          <button class="head" type="button" :aria-expanded="open.has(keyOf(item))" @click="toggle(item)">
            <ChevronRight class="chevron" />
            <span class="kind">{{ kindLabel[item.kind] }}</span>
            <Sparkles v-if="expanded.has(keyOf(item))" class="spark" />
            <span class="range">{{ rangeOf(item) }}</span>
            <span class="preview">{{ previewOf(item) }}</span>
          </button>
          <div v-if="open.has(keyOf(item))" class="body">
            <template v-if="item.kind === 'episode'">
              <p class="text"><strong>{{ item.title }}</strong></p>
              <p class="text">{{ item.summary }}</p>
            </template>
            <p v-else-if="item.kind === 'summary' || item.kind === 'action'" class="text">{{ item.summary }}</p>
            <template v-else>
              <p class="text"><strong>输入：</strong>{{ item.user_input || '（空）' }}</p>
              <p class="text"><strong>输出：</strong>{{ contentBody(item.ai_output) }}</p>
            </template>
          </div>
        </li>
      </ol>
    </template>
  </div>
</template>

<style scoped>
.role-pick { width: auto; min-height: 30px; padding: 0 var(--space-2); font-size: var(--text-xs); }
.legend { display: inline-flex; align-items: center; gap: var(--space-1); font-size: var(--text-xs); color: var(--text-muted); }
.legend::before { content: ''; width: 3px; height: 12px; border-radius: 2px; background: var(--border-strong); }
.legend.episode::before { background: var(--accent); }
.legend.summary::before { background: var(--warn); }
.legend.round::before { background: var(--ok); }
.legend.action::before { background: var(--text-muted); }
.spark { width: 13px; height: 13px; flex: none; color: var(--accent); }
.items { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: var(--space-1); }
.items li { border-radius: var(--radius-s); background: var(--bg-sunken); border-left: 3px solid var(--border-strong); }
.items li.episode { border-left-color: var(--accent); }
.items li.summary { border-left-color: var(--warn); }
.items li.round { border-left-color: var(--ok); }
.items li.action { border-left-color: var(--text-muted); }
.items li.expanded { background: var(--accent-soft); }
.head {
  display: flex; align-items: center; gap: var(--space-1-5); width: 100%; height: 34px; padding: 0 var(--space-2);
  border: 0; background: none; color: inherit; font: inherit; font-size: var(--text-xs); text-align: left; cursor: pointer;
}
.head:hover { background: var(--bg-hover); }
.chevron { width: 14px; height: 14px; flex: none; color: var(--text-muted); transition: transform 0.15s; }
.open .chevron { transform: rotate(90deg); }
.kind { flex: none; font-weight: 600; }
.range { flex: none; color: var(--text-muted); }
.preview { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: var(--text-muted); }
.open .preview { visibility: hidden; }
.body { display: flex; flex-direction: column; gap: var(--space-1-5); padding: 0 var(--space-3) var(--space-3) 28px; }
.text { margin: 0; font-size: var(--text-sm); white-space: pre-wrap; word-break: break-word; }
</style>
