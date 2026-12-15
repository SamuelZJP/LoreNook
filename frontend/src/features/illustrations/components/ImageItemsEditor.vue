<script setup lang="ts">
import { toRaw } from 'vue'
import { ArrowDown, ArrowUp, Plus, Trash2 } from 'lucide-vue-next'
import type { ImageItemInput, ImageWorkflow } from '../api'
import { GRANULARITY_LABELS, TRIGGER_LABELS } from '../lib'

/** An ordered list of image items, edited in place. `workflows` are the ones an item may use. */
const props = defineProps<{ workflows: ImageWorkflow[] }>()
const items = defineModel<ImageItemInput[]>({ required: true })

function add() {
  const workflow = props.workflows[0]
  items.value.push({ name: workflow?.name ?? '', granularity: 'scene', trigger: 'every_round', image_workflow_id: workflow?.id ?? '' })
}
function move(index: number, step: number) {
  const list = items.value
  const [item] = list.splice(index, 1)
  list.splice(index + step, 0, item)
}
const remove = (index: number) => items.value.splice(index, 1)
// Rows keep their key when a new item gets its id from the server, so typing isn't interrupted.
const keys = new WeakMap<object, number>()
let nextKey = 0
function keyOf(item: ImageItemInput) {
  const raw = toRaw(item)
  if (!keys.has(raw)) keys.set(raw, nextKey++)
  return keys.get(raw)!
}
</script>

<template>
  <div class="stack tight">
    <div v-for="(item, i) in items" :key="keyOf(item)" class="item">
      <div class="row">
        <input v-model="item.name" class="input grow" placeholder="名称，如：全景图、手部特写" aria-label="图项名称" />
        <button class="btn ghost icon small" type="button" aria-label="上移" :disabled="i === 0" @click="move(i, -1)"><ArrowUp /></button>
        <button class="btn ghost icon small" type="button" aria-label="下移" :disabled="i === items.length - 1" @click="move(i, 1)"><ArrowDown /></button>
        <button class="btn ghost icon small" type="button" aria-label="删除图项" @click="remove(i)"><Trash2 /></button>
      </div>
      <div class="row wrap">
        <select v-model="item.granularity" class="select" aria-label="生成粒度">
          <option v-for="(label, value) in GRANULARITY_LABELS" :key="value" :value="value">{{ label }}</option>
        </select>
        <select v-model="item.trigger" class="select" aria-label="生成时机">
          <option v-for="(label, value) in TRIGGER_LABELS" :key="value" :value="value">{{ label }}</option>
        </select>
        <select v-model="item.image_workflow_id" class="select grow" aria-label="绘图工作流">
          <option value="" disabled>（选择工作流）</option>
          <option v-for="w in workflows" :key="w.id" :value="w.id">{{ w.name }} · {{ w.width }}×{{ w.height }}</option>
        </select>
      </div>
      <span v-if="!item.name.trim() || !item.image_workflow_id" class="hint warn">填写名称并选择工作流后才会保存。</span>
    </div>
    <button class="btn small add" type="button" :disabled="!workflows.length" @click="add"><Plus /> 添加图项</button>
  </div>
</template>

<style scoped>
.item { display: flex; flex-direction: column; gap: var(--space-1-5); padding: var(--space-2); border: 1px solid var(--border); border-radius: var(--radius-m); }
.wrap { flex-wrap: wrap; }
.wrap .select { width: auto; min-width: 0; }
.add { align-self: flex-start; }
.warn { color: var(--warn); }
</style>
