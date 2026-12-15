<script setup lang="ts">
import type { RoundRead } from '@/api/endpoints'
import { useChatIllustrations } from '../useChatIllustrations'
import DrawMenu from './DrawMenu.vue'

/** "Illustrate this round": a menu of the chat's items, for an archived round with no image yet. */
defineProps<{ round: RoundRead }>()
const c = useChatIllustrations()
</script>

<template>
  <DrawMenu v-if="c.enabled.value && round.archive_step === 'complete' && !c.slotsOf(round.id).length" :round-id="round.id" />
</template>
