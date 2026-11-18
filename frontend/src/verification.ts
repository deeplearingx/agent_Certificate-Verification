import type { AnalyticsOutcome } from './api'

export const outcomes = {
  PASS: { label: '通过', color: '#16755c', light: '#78d6b6' },
  REVIEW: { label: '需复核', color: '#9a5a0b', light: '#f1bb66' },
  FAIL: { label: '不通过', color: '#aa374b', light: '#fa96a0' },
  ERROR: { label: '系统异常', color: '#6c51a0', light: '#c4afe9' },
  UNKNOWN: { label: '待归类', color: '#566777', light: '#b6c6d4' },
} satisfies Record<AnalyticsOutcome, { label: string; color: string; light: string }>

export const outcomeKeys = Object.keys(outcomes) as AnalyticsOutcome[]

export const verificationChecks = [
  { key: 'integrity', short: '完整性', label: '信息完整性' },
  { key: 'environment', short: '环境', label: '环境条件' },
  { key: 'location', short: '地点', label: '校准地点' },
  { key: 'cycle', short: '周期', label: '校准周期' },
  { key: 'parameter', short: '参数', label: '参数与不确定度' },
]

export const formatNumber = new Intl.NumberFormat('zh-CN').format
export const formatPercent = new Intl.NumberFormat('zh-CN', { style: 'percent', maximumFractionDigits: 1 }).format
