import { useState } from 'react'
import { Alert, Button, DatePicker, Empty, Select, Skeleton } from 'antd'
import { ArrowRightOutlined } from '@ant-design/icons'
import { useQuery } from '@tanstack/react-query'
import ReactEChartsCore from 'echarts-for-react/lib/core'
import * as echarts from 'echarts/core'
import { BarChart, HeatmapChart, LineChart, ScatterChart } from 'echarts/charts'
import { GridComponent, TooltipComponent, VisualMapPiecewiseComponent } from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'
import dayjs, { type Dayjs } from 'dayjs'
import { Link, useNavigate } from 'react-router'
import { api, type Analytics, type AnalyticsOutcome } from '../api'
import './overview.css'

echarts.use([BarChart, HeatmapChart, LineChart, ScatterChart, GridComponent, TooltipComponent, VisualMapPiecewiseComponent, CanvasRenderer])

const labels: Record<AnalyticsOutcome, string> = { PASS: '通过', REVIEW: '需复核', FAIL: '不通过', ERROR: '系统异常', UNKNOWN: '待归类' }
const colors: Record<AnalyticsOutcome, string> = { PASS: '#22715b', REVIEW: '#91601e', FAIL: '#b73c43', ERROR: '#755a8e', UNKNOWN: '#596d69' }
const checks: Record<string, string> = { integrity: '完整性', environment: '环境', location: '地点', cycle: '周期', parameter: '参数' }

function PanelTitle({ title, note }: { title: string; note: string }) {
  return <div className="section-title"><div><h2>{title}</h2><p>{note}</p></div></div>
}
function NoData({ text }: { text: string }) { return <div className="analysis-empty"><Empty description={text} /></div> }
function Chart({ option, height = '100%', onClick }: { option: object; height?: number | string; onClick?: (data: { taskId?: string }) => void }) {
  return <ReactEChartsCore echarts={echarts} option={option} notMerge style={{ height }} onEvents={onClick ? { click: (item: { data?: { taskId?: string } }) => item.data && onClick(item.data) } : undefined} />
}

function RiskChart({ data }: { data: Analytics }) {
  if (!data.portrait.length) return <NoData text="当前范围内没有需关注证书" />
  return <div className="portrait-visual">{(['REVIEW', 'FAIL', 'ERROR'] as const).map(status => {
    const items = data.portrait.filter(item => item.status === status)
    if (!items.length) return null
    const rows = [items]
    const groupCount = items.reduce((sum, item) => sum + item.count, 0)
    return <div className={`portrait-group ${status.toLowerCase()}`} style={{ flexGrow: groupCount }} key={status}>
      {rows.map((row, index) => <div className="portrait-row" key={index}>{row.map(item => <div className="portrait-tile" key={item.key} style={{ flexGrow: Math.max(item.count, 1) }}>
        <span className="portrait-label">{item.label}</span><div className="portrait-count"><strong>{item.count}</strong><span>次任务</span></div>
        <span className="portrait-share">占需关注任务 {Math.round(item.count / data.portrait.reduce((sum, entry) => sum + entry.count, 0) * 100)}%</span>
        <span className="portrait-checks" aria-label="组内各核验项出现最多的状态">{Object.entries(checks).map(([key, label]) => <span className="portrait-check" key={key} title={`${label}：${labels[item.checks[key]] || '待归类'}（组内主要状态）`}><i className={`portrait-dot ${item.checks[key]?.toLowerCase() || 'unknown'}`} />{label}<small>{labels[item.checks[key]] || '待归类'}</small></span>)}</span>
      </div>)}</div>)}
    </div>
  })}</div>
}

function TrendChart({ data }: { data: Analytics }) {
  if (!data.total) return <NoData text="完成核验后将显示变化趋势" />
  const dates = data.daily.map(item => item.date)
  const axis = { type: 'category', data: dates, axisLabel: { hideOverlap: true, showMaxLabel: true, formatter: (value: string) => value.slice(5), fontSize: 11, color: '#52615d' }, axisTick: { show: false }, axisLine: { lineStyle: { color: '#cbd3ce' } } }
  return <div className="trend-stack"><span>每日需复核任务占比</span><Chart option={{ animation: false, grid: { top: 7, left: 44, right: 24, bottom: 20 }, tooltip: { trigger: 'axis', valueFormatter: (value: unknown) => typeof value === 'number' ? `${value}%` : '当日无任务' }, xAxis: axis, yAxis: { type: 'value', min: 0, max: 100, interval: 50, axisLabel: { formatter: '{value}%', fontSize: 11 }, splitLine: { lineStyle: { color: '#edf0ed' } } }, series: [{ name: '需复核任务占比', type: 'line', data: data.daily.map(item => item.total ? +(item.REVIEW / item.total * 100).toFixed(1) : null), symbolSize: 7, smooth: false, connectNulls: false, lineStyle: { color: colors.REVIEW, width: 2 }, itemStyle: { color: colors.REVIEW } }] }} />
    <span>每日核验任务数</span><Chart option={{ animation: false, grid: { top: 5, left: 44, right: 24, bottom: 20 }, tooltip: { trigger: 'axis', valueFormatter: (value: unknown) => `${value} 次` }, xAxis: axis, yAxis: { type: 'value', minInterval: 1, splitNumber: 2, axisLabel: { fontSize: 11 }, splitLine: { lineStyle: { color: '#edf0ed' } } }, series: [{ name: '核验任务数', type: 'bar', data: data.daily.map(item => item.total), barMaxWidth: 16, itemStyle: { color: '#8aabbf' } }] }} /><p className="chart-caption">无任务日期不计算比例；按任务最终归类统计。</p></div>
}

