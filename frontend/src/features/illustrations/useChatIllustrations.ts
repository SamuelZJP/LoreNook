import { computed, inject, nextTick, onScopeDispose, provide, reactive, ref, watch, type InjectionKey, type Ref } from 'vue'
import { useQuery, useQueryClient } from '@tanstack/vue-query'
import type { RoundRead } from '@/api/endpoints'
import { toast } from '@/composables/toast'
import { illustrationApi, type Illustration, type IllustrationProgress, type IllustrationRequest, type IllustrationSlot } from './api'
import { isActive, illustrationPrefs, slotKey } from './lib'
import { pickReadingRound } from './reading'
import { illustrationsAvailable } from './access'

/** Where the chat view is laid out: `docked` while the side panel sits beside the conversation. */
export interface IllustrationLayout { docked: Ref<boolean>; scroller: Ref<HTMLElement | undefined> }

/**
 * The illustration state of one open chat, shared by the pieces placed inside the chat view.
 * While the panel is docked, plates leave the reading column for the panel, which shows the
 * illustration of the round being read.
 */
export function provideChatIllustrations(chatId: Ref<string>, rounds: Ref<RoundRead[]>, layout: IllustrationLayout) {
  const qc = useQueryClient()
  const query = useQuery({
    queryKey: computed(() => ['illustrations', chatId.value]),
    queryFn: () => illustrationApi.illustrations(chatId.value),
    enabled: illustrationsAvailable,
    // The progress stream drives updates; this only covers a stream that can't get through.
    refetchInterval: (q) => ((q.state.data ?? []).some(isActive) ? 15000 : false),
  })
  const items = useQuery({
    queryKey: computed(() => ['image-items', chatId.value]),
    queryFn: () => illustrationApi.items(chatId.value),
    enabled: illustrationsAvailable,
  })
  const refresh = () => qc.invalidateQueries({ queryKey: ['illustrations', chatId.value] })

  /** Live state of running jobs by illustration id, while the stream is open. */
  const progress = ref<Record<string, IllustrationProgress>>({})
  let stream: EventSource | null = null
  function closeStream() {
    stream?.close()
    stream = null
    progress.value = {}
  }
  function openStream() {
    stream = new EventSource(illustrationApi.progressUrl(chatId.value))
    stream.onmessage = (event) => {
      const next: Record<string, IllustrationProgress> = JSON.parse(event.data)
      const before = progress.value
      progress.value = next
      // A job started, advanced or ended: the list holds its stored fields.
      if ([...Object.keys(before), ...Object.keys(next)].some((id) => before[id]?.status !== next[id]?.status)) refresh()
    }
  }
  const running = computed(() => (query.data.value ?? []).some(isActive))
  watch([running, chatId], ([on]) => {
    closeStream()
    if (on) openStream()
  }, { immediate: true })
  onScopeDispose(closeStream)

  // An archive that just completed may have queued a job.
  const latestArchived = computed(() => rounds.value.filter((r) => r.archive_step === 'complete').at(-1)?.id)
  watch(latestArchived, (now, before) => { if (before !== undefined || now !== undefined) refresh() })

  /**
   * Newest attempt per slot, by round. Within a round: in item order (deleted items last), then in the
   * order the slots were first drawn, which is roster order for automatic per-role images.
   */
  const byRound = computed(() => {
    const order = new Map((items.data.value ?? []).map((item, i) => [item.id, i]))
    const latest = new Map<string, Illustration>()
    const first = new Map<string, number>()
    ;(query.data.value ?? []).forEach((item, n) => {
      const key = slotKey(item)
      if (!first.has(key)) first.set(key, n)
      latest.set(key, item)
    })
    const rank = (i: Illustration) => order.get(i.item_id ?? '') ?? Infinity
    const map = new Map<string, Illustration[]>()
    for (const item of latest.values()) map.set(item.round_id, [...(map.get(item.round_id) ?? []), item])
    for (const list of map.values()) list.sort((a, b) => rank(a) - rank(b) || first.get(slotKey(a))! - first.get(slotKey(b))!)
    return map
  })
  const slotsOf = (roundId: string) => byRound.value.get(roundId) ?? []
  const itemList = computed(() => items.data.value ?? [])
  const enabled = computed(() => itemList.value.length > 0)

  /** The slot shown on each round's plate, once the reader picks one; otherwise the first that isn't hidden. */
  const chosen = reactive(new Map<string, string>())
  function selected(roundId: string): Illustration | undefined {
    const list = slotsOf(roundId)
    const key = chosen.get(roundId)
    return list.find((i) => slotKey(i) === key) ?? list.find((i) => !i.hidden) ?? list[0]
  }
  const select = (item: Illustration) => chosen.set(item.round_id, slotKey(item))
  const allHidden = (roundId: string) => slotsOf(roundId).every((i) => i.hidden)

  /** Ready, visible images in order of round, item and role. */
  const gallery = computed(() => rounds.value.flatMap((round) =>
    slotsOf(round.id).filter((i) => i.status === 'ready' && !i.hidden).map((illustration) => ({ round, illustration }))))
  /** The latest round's first scene image, or any image of it. */
  const backdrop = computed(() => {
    if (illustrationPrefs.backdrop === 'off') return null
    const last = gallery.value.at(-1)
    if (!last) return null
    const own = gallery.value.filter((g) => g.round.id === last.round.id).map((g) => g.illustration)
    return own.find((i) => !i.role) ?? own[0]
  })

  const viewing = ref<string | null>(null)
  const promptOf = ref<Illustration | null>(null)
  const choosingFocus = ref<Illustration | null>(null)
  const requesting = reactive(new Set<string>())

  const report = (e: unknown) => toast(e instanceof Error ? e.message : String(e), 'error')
  const requestKey = (roundId: string, body: IllustrationRequest) => `${roundId}|${body.item_id}|${body.role ?? ''}`
  async function request(roundId: string, body: IllustrationRequest) {
    const key = requestKey(roundId, body)
    if (requesting.has(key)) return
    requesting.add(key)
    try {
      await illustrationApi.illustrate(chatId.value, roundId, body)
      chosen.set(roundId, key)
    } catch (e) {
      report(e)
    } finally {
      requesting.delete(key)
    }
  }
  /** A new attempt at one image's slot; `focus` overrides the main characters of a scene image. */
  async function redraw(item: Illustration, focus?: string[]) {
    if (!item.item_id) return
    await request(item.round_id, { item_id: item.item_id, role: item.role, focus })
    refresh()
  }
  /** Draw what the round doesn't have yet: of one item, or of every item. One request per image. */
  async function drawMissing(roundId: string, missing: IllustrationSlot[]) {
    if (!missing.length) {
      toast('本回合已经有这些插图', 'info')
      return
    }
    for (const slot of missing) await request(roundId, { item_id: slot.item_id, role: slot.role })
    // The first new image is the one the plate shows.
    chosen.set(roundId, requestKey(roundId, missing[0]))
    refresh()
  }
  /** Slots the round could draw now that have no image yet. */
  async function missingSlots(roundId: string): Promise<IllustrationSlot[]> {
    const drawn = new Set(slotsOf(roundId).map(slotKey))
    const slots = await illustrationApi.slots(chatId.value, roundId)
    return slots.filter((s) => !drawn.has(`${roundId}|${s.item_id}|${s.role}`))
  }
  async function setHidden(list: Illustration[], hidden: boolean) {
    // A hidden image stops being the one shown, so the plate moves on to the next visible one.
    if (hidden) for (const item of list) if (chosen.get(item.round_id) === slotKey(item)) chosen.delete(item.round_id)
    try {
      await Promise.all(list.map((item) => illustrationApi.patchIllustration(chatId.value, item.id, { hidden })))
    } catch (e) {
      report(e)
    } finally {
      refresh()
    }
  }
  const busy = (item: Illustration) => (item.item_id ? requesting.has(requestKey(item.round_id, { item_id: item.item_id, role: item.role })) : false) || isActive(item)
  /** The round's page should take the full reading width to hold a plate. */
  const occupies = (roundId: string) => slotsOf(roundId).some((i) => !i.hidden)

  // Each illustrated round shown in the timeline registers its marker; the reading round follows the scroll.
  const docked = layout.docked
  const markers = new Map<string, HTMLElement>()
  const reading = ref<string | null>(null)
  function mark(roundId: string, el: HTMLElement | null) {
    if (el) markers.set(roundId, el)
    else markers.delete(roundId)
  }
  function locate() {
    const view = layout.scroller.value
    if (!docked.value || !view) return
    const top = view.getBoundingClientRect().top
    const order = new Map(rounds.value.map((r, i) => [r.id, i]))
    const marks = [...markers.entries()]
      .map(([roundId, el]) => ({ roundId, top: el.getBoundingClientRect().top - top }))
      .sort((a, b) => (order.get(a.roundId) ?? 0) - (order.get(b.roundId) ?? 0))
    const atEnd = view.scrollHeight - view.scrollTop - view.clientHeight < 8
    reading.value = pickReadingRound(marks, view.clientHeight / 2, atEnd)
  }
  let frame = 0
  const onScroll = () => { cancelAnimationFrame(frame); frame = requestAnimationFrame(locate) }
  watch(layout.scroller, (el, old) => {
    old?.removeEventListener('scroll', onScroll)
    el?.addEventListener('scroll', onScroll, { passive: true })
  }, { immediate: true })
  watch([docked, byRound, rounds], () => nextTick(locate))
  onScopeDispose(() => { layout.scroller.value?.removeEventListener('scroll', onScroll); cancelAnimationFrame(frame) })
  /** Show a round's illustration in the panel, e.g. from its marker. */
  const show = (roundId: string) => { reading.value = roundId }
  /**
   * The round whose plate the docked panel shows: the reading round's own unless all its images are hidden
   * (a failed one too, so it can be retried there); otherwise the nearest earlier one with a ready, visible image.
   */
  const current = computed(() => {
    const list = rounds.value
    const at = reading.value ? list.findIndex((r) => r.id === reading.value) : list.length - 1
    if (at >= 0 && occupies(list[at].id)) return list[at].id
    for (let i = (at >= 0 ? at : list.length) - 1; i >= 0; i--) {
      if (slotsOf(list[i].id).some((item) => !item.hidden && item.status === 'ready')) return list[i].id
    }
    return null
  })

  const state = {
    chatId, items: itemList, byRound, slotsOf, progress, enabled, selected, select, allHidden, gallery, backdrop, viewing, promptOf,
    choosingFocus, redraw, drawMissing, missingSlots, setHidden, busy, occupies, docked, reading, current, mark, show,
  }
  provide(KEY, state)
  return state
}

const KEY: InjectionKey<ReturnType<typeof provideChatIllustrations>> = Symbol('chat-illustrations')

export function useChatIllustrations() {
  const state = inject(KEY)
  if (!state) throw new Error('provideChatIllustrations was not called')
  return state
}
