import { fetchJson, request } from './client'
import { moduleMeta } from '@/data/modules'
import type { ActionResult, EntryRow, OverviewResult, PageResult } from '@/data/types'

export { moduleMeta }

export async function listEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<PageResult> {
  const query = new URLSearchParams(filters).toString()
  const response = await request(`/api/${key}?${query}`)
  if (!response.ok) throw new Error('业务数据读取失败')
  return await response.json()
}

export async function createEntry(
  key: string,
  values: Record<string, string>,
): Promise<ActionResult> {
  const response = await request(`/api/${key}`, {
    method: 'POST',
    body: JSON.stringify({ values }),
  })
  return await response.json()
}

export async function runAction(
  key: string,
  id: number,
  action: string,
): Promise<ActionResult> {
  const response = await request(`/api/${key}/${id}/actions`, {
    method: 'POST',
    body: JSON.stringify({ action }),
  })
  return await response.json()
}

export async function downloadEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<void> {
  const query = new URLSearchParams(filters).toString()
  const response = await request(`/api/${key}/export?${query}`)
  if (!response.ok) throw new Error('业务数据导出失败')
  const url = URL.createObjectURL(await response.blob())
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = `${key}.csv`
  document.body.appendChild(anchor)
  anchor.click()
  document.body.removeChild(anchor)
  URL.revokeObjectURL(url)
}

export async function loadOverview(): Promise<OverviewResult> {
  const response = await request('/api/overview')
  if (!response.ok) throw new Error('运营概览读取失败')
  return await response.json()
}

// ── 借展登记与进场交接 ─────────────────────────────────────────

async function unwrapAction(response: Response, fallback: string) {
  let payload: any = null
  try {
    payload = await response.json()
  } catch {
    payload = null
  }
  if (!response.ok) {
    const detail = payload?.detail
    const message =
      (typeof detail === 'string' ? detail : detail?.message) ||
      payload?.message ||
      `${fallback}（接口返回 ${response.status}）`
    throw new Error(message)
  }
  return payload
}

export async function setExhibitionRelations(
  exhibitionId: number,
  creationWorkIds: string,
  artisanIds = '',
): Promise<any> {
  const query = new URLSearchParams({
    exhibition_id: String(exhibitionId),
    creation_work_ids: creationWorkIds,
    artisan_ids: artisanIds,
  })
  // 关联接口用 200 + ok=false 表示“清单里混入了无效作品”，页面据此展示提示。
  return await fetchJson<any>(`/api/cross/exhibition/relations?${query}`, { method: 'POST' })
}

export async function loadExhibitionLoanDetail(exhibitionId: number): Promise<any> {
  return await fetchJson<any>(`/api/cross/exhibition/loan-detail?exhibition_id=${exhibitionId}`)
}

export async function loadCreationWorkLoanDetail(creationWorkId: number): Promise<any> {
  return await fetchJson<any>(`/api/cross/creation_work/loan-detail?creation_work_id=${creationWorkId}`)
}

export async function receiveHandover(
  exhibitionId: number,
  creationWorkIds: string,
  period = '',
): Promise<any> {
  const response = await request('/api/cross/creation_work/handover', {
    method: 'POST',
    body: JSON.stringify({
      exhibition_id: exhibitionId,
      creation_work_ids: creationWorkIds,
      period: period || null,
    }),
  })
  return await unwrapAction(response, '进场交接办理失败')
}

export async function listHandovers(
  exhibitionId: number,
  creationWorkIds = '',
  period = '',
): Promise<any> {
  const query = new URLSearchParams({ exhibition_id: String(exhibitionId) })
  if (creationWorkIds) query.set('creation_work_ids', creationWorkIds)
  if (period) query.set('period', period)
  return await fetchJson<any>(`/api/cross/exhibition/handovers?${query}`)
}