function Heatmap({ data }: { data: Analytics }) {
  if (!data.matrix.length) return <NoData text="暂无可分析的仪器类别与核验项" />
  const categories = [...new Set(data.matrix.map(item => item.instrument))]
  const checkKeys = Object.keys(checks)
  return <><div className="heatmap-scroll"><Chart option={{
    animation: false,
    grid: { top: 8, left: 78, right: 12, bottom: 25 },
    visualMap: {
      type: 'piecewise', show: false, seriesIndex: 0, dimension: 2,
      pieces: [
        { lt: 0, color: '#edf0ed' },
        { value: 0, color: '#dce9e2' },
        { gt: 0, lt: 20, color: '#ebc9b9' },
        { gte: 20, lt: 40, color: '#d99079' },
        { gte: 40, color: '#a83b43' },
      ],
    },
    tooltip: { formatter: (item: { data: { value: number[]; rate: number | null } }) => `${echarts.format.encodeHTML(categories[item.data.value[1]])} / ${checks[checkKeys[item.data.value[0]]]}<br/>需关注比例：${item.data.rate === null ? '数据不足' : `${item.data.rate}%`}<br/>已归类：${item.data.value[3]} 次检查<br/>需关注包含需复核、不通过及系统异常` },
    xAxis: { type: 'category', data: checkKeys.map(key => checks[key]), axisTick: { show: false }, axisLine: { show: false }, axisLabel: { interval: 0, fontSize: 11, color: '#52615d' } },
    yAxis: { type: 'category', inverse: true, data: categories, axisTick: { show: false }, axisLine: { show: false }, axisLabel: { width: 76, overflow: 'truncate', fontSize: 11, color: '#52615d' } },
    series: [{ type: 'heatmap', data: data.matrix.map(item => ({ value: [checkKeys.indexOf(item.check), categories.indexOf(item.instrument), item.rate ?? -1, item.count], rate: item.rate, label: { color: item.rate !== null && item.rate >= 40 ? '#fff' : '#263331' } })), label: { show: true, formatter: (item: { data: { rate: number | null } }) => item.data.rate === null ? '—' : `${item.data.rate}%`, color: '#263331', fontSize: 12 }, itemStyle: { borderColor: '#fff', borderWidth: 3 } }],
  }} /></div><div className="heatmap-legend">{[['#edf0ed', '未归类'], ['#dce9e2', '0%'], ['#ebc9b9', '＜20%'], ['#d99079', '20%–＜40%'], ['#a83b43', '≥40%']].map(([color, label]) => <span key={label}><i style={{ background: color }} />{label}</span>)}</div><p className="chart-caption">颜色表示需关注比例，包含需复核，不等同于不通过率。</p></>
}

function DurationChart({ data }: { data: Analytics }) {
  const navigate = useNavigate()
  if (!data.scatter.length) return <NoData text="暂无参数点数与耗时数据" />
  return <><Chart onClick={item => item.taskId && navigate(`/workbench/records/${item.taskId}`)} option={{
    animation: false,
    grid: { top: 12, left: 60, right: 24, bottom: 36 },
    tooltip: { formatter: (item: { data: { value: number[]; filename: string; outcome: AnalyticsOutcome } }) => `${echarts.format.encodeHTML(item.data.filename)}<br/>报告归类：${labels[item.data.outcome]}<br/>已识别测量点：${item.data.value[0]} 个${item.data.value[0] === 0 ? '（未提取到点位）' : ''}<br/>任务耗时：${item.data.value[1]} 秒` },
    xAxis: { type: 'value', name: '已识别测量点数', nameLocation: 'middle', nameGap: 24, min: 0, minInterval: 1, splitLine: { lineStyle: { color: '#edf0ed' } } },
    yAxis: { type: 'value', name: '任务耗时（秒）', nameLocation: 'middle', nameGap: 43, min: 0, splitNumber: 4, splitLine: { lineStyle: { color: '#edf0ed' } } },
    series: [{ type: 'scatter', clip: false, symbolSize: 12, data: data.scatter.map(item => ({ value: [item.points, item.seconds], taskId: item.task_id, filename: item.filename, outcome: item.outcome, itemStyle: { color: colors[item.outcome], borderColor: '#fff', borderWidth: 1 } })) }],
  }} /><div className="outcome-legend">{Object.entries(labels).map(([key, label]) => <span key={key}><i style={{ background: colors[key as AnalyticsOutcome] }} />{label}</span>)}</div><p className="chart-caption">点数来自参数报告，不代表 PDF 全部点位；0 表示未提取到点位。耗时包含解析与各项核验。</p></>
}

