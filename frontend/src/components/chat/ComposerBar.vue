<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { Send, RefreshCw, Loader2, StickyNote, Pin } from 'lucide-vue-next'
import type { RoundFlow } from '@/composables/roundFlow'
import { prefs } from '@/lib/prefs'

const props = defineProps<{ flow: RoundFlow; roles: string[]; canWrite: boolean; blockReason?: string | null }>()
const area = ref<HTMLTextAreaElement>()
const input = props.flow.input
const instruction = props.flow.instruction
const keepInstruction = props.flow.keepInstruction
const instructionWriting = props.flow.instructionWriting
const instructionRoles = props.flow.instructionRoles
const instructionOpen = ref(false)

// Scope of the instruction: writing and any main roles. A card without roles has only writing.
watch(() => props.roles, (roles) => {
  instructionRoles.value = instructionRoles.value.filter((name) => roles.includes(name))
}, { immediate: true })
function toggleRole(name: string) {
  const chosen = instructionRoles.value
  instructionRoles.value = chosen.includes(name) ? chosen.filter((item) => item !== name) : [...chosen, name]
}
const targets = computed(() => [
  ...(instructionWriting.value ? ['写作'] : []),
  ...props.roles.filter((name) => instructionRoles.value.includes(name)),
].join('、') || '无')
const instructionPlaceholder = computed(() => keepInstruction.value
  ? `临时指令：想要的剧情走向。作用于：${targets.value}；不保存；已保持，归档后不清除`
  : `临时指令：这一回合想要的剧情走向。作用于：${targets.value}；不保存，归档后清除`)

const phase = computed(() => props.flow.phase.value)
const locked = computed(() => !props.canWrite || ['preparing', 'generating', 'archiving', 'checking', 'incomplete'].includes(phase.value))
const hasCandidate = computed(() => !!props.flow.candidate.value)

// Auto-grow stops at 4 lines or 25vh; dragging the handle can go up to 50vh.
// A manual height holds until the next send or a double-click on the handle.
const AUTO_LINES = 4
const AUTO_VH = 0.25
const MANUAL_VH = 0.5
const manualHeight = ref<number | null>(null)

function metrics(el: HTMLTextAreaElement) {
  const cs = getComputedStyle(el)
  const pad = parseFloat(cs.paddingTop) + parseFloat(cs.paddingBottom)
  return { line: parseFloat(cs.lineHeight), pad }
}

function resize() {
  const el = area.value
  if (!el) return
  if (manualHeight.value !== null) {
    manualHeight.value = clampManual(manualHeight.value)
    el.style.height = `${manualHeight.value}px`
    return
  }
  const { line, pad } = metrics(el)
  const max = Math.min(line * AUTO_LINES + pad, window.innerHeight * AUTO_VH)
  el.style.height = 'auto'
  el.style.height = `${Math.min(el.scrollHeight, max)}px`
}
watch(input, () => nextTick(resize))

function clampManual(h: number) {
  const el = area.value
  const m = el ? metrics(el) : null
  const min = m ? m.line + m.pad : 0
  return Math.max(min, Math.min(h, window.innerHeight * MANUAL_VH))
}

let drag: { y: number; h: number } | null = null
function onHandleDown(e: PointerEvent) {
  if (!area.value) return
  e.preventDefault()
  ;(e.currentTarget as HTMLElement).setPointerCapture(e.pointerId)
  drag = { y: e.clientY, h: area.value.offsetHeight }
}
function onHandleMove(e: PointerEvent) {
  if (!drag) return
  manualHeight.value = clampManual(drag.h + drag.y - e.clientY)
  resize()
}
function onHandleUp() {
  drag = null
}
function resetHeight() {
  manualHeight.value = null
  nextTick(resize)
}

onMounted(() => window.addEventListener('resize', resize))
onBeforeUnmount(() => window.removeEventListener('resize', resize))

function onKey(e: KeyboardEvent) {
  if (e.key !== 'Enter' || e.isComposing) return
  const ctrl = e.ctrlKey || e.metaKey
  if ((prefs.sendKey === 'enter' && !e.shiftKey && !ctrl) || (prefs.sendKey === 'ctrl-enter' && ctrl)) {
    e.preventDefault()
    submit()
  }
}
function submit() {
  if (locked.value) return
  if (props.flow.hasEdits.value && !confirm('重新生成会丢弃对候选回复的修改，继续？')) return
  props.flow.generate()
  resetHeight()
}

// Touch devices send with the button; keyboard hints would only confuse.
const coarse = window.matchMedia('(pointer: coarse)').matches

const placeholder = computed(() => {
  if (props.blockReason) return props.blockReason
  if (phase.value === 'incomplete') return '上一回合尚未完成归档'
  if (hasCandidate.value) return '可以修改输入后重新生成'
  if (coarse) return '输入内容'
  return prefs.sendKey === 'enter' ? '输入内容，Enter 发送，Shift+Enter 换行' : '输入内容，Ctrl+Enter 发送'
})
</script>

