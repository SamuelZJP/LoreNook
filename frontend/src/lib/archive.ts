import type { RoundRead, PendingStep } from '@/api/endpoints'

export const STEP_LABELS: Record<RoundRead['archive_step'], string> = {
  world_update: '主时空',
  role_update: '角色',
  arbitration: '裁决',
  round_summary: '回合摘要',
  episode_decision: '情节判定',
  episode_summary: '情节摘要',
  role_episode: '角色情节',
  complete: '已完成',
}

export const STEP_ORDER: RoundRead['archive_step'][] = [
  'world_update',
  'role_update',
  'arbitration',
  'round_summary',
  'episode_decision',
  'episode_summary',
  'role_episode',
  'complete',
]

export const PURPOSE_LABELS = {
  writing: '写作',
  world: '主时空',
  role: '角色',
  arbiter: '裁决',
  round_summary: '回合摘要',
  episode_summary: '情节摘要',
} as const

/** Whether the round's state is saved: it is once the engine steps are done. */
export function hasState(round: Pick<RoundRead, 'archive_step'>): boolean {
  return !['world_update', 'role_update', 'arbitration'].includes(round.archive_step)
}

// Steps a world card without roles skips.
export const ROLE_STEPS: RoundRead['archive_step'][] = ['role_update', 'arbitration']

export function pendingStep(round: RoundRead | null | undefined): PendingStep | null {
  if (!round || round.archive_step === 'complete') return null
  return round.archive_step
}
