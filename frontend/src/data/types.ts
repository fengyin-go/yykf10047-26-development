/** 工作台的记录、分页结果与操作回执。 */

export type EntryRow = {
  id: number
  status: string
  pending: boolean
  abnormal: boolean
  [field: string]: string | number | boolean
}

export type ModuleMeta = {
  key: string
  name: string
  entity: string
  desc: string
  fields: string[]
  statuses: string[]
  actions: string[]
  actionTargets: Record<string, string>
  hold?: { action: string; source: string; match_field: string; source_status: string; message: string } | null
  metrics: string[]
  // 领域模块的进度字段不在主状态上时（如启用状态、受理结果），在这里指明。
  progressField?: string
  pendingStatus?: string
  doneStatus?: string
}

export type PageResult = {
  items: EntryRow[]
  total: number
  page: number
  size: number
}

export type ActionResult = {
  ok: boolean
  message: string
}

export type OverviewResult = {
  cards: { label: string; value: number }[]
  modules: { name: string; created: number; pending: number; abnormal: number }[]
}

export type ScopeResult = {
  范围: string
  状态: string
  可受理: boolean
  原因: string
  待补原因?: string
  证据?: { 验证ID: number; 证据版本: string; 覆盖范围: string } | null
  未能使用资料?: { 验证ID: number; 原因: string }[]
}

export type EnablementApplication = {
  id: number
  启用单号: string
  方法编号: string
  申请范围: string
  启用状态: string
  待补范围: string
  可受理范围: string
  启用清单: string
  初次缺项?: string
  本次缺项?: string
  本次证据?: string
  尝试记录?: { 序号: number; 时间: string; 动作: string; 可受理范围: string; 待补范围: string; 缺项原因: string }[]
  回执?: Record<string, unknown>
}

export type MethodEnablementView = {
  方法编号: string
  适用范围: string[]
  启用状态: string
  可受理范围: string
  待补范围: string
  启用清单: string
  逐范围: ScopeResult[]
  空态: boolean
  启用单: EnablementApplication | null
  启用单号: string
}

export type CommissionReceipt = {
  回执号?: string
  可受理?: boolean
  结论?: string
  范围?: string
  可受理范围?: string
  待补范围?: string
  待补原因?: string
  其他待补范围?: string
  其他待补原因?: string
}

export type CommissionReceiptView = {
  回执: CommissionReceipt
  回执号: string
  受理结果: string
  可受理范围: string
  待补范围: string
  待补原因: string
  重试记录: { 时间: string; 说明: string; 回执号?: string }[]
  重判记录: { 时间: string; 原因: string; 新结果: string; 说明: string }[]
}

export type EnablementSummaryView = {
  启用单: EnablementApplication
  逐范围: ScopeResult[]
  初次缺项: string
  本次缺项: string
  本次证据: string
  证据记录: { 范围: string; 验证ID: number; 证据版本: string }[]
  尝试记录: EnablementApplication['尝试记录']
  回执: Record<string, unknown>
}
