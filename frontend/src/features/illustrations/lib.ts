import { reactive, watch } from 'vue'
import type { Illustration, ItemGranularity, ItemTrigger } from './api'

export const TRIGGER_LABELS: Record<ItemTrigger, string> = {
  every_round: '每回合',
  scene_change: '场景变化时',
  manual: '仅手动',
}

export const GRANULARITY_LABELS: Record<ItemGranularity, string> = {
  scene: '全场景单张',
  per_role: '在场角色逐人',
}

/** One image's place in a round: item and role. A deleted item's images keep its name. */
export const slotKey = (i: Pick<Illustration, 'round_id' | 'item_id' | 'item_name' | 'role'>) =>
  `${i.round_id}|${i.item_id ?? `deleted:${i.item_name}`}|${i.role}`

/** How an image is labelled: its item, and its role for a per-role image. */
export const slotLabel = (i: Pick<Illustration, 'item_name' | 'role'>) => (i.role ? `${i.item_name} · ${i.role}` : i.item_name)

/** Beyond this, image models usually get noticeably worse. Only a warning. */
export const FOCUS_SOFT_LIMIT = 2

/** How many reference images a workflow receives; same as the backend. */
export const MAX_IMAGES = 8

const ACTIVE = ['pending', 'rendering']
export const isActive = (i: Illustration) => ACTIVE.includes(i.status)

export const mediaUrl = (name: string) => `/api/media/${name}`

/** Same placeholder rule as the backend. */
const PLACEHOLDER = /\{\{\s*((?:image:)?[A-Za-z_][A-Za-z0-9_]*)\s*\}\}/g
const KNOWN = new Set(['prompt', 'images', 'seed', 'width', 'height'])
export function placeholders(workflow: unknown): { hasPrompt: boolean; unknown: string[] } {
  const names = new Set<string>()
  const walk = (v: unknown) => {
    if (typeof v === 'string') for (const m of v.matchAll(PLACEHOLDER)) names.add(m[1])
    else if (Array.isArray(v)) v.forEach(walk)
    else if (v && typeof v === 'object') Object.values(v).forEach(walk)
  }
  walk(workflow)
  return { hasPrompt: names.has('prompt'), unknown: [...names].filter((n) => !KNOWN.has(n)).sort() }
}

/** The round summary without its leading date—time—place header, which the scene line already shows. */
export function summaryBody(summary: string | null | undefined): string {
  const text = (summary ?? '').trim()
  const [first, ...rest] = text.split('\n')
  if (!/^\d{2}/.test(first ?? '')) return text
  const parts = first.split(/\s*[—–]+\s*/).filter(Boolean)
  // A header may run straight into narration on the same line; keep only short leading parts.
  if (parts.length < 2 || parts.slice(0, 3).some((p) => p.length > 24)) return text
  return [parts.slice(3).join('—'), ...rest].join('\n').trim()
}

// ---- Preferences: this browser only, like the app's own prefs ----

const KEY = 'lorenook.illustrations'
type Backdrop = 'off' | 'subtle' | 'strong'
function load(): { backdrop: Backdrop } {
  try {
    const stored = JSON.parse(localStorage.getItem(KEY) ?? '{}')
    return { backdrop: ['off', 'subtle', 'strong'].includes(stored.backdrop) ? stored.backdrop : 'off' }
  } catch {
    return { backdrop: 'off' }
  }
}
export const illustrationPrefs = reactive(load())
watch(illustrationPrefs, () => {
  try {
    localStorage.setItem(KEY, JSON.stringify(illustrationPrefs))
  } catch {
    /* storage unavailable: keep in-memory prefs */
  }
})
