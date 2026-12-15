<script setup lang="ts">
import { computed } from 'vue'
import { useChatIllustrations } from '../useChatIllustrations'
import IllustrationPlate from './IllustrationPlate.vue'
import SlotStrip from './SlotStrip.vue'

/**
 * A round's images: the selected one as a plate under a strip of them all when there is more than one or
 * more items to draw. With every image hidden, one line brings them all back.
 */
const props = defineProps<{ roundId: string; fixed?: boolean }>()
const c = useChatIllustrations()
const item = computed(() => c.selected(props.roundId))
const allHidden = computed(() => c.allHidden(props.roundId))
const strip = computed(() => !allHidden.value && (c.slotsOf(props.roundId).length > 1 || c.items.value.length > 1))

function hide(hidden: boolean) {
  if (!item.value) return
  // The line shown when every image is hidden brings them all back.
  c.setHidden(hidden || !allHidden.value ? [item.value] : c.slotsOf(props.roundId), hidden)
}
</script>

<template>
  <template v-if="item">
    <!-- Above the image, so switching to a taller one doesn't move the strip away from the pointer. -->
    <SlotStrip v-if="strip" :round-id="roundId" :class="{ docked: fixed }" />
    <IllustrationPlate
      :chat-id="c.chatId.value" :illustration="item" :progress="c.progress.value[item.id]" :busy="c.busy(item)" :fixed="fixed"
      @open="c.viewing.value = item!.id" @regenerate="c.redraw(item!)" @prompt="c.promptOf.value = item!"
      @focus="c.choosingFocus.value = item!" @hide="hide"
    />
  </template>
</template>

<style scoped>
.docked { margin: 0 0 var(--space-2); }
</style>
