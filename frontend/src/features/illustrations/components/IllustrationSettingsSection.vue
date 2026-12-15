<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { useQuery, useQueryClient } from '@tanstack/vue-query'
import { AlertTriangle } from 'lucide-vue-next'
import type { ChatDetail } from '@/api/endpoints'
import ErrorBox from '@/components/ErrorBox.vue'
import InfoTip from '@/components/InfoTip.vue'
import { useSaveTracker } from '@/composables/autosave'
import { illustrationApi, type ImageItemInput } from '../api'
import FocusPicker from './FocusPicker.vue'
import ImageItemsEditor from './ImageItemsEditor.vue'

/** A chat's image items and main characters, saved as they change. */
const props = defineProps<{ chat: ChatDetail }>()
const qc = useQueryClient()
const tracker = useSaveTracker()
const chatId = computed(() => props.chat.id)
const settings = useQuery({ queryKey: computed(() => ['illustration-settings', chatId.value]), queryFn: () => illustrationApi.settings(chatId.value) })
const stored = useQuery({ queryKey: computed(() => ['image-items', chatId.value]), queryFn: () => illustrationApi.items(chatId.value) })
const workflows = useQuery({ queryKey: computed(() => ['workflows', chatId.value]), queryFn: () => illustrationApi.workflows({ chatId: chatId.value }) })
const options = useQuery({ queryKey: computed(() => ['focus-options', chatId.value]), queryFn: () => illustrationApi.focusOptions(chatId.value) })

const items = ref<ImageItemInput[]>([])
const form = reactive({ focus: [] as string[] })
// Filled once; after that the form leads, so a late save can't undo newer edits.
const loaded = computed(() => !!settings.data.value && !!stored.data.value)
let filled = false
watch(loaded, (ok) => {
  if (!ok || filled) return
  filled = true
  form.focus = [...(settings.data.value!.focus ?? [])]
  items.value = stored.data.value!.map((i) => ({ ...i }))
}, { immediate: true })

watch(() => JSON.stringify(form.focus), () => {
  if (!filled || JSON.stringify(form.focus) === JSON.stringify(settings.data.value?.focus ?? [])) return
  tracker.schedule('illustration', async () => {
    qc.setQueryData(['illustration-settings', chatId.value], await illustrationApi.putSettings(chatId.value, { focus: [...form.focus] }))
  }, 300)
})

const complete = (list: ImageItemInput[]) => list.every((i) => i.name.trim() && i.image_workflow_id)
watch(() => JSON.stringify(items.value), () => {
  if (!filled || !complete(items.value)) return
  tracker.schedule('image-items', async () => {
    // The same objects the user edits, so new items take the ids the server gives them.
    const sent = [...items.value]
    const saved = await illustrationApi.putItems(chatId.value, sent.map((i) => ({ ...i, name: i.name.trim() })))
    sent.forEach((item, n) => { item.id = saved[n].id })
    qc.setQueryData(['image-items', chatId.value], saved)
  }, 300)
})

const hasScene = computed(() => items.value.some((i) => i.granularity === 'scene'))
const hasPerRole = computed(() => items.value.some((i) => i.granularity === 'per_role'))
const roleNames = computed(() => (options.data.value?.roles ?? []).map((r) => r.name))
const undescribedRoles = computed(() => (options.data.value?.roles ?? []).filter((r) => !r.has_appearance && !r.has_reference).map((r) => r.name).join('、'))
</script>

<template>
  <div class="stack">
    <ErrorBox v-if="settings.error.value || stored.error.value" :error="settings.error.value ?? stored.error.value" title="读取失败" />
    <template v-if="loaded">
      <div class="field">
        <div class="row tip-row">
          <label class="label">图项</label>
          <InfoTip>每个图项是一种图：全场景单张每回合一张，在场角色逐人则为本回合在场的每个主要角色各画一张。回合整理完成后在后台生成，不会耽误下一回合；任何图项都可以在回合上手动生成。没有图项即关闭插图。</InfoTip>
        </div>
        <ImageItemsEditor v-model="items" :workflows="workflows.data.value ?? []" />
        <span v-if="!workflows.data.value?.length" class="hint">本聊天还没有绘图工作流，可在“幕后 › 本聊天资源”中导入。</span>
        <template v-if="hasPerRole">
          <span v-if="!roleNames.length" class="hint warn"><AlertTriangle /> 世界卡没有主要角色，逐人图项不会生成。</span>
          <span v-else-if="undescribedRoles" class="hint warn"><AlertTriangle /> 未填写外貌，逐人图只会带上名字：{{ undescribedRoles }}。可在角色的“插图外貌”中添加同名人物。</span>
        </template>
      </div>
      <div v-if="hasScene" class="field">
        <div class="row tip-row">
          <label class="label">主要人物</label>
          <InfoTip>只用于全场景图项。人物来自角色的“插图外貌”。重绘时也可以临时更换。</InfoTip>
        </div>
        <FocusPicker v-if="options.data.value" v-model="form.focus" :options="options.data.value" />
      </div>
    </template>
  </div>
</template>

<style scoped>
.tip-row { gap: var(--space-1); }
.warn { color: var(--warn); display: flex; align-items: center; gap: var(--space-1); }
.warn svg { width: 14px; height: 14px; flex-shrink: 0; }
</style>