<template>
  <div class="composer">
    <div
      class="handle" title="拖动调整高度，双击恢复自动"
      @pointerdown="onHandleDown" @pointermove="onHandleMove" @pointerup="onHandleUp" @pointercancel="onHandleUp"
      @dblclick="resetHeight"
    />
    <div v-if="instructionOpen" class="row-instruction">
      <div class="instruction-body">
        <textarea
          v-model="instruction" class="instruction" rows="2" aria-label="临时指令"
          :placeholder="instructionPlaceholder" :disabled="locked" @keydown="onKey"
        />
        <div v-if="roles.length" class="scope" role="group" aria-label="临时指令范围">
          <button
            class="chip" :class="{ on: instructionWriting }" type="button" :disabled="locked"
            title="写作：随每次生成发送" :aria-pressed="instructionWriting" @click="instructionWriting = !instructionWriting"
          >写作</button>
          <button
            v-for="name in roles" :key="name" class="chip" :class="{ on: instructionRoles.includes(name) }"
            type="button" :disabled="locked" :title="`${name}：随确认发送`"
            :aria-pressed="instructionRoles.includes(name)" @click="toggleRole(name)"
          >{{ name }}</button>
        </div>
      </div>
      <button
        class="btn ghost keep" :class="{ on: keepInstruction }" type="button"
        :title="keepInstruction ? '保持临时指令：开（归档后不清除）' : '保持临时指令：关（归档后清除）'"
        aria-label="保持临时指令" :aria-pressed="keepInstruction" @click="keepInstruction = !keepInstruction"
      >
        <Pin />
      </button>
    </div>
    <div class="row-main">
      <button
        class="btn ghost toggle" :class="{ on: instructionOpen || instruction.trim() }" type="button"
        title="临时指令" aria-label="临时指令" :aria-expanded="instructionOpen" @click="instructionOpen = !instructionOpen"
      >
        <StickyNote />
        <span v-if="!instructionOpen && instruction.trim()" class="dot" />
      </button>
      <textarea
        ref="area" v-model="input" class="area" rows="1" :placeholder="placeholder"
        :disabled="locked" @keydown="onKey"
      />
      <button
        class="btn accent send" type="button" :disabled="locked"
        :title="hasCandidate ? '用当前输入重新生成' : '生成回复（允许空输入）'" @click="submit"
      >
        <Loader2 v-if="phase === 'preparing' || phase === 'generating'" class="spin" />
        <RefreshCw v-else-if="hasCandidate" />
        <Send v-else />
        <span class="send-label">{{ hasCandidate ? '重新生成' : '发送' }}</span>
      </button>
    </div>
  </div>
</template>

<style scoped>
.composer {
  position: relative; display: flex; flex-direction: column; gap: var(--space-2); padding: var(--space-2) var(--space-2) var(--space-2) var(--space-3);
  background: var(--bg-elev); border: 1px solid var(--border); border-radius: 22px; box-shadow: var(--shadow);
  transition: border-color 0.12s;
}
.composer:focus-within { border-color: var(--border-strong);
}
.row-main { display: flex; gap: var(--space-2); align-items: flex-end; }
.row-instruction { display: flex; gap: var(--space-2); align-items: flex-start; }
.instruction-body { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: var(--space-1-5); }
.scope { display: flex; flex-wrap: wrap; gap: var(--space-1); }
.chip {
  border: 1px solid var(--border); border-radius: 999px; background: transparent; color: var(--text-muted);
  font: inherit; font-size: var(--text-xs); line-height: 1.4; padding: var(--space-0-5) var(--space-2); cursor: pointer;
}
.chip.on { border-color: var(--accent); color: var(--accent); }
.chip:disabled { opacity: 0.6; cursor: default; }
.instruction {
  min-width: 0; border: 1px dashed var(--border); border-radius: var(--radius-s); background: transparent; color: var(--text);
  resize: vertical; font: inherit; font-size: var(--text-sm); line-height: 1.5; max-height: 25vh; padding: var(--space-1-5) var(--space-2); outline: none;
}
.instruction:focus { border-color: var(--accent); }
.instruction:disabled { opacity: 0.6; }
.toggle { position: relative; flex-shrink: 0; width: 38px; min-height: 38px; padding: 0; }
.toggle.on { color: var(--accent); }
.keep { flex-shrink: 0; width: 38px; min-height: 38px; padding: 0; color: var(--text-muted); }
.keep.on { color: var(--accent); }
.dot { position: absolute; top: 6px; right: 6px; width: 7px; height: 7px; border-radius: 50%; background: var(--accent); }
.area {
  flex: 1; min-width: 0; border: 0; background: transparent; color: var(--text); resize: none; font: inherit;
  font-size: var(--reading-size); line-height: 1.6; max-height: 50vh; padding: var(--space-1) var(--space-0-5); outline: none;
}
.handle {
  position: absolute; top: 0; left: 50%; transform: translateX(-50%);
  width: 64px; height: 12px; cursor: ns-resize; touch-action: none;
}
.handle::after {
  content: ''; position: absolute; top: 4px; left: 16px; right: 16px; height: 4px;
  border-radius: var(--radius-xs); background: var(--border-strong); opacity: 0; transition: opacity 0.15s;
}
/* The resize grip only appears when the pointer is on the composer. */
.composer:hover .handle::after, .handle:focus-visible::after { opacity: 1; }
.handle:hover::after { background: var(--text-muted); }
@media (hover: none) { .handle::after { opacity: 1; } }
.area:disabled { opacity: 0.6; }
.send { min-height: 40px; padding-inline: var(--space-4); }
.spin { animation: spin 1s linear infinite; }
@keyframes spin { to { transform: rotate(360deg); } }
@media (max-width: 480px) { .send-label { display: none; } .send { width: 40px; padding: 0; } }
</style>
