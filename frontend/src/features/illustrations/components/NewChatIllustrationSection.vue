<script setup lang="ts">
import { ref } from 'vue'
import { useQuery } from '@tanstack/vue-query'
import { illustrationApi, type ImageItemInput } from '../api'
import { GRANULARITY_LABELS, TRIGGER_LABELS } from '../lib'
import ImageItemsEditor from './ImageItemsEditor.vue'

/**
 * Optional image items in the new-chat form, made from library workflows. `snapshot`/`restore` carry
 * them in a chat template; `apply` runs once the chat exists.
 */
const workflows = useQuery({ queryKey: ['workflows', null], queryFn: () => illustrationApi.workflows({ chatId: null }) })
const items = ref<ImageItemInput[]>([])

function restore(entry: Record<string, unknown> | undefined) {
  const list = Array.isArray(entry?.items) ? entry.items : []
  items.value = list.flatMap((e): ImageItemInput[] => {
    if (!e || typeof e !== 'object') return []
    const { name, granularity, trigger, image_workflow_id: workflow } = e as Record<string, unknown>
    if (typeof name !== 'string' || typeof workflow !== 'string') return []
    return [{
      name,
      granularity: typeof granularity === 'string' && granularity in GRANULARITY_LABELS ? (granularity as ImageItemInput['granularity']) : 'scene',
      trigger: typeof trigger === 'string' && trigger in TRIGGER_LABELS ? (trigger as ImageItemInput['trigger']) : 'manual',
      image_workflow_id: workflow,
    }]
  })
}

function snapshot(): Record<string, unknown> {
  return { items: items.value.map(({ name, granularity, trigger, image_workflow_id }) => ({ name, granularity, trigger, image_workflow_id })) }
}

async function apply(chatId: string) {
  // A template may name a workflow deleted since; such an item is left out rather than fail.
  const list = workflows.data.value
  const usable = items.value.filter((i) => i.name.trim() && i.image_workflow_id && (!list || list.some((w) => w.id === i.image_workflow_id)))
  if (!usable.length) return
  await illustrationApi.setup(chatId, {
    items: usable.map((i) => ({ name: i.name.trim(), granularity: i.granularity ?? 'scene', trigger: i.trigger ?? 'manual', image_workflow_id: i.image_workflow_id })),
  })
}
defineExpose({ apply, snapshot, restore })
</script>

<template>
  <h3>插图</h3>
  <ImageItemsEditor v-model="items" :workflows="workflows.data.value ?? []" />
  <p v-if="!workflows.data.value?.length" class="hint">还没有绘图工作流。</p>
  <p v-else-if="!items.length" class="hint">没有图项时不生成插图。</p>
</template>
