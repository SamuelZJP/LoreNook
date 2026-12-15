<script setup lang="ts">
import { computed } from 'vue'
import { useQuery } from '@tanstack/vue-query'
import type { ChatDetail } from '@/api/endpoints'
import { illustrationApi } from '../api'

/** The illustration row's summary: the chat's image items. */
const props = defineProps<{ chat: ChatDetail }>()
const items = useQuery({ queryKey: computed(() => ['image-items', props.chat.id]), queryFn: () => illustrationApi.items(props.chat.id) })
const label = computed(() => {
  const list = items.data.value ?? []
  if (!list.length) return '关闭'
  return list.length > 2 ? `${list.length} 个图项` : list.map((i) => i.name).join('、')
})
</script>

<template>
  <span v-if="items.data.value">{{ label }}</span>
</template>
