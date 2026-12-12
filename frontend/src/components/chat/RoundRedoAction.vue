<script setup lang="ts">
import { RotateCcw } from 'lucide-vue-next'
import type { RoundRead } from '@/api/endpoints'
import type { RoundFlow } from '@/composables/roundFlow'

/** "Archive again", for the latest round once its archive is complete and nothing else is under way. */
const props = defineProps<{ round: RoundRead; flow: RoundFlow }>()

function redo() {
  const message = `从主时空开始重新归档第 ${props.round.round_no} 回合？\n新的归档全部完成后才会替换原有的状态、摘要和情节；失败则保留原有结果。`
  if (confirm(message)) props.flow.redo()
}
</script>

<template>
  <button
    v-if="round.id === flow.latestRound.value?.id && flow.phase.value === 'idle'"
    class="btn ghost small" type="button" @click="redo"
  ><RotateCcw /> 重新归档</button>
</template>
