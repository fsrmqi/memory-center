import { ref } from 'vue'
export const personalOnly = ref(false)
export const noteSession = ref('')
export const token = ref('')
export const notice = ref('')
export const failure = ref('')
export const undoAction = ref<{ label: string; run: () => Promise<void> } | null>(null)
let feedbackVersion = 0
export type Item = { id: string; revision: number; title?: string; content?: string; status?: string; [key: string]: any }
export type Workspace = { workspace_id: string; name: string; root: string; status: string; revision: number; index_status?: string; generation?: string; services: {service_id:string;name:string;path:string;type:string}[] }
export async function api(path: string, method = 'GET', body?: unknown) {
  const payload = body === undefined && ['POST','PUT','PATCH'].includes(method) ? {} : body
  const response = await fetch('/api/v1' + path, {
    method, headers: { Authorization: 'Bearer ' + token.value, ...(payload === undefined ? {} : { 'Content-Type': 'application/json' }) },
    body: payload === undefined ? undefined : JSON.stringify(payload), signal: AbortSignal.timeout(120000),
  }).catch(error => {
    throw new Error(error?.name === 'TimeoutError' ? '等待服务响应超时，请核对保存状态后重试' : '无法连接服务，请检查连接后重试')
  })
  const raw = await response.text()
  let value
  try { value = raw ? JSON.parse(raw) : null }
  catch { throw new Error('服务未返回有效数据，请检查连接后重试') }
  if (!response.ok) {
    const fallback: Record<number,string> = {403:'当前连接无权执行此操作',404:'内容不存在或当前模式不支持此操作',422:'请检查输入内容和长度'}
    throw new Error(value?.error?.message || fallback[response.status] || '请求失败，请重试')
  }
  return value
}
export function clearFeedback() {
  feedbackVersion++
  failure.value = notice.value = ''
  undoAction.value = null
}
export async function action(
  task: () => Promise<void>,
  message = '操作完成',
  undo?: { label?: string; run: () => Promise<void> }
) {
  const version = message ? ++feedbackVersion : feedbackVersion
  if (message) { failure.value = ''; notice.value = ''; undoAction.value = null }
  try {
    await task()
    if (message && version === feedbackVersion) {
      notice.value = message
      undoAction.value = undo ? { label: undo.label || '撤销', run: undo.run } : null
    }
  } catch (error) {
    if (version === feedbackVersion) {
      notice.value = ''
      undoAction.value = null
      failure.value = error instanceof Error ? error.message : '操作失败'
    }
  }
}
export const states: Record<string, string> = { ready:'可查询',stale:'需重建',not_indexed:'未索引',active:'已接入', paused:'已暂停', queued:'排队中',running:'索引中',succeeded:'成功',failed:'失败',cancelled:'已取消',interrupted:'已中断',confirmed:'已确认',pending:'待确认',rejected:'已拒绝',deleted:'已移除' }
