import type { ApiEnvelope } from '../types'

let accessToken = ''

if (typeof window !== 'undefined') {
  const fragment = new URLSearchParams(window.location.hash.replace(/^#/, ''))
  const tokenFromLink = fragment.get('access_token') || ''
  try {
    accessToken = tokenFromLink || window.sessionStorage.getItem('file-governance-access') || ''
    if (tokenFromLink) window.sessionStorage.setItem('file-governance-access', tokenFromLink)
  } catch {
    // 浏览器禁用会话存储时，仍可使用本次打开页面时附带的访问凭证。
    accessToken = tokenFromLink
  }
  if (tokenFromLink) {
    window.history.replaceState(null, '', `${window.location.pathname}${window.location.search}`)
  }
}

export class ApiError extends Error {
  code: string
  status: number

  constructor(message: string, code = 'REQUEST_FAILED', status = 0) {
    super(message)
    this.code = code
    this.status = status
  }
}

export async function api<T>(path: string, options: RequestInit = {}): Promise<T> {
  const headers = new Headers(options.headers)
  if (accessToken) headers.set('Authorization', `Bearer ${accessToken}`)
  if (options.body && !headers.has('Content-Type')) headers.set('Content-Type', 'application/json')
  let response: Response
  try {
    response = await fetch(`/api/v1${path}`, { ...options, headers, credentials: 'same-origin' })
  } catch {
    throw new ApiError('暂时无法连接本机服务。请确认 File Governance 仍在运行。')
  }
  let payload: ApiEnvelope<T>
  try {
    payload = await response.json() as ApiEnvelope<T>
  } catch {
    throw new ApiError('本机服务返回了无法识别的内容，请刷新后重试。', 'INVALID_RESPONSE', response.status)
  }
  if (!response.ok || payload.error) {
    throw new ApiError(payload.error?.message || '操作未完成，请稍后重试。', payload.error?.code, response.status)
  }
  return payload.data as T
}

export function jsonBody(value: unknown = {}): Pick<RequestInit, 'body'> {
  return { body: JSON.stringify(value) }
}

export async function downloadFile(path: string, fileName: string) {
  const headers = new Headers()
  if (accessToken) headers.set('Authorization', `Bearer ${accessToken}`)
  const response = await fetch(`/api/v1${path}`, { headers, credentials: 'same-origin' })
  if (!response.ok) throw new ApiError('下载未完成，请稍后重试。', 'DOWNLOAD_FAILED', response.status)
  const url = URL.createObjectURL(await response.blob())
  const link = document.createElement('a')
  link.href = url
  link.download = fileName
  document.body.appendChild(link)
  link.click()
  link.remove()
  window.setTimeout(() => URL.revokeObjectURL(url), 60_000)
}

export function hasLocalAccess() {
  return Boolean(accessToken)
}