export default function OverviewPage() {
  const [range, setRange] = useState<[Dayjs, Dayjs]>([dayjs().subtract(29, 'day'), dayjs()])
  const [instrument, setInstrument] = useState('')
  const start = range[0].format('YYYY-MM-DD')
  const end = range[1].format('YYYY-MM-DD')
  const { data, error, isLoading, refetch } = useQuery({ queryKey: ['analytics', start, end, instrument], queryFn: () => api.analytics(start, end, instrument), refetchInterval: 30000 })
  const { data: knowledge, error: knowledgeError, isLoading: knowledgeLoading } = useQuery({ queryKey: ['knowledge-status'], queryFn: api.knowledgeStatus })
  const metrics = [
    { label: '已核验任务', value: data?.total || 0, tone: 'neutral', note: '重复提交分别计数' },
    { label: '通过', value: data?.outcomes.PASS || 0, tone: 'green', note: '五项均归类为通过' },
    { label: '需复核', value: data?.outcomes.REVIEW || 0, tone: 'amber', note: '存在待人工判定项' },
    { label: '不通过', value: data?.outcomes.FAIL || 0, tone: 'red', note: '报告包含不通过项' },
    { label: '系统异常', value: data?.outcomes.ERROR || 0, tone: 'violet', note: '任务或规则执行异常' },
    { label: '待归类', value: data?.outcomes.UNKNOWN || 0, tone: 'muted', note: '报告不足以确定完整结论' },
  ]
  const heading = <div className="page-heading analytics-heading compact-heading"><div className="heading-inline"><h1>数据总览</h1><p>核验数据可视化分析</p></div>
    <div className="analytics-filters"><DatePicker.RangePicker value={range} format="YYYY-MM-DD" allowClear={false} aria-label="统计日期范围" onChange={value => { if (value?.[0] && value?.[1]) setRange([value[0], value[1]]) }} /><Select value={instrument} onChange={setInstrument} aria-label="仪器类别" options={[{ label: '全部仪器', value: '' }, ...(data?.instruments || []).map(value => ({ label: value, value }))]} /></div></div>
  if (error && !data) return <div className="page analytics-page analytics-error">{heading}<Alert type="error" showIcon message="数据总览暂时无法加载" description={(error as Error).message.includes('Not Found') ? '当前运行的后端尚未提供分析接口。请停止并重新启动后端，再点击重试。' : (error as Error).message} action={<Button size="small" onClick={() => void refetch()}>重试</Button>} /></div>
  return <div className={`page analytics-page${error && data ? ' analytics-stale' : ''}`}>
    {heading}
    {error && data && <Alert type="warning" showIcon message="自动刷新失败，当前显示上次成功加载的数据" action={<Button size="small" onClick={() => void refetch()}>重试</Button>} />}
    {isLoading && !data ? <Skeleton active /> : <>
      <div className="metric-grid analytics-metrics">{metrics.map(item => <div className={`metric-card ${item.tone}`} key={item.label}><span className="metric-label">{item.label}</span><strong>{item.value}</strong><small>{item.note}</small></div>)}</div>
      <div className="analytics-main-grid"><section className="panel portrait-panel"><PanelTitle title="需关注任务 · 主要问题分布" note={`共 ${(data?.outcomes.REVIEW || 0) + (data?.outcomes.FAIL || 0) + (data?.outcomes.ERROR || 0)} 次需关注任务；按一个主要问题归类`} />{data && <RiskChart data={data} />}<p className="chart-caption">同一任务可能存在多项问题；各项标记为组内出现最多的状态。</p></section><section className="panel"><PanelTitle title="核验变化" note="按提交日期统计；日期采用北京时间" />{data && <TrendChart data={data} />}</section></div>
      <div className="analytics-secondary-grid"><section className="panel"><PanelTitle title="仪器类别 × 核验项" note="需关注检查次数占已归类检查次数的比例" />{data && <Heatmap data={data} />}</section><section className="panel"><PanelTitle title="已识别点数与任务耗时" note="每个点代表一次任务；点击打开原文与报告" />{data && <DurationChart data={data} />}</section><section className="panel knowledge-summary"><PanelTitle title="依据库存储状态" note="存储检测不代表条目完整或匹配可靠" /><div className="knowledge-status-list">{knowledge?.map(item => <div className="knowledge-status-row" key={item.type}><span>{item.label}</span><strong className={item.available ? 'available' : 'unavailable'}>{!item.available ? '未检测到存储' : item.usable ? '可读取条目' : item.count === 0 ? '暂无条目' : '存储待检查'}</strong><small>版本 {item.version || '未记录'} · {item.count === null ? '条目数未知' : `${item.count} 条`}</small></div>)}{knowledgeLoading && <Skeleton active paragraph={{ rows: 3 }} />}{knowledgeError && <NoData text="依据库状态加载失败，请稍后重试" />}{knowledge && !knowledge.length && <NoData text="暂无依据库存储信息" />}</div><div className="knowledge-summary-foot"><Link to="/workbench/knowledge">进入知识库 <ArrowRightOutlined /></Link></div></section></div>
    </>}
  </div>
}
