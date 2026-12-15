<script setup lang="ts">
import type { Illustration } from '../api'
import { useChatIllustrations } from '../useChatIllustrations'
import FocusDialog from './FocusDialog.vue'
import PromptDialog from './PromptDialog.vue'
import SceneViewer from './SceneViewer.vue'

/** Full-screen viewer and dialogs for the open chat. */
const c = useChatIllustrations()
function redraw(item: Illustration) {
  c.viewing.value = null
  c.redraw(item)
}
function redrawWith(focus: string[]) {
  const item = c.choosingFocus.value
  c.choosingFocus.value = null
  if (item) c.redraw(item, focus)
}
</script>

<template>
  <SceneViewer
    v-if="c.viewing.value && c.gallery.value.length" :chat-id="c.chatId.value" :items="c.gallery.value" :start-id="c.viewing.value"
    @close="c.viewing.value = null" @prompt="(item) => (c.promptOf.value = item)" @regenerate="redraw"
  />
  <PromptDialog v-if="c.promptOf.value" :illustration="c.promptOf.value" @close="c.promptOf.value = null" />
  <FocusDialog
    v-if="c.choosingFocus.value" :chat-id="c.chatId.value" :current="c.choosingFocus.value.focus"
    @close="c.choosingFocus.value = null" @confirm="redrawWith"
  />
</template>
