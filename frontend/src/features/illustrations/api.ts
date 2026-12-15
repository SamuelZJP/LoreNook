import { request, type Schemas } from '@/api/client'

export type ImageWorkflow = Schemas['ImageWorkflowRead']
export type ImageWorkflowCreate = Schemas['ImageWorkflowCreate']
export type ImageWorkflowPatch = Schemas['ImageWorkflowPatch']
export type Illustration = Schemas['IllustrationRead']
/** One event of the progress stream; not in the OpenAPI schema because it is not a JSON response. */
export type IllustrationProgress = {
  status: Illustration['status']
  queued: boolean
  node: string | null
  value: number | null
  max: number | null
}
export type IllustrationSettings = Schemas['IllustrationSettings']
export type ImageItem = Schemas['ImageItemRead']
export type ImageItemInput = Schemas['ImageItemInput']
export type ImageItemSetup = Schemas['ImageItemSetup']
export type ItemGranularity = ImageItem['granularity']
export type ItemTrigger = ImageItem['trigger']
export type IllustrationSlot = Schemas['IllustrationSlot']
export type IllustrationRequest = Schemas['IllustrationRequest']
export type CastMember = Schemas['CastMemberRead']
export type CastMemberInput = Schemas['CastMemberInput']
export type Appearance = Schemas['AppearanceInput']
export type FocusOptions = Schemas['FocusOptions']

export type WorkflowScope = { chatId: string | null }

const json = (method: string, body?: unknown) => ({ method, body })
const workflowBase = (s: WorkflowScope) => (s.chatId ? `/api/chats/${s.chatId}/image-workflows` : '/api/image-workflows')

export const illustrationApi = {
  workflows: (s: WorkflowScope) => request<ImageWorkflow[]>(workflowBase(s)),
  createWorkflow: (s: WorkflowScope, body: ImageWorkflowCreate) => request<ImageWorkflow>(workflowBase(s), json('POST', body)),
  patchWorkflow: (s: WorkflowScope, id: string, body: ImageWorkflowPatch) =>
    request<ImageWorkflow>(`${workflowBase(s)}/${id}`, json('PATCH', body)),
  deleteWorkflow: (s: WorkflowScope, id: string) => request<void>(`${workflowBase(s)}/${id}`, json('DELETE')),
  importWorkflow: (chatId: string, sourceId: string) =>
    request<ImageWorkflow>(`/api/chats/${chatId}/image-workflows/import`, json('POST', { source_id: sourceId })),

  settings: (chatId: string) => request<IllustrationSettings>(`/api/chats/${chatId}/illustration-settings`),
  putSettings: (chatId: string, body: IllustrationSettings) =>
    request<IllustrationSettings>(`/api/chats/${chatId}/illustration-settings`, json('PUT', body)),
  items: (chatId: string) => request<ImageItem[]>(`/api/chats/${chatId}/image-items`),
  putItems: (chatId: string, items: ImageItemInput[]) =>
    request<ImageItem[]>(`/api/chats/${chatId}/image-items`, json('PUT', { items })),
  setup: (chatId: string, body: Schemas['IllustrationSetup']) =>
    request<ImageItem[]>(`/api/chats/${chatId}/illustration-setup`, json('POST', body)),
  focusOptions: (chatId: string) => request<FocusOptions>(`/api/chats/${chatId}/focus-options`),

  // `owner` is `/api/characters/{id}` or `/api/chats/{id}`.
  cast: (owner: string) => request<CastMember[]>(`${owner}/cast`),
  putCast: (owner: string, members: CastMemberInput[]) => request<CastMember[]>(`${owner}/cast`, json('PUT', { members })),
  // `owner` is `/api/user-identities/{id}` or `/api/chats/{id}`.
  appearance: (owner: string) => request<Appearance>(`${owner}/appearance`),
  putAppearance: (owner: string, body: Appearance) => request<Appearance>(`${owner}/appearance`, json('PUT', body)),

  illustrations: (chatId: string) => request<Illustration[]>(`/api/chats/${chatId}/illustrations`),
  progressUrl: (chatId: string) => `/api/chats/${chatId}/illustrations/progress`,
  slots: (chatId: string, roundId: string) =>
    request<IllustrationSlot[]>(`/api/chats/${chatId}/rounds/${roundId}/illustration-slots`),
  illustrate: (chatId: string, roundId: string, body: IllustrationRequest) =>
    request<Illustration>(`/api/chats/${chatId}/rounds/${roundId}/illustrations`, json('POST', body)),
  patchIllustration: (chatId: string, id: string, body: Schemas['IllustrationPatch']) =>
    request<Illustration>(`/api/chats/${chatId}/illustrations/${id}`, json('PATCH', body)),
  image: (chatId: string, id: string) => `/api/chats/${chatId}/illustrations/${id}/image`,
}
