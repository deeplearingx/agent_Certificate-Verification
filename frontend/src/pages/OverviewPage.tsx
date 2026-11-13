import { useState } from 'react'
import { Alert, Button, DatePicker, Empty, Select, Skeleton } from 'antd'
import { ArrowRightOutlined } from '@ant-design/icons'
import { useQuery } from '@tanstack/react-query'
import ReactEChartsCore from 'echarts-for-react/lib/core'
import * as echarts from 'echarts/core'
import { BarChart, HeatmapChart, LineChart, ScatterChart } from 'echarts/charts'
import { GridComponent, TooltipComponent } from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'
import dayjs, { type Dayjs } from 'dayjs'
import { Link, useNavigate } from 'react-router'
import { api, type Analytics, type AnalyticsOutcome } from '../api'
import './overview.css'

echarts.use([BarChart, HeatmapChart, LineChart, ScatterChart, GridComponent, TooltipComponent, CanvasRenderer])

const labels: Record<AnalyticsOutcome, string> = { PASS: '通过', REVIEW: '需复核', FAIL: '不通过', ERROR: '系统异常', UNKNOWN: '待归类' }
const colors: Record<AnalyticsOutcome, string> = { PASS: '#22715b', REVIEW: '#91601e', FAIL: '#b73c43', ERROR: '#755a8e', UNKNOWN: '#596d69' }
const checks: Record<string, string> = { integrity: '完整性', environment: '环境', location: '地点', cycle: '周期', parameter: '参数' }

function PanelTitle({ title, note }: { title: string; note: string }) {
  return <div className="section-title"><div><h2>{title}</h2><p>{note}</p></div></div>
}
function NoData({ text }: { text: string }) { return <div className="analysis-empty"><Empty description={text} /></div> }
function Chart({ option, height = 290, onClick }: { option: object; height?: number; onClick?: (data: { taskId?: string }) => void }) {
  return <ReactEChartsCore echarts={echarts} option={option} style={{ height }} onEvents={onClick ? { click: (item: { data: { taskId?: string } }) => onClick(item.data) } : undefined} />
}

function RiskChart({ data }: { data: Analytics }) {
  if (!data.portrait.length) return <NoData text="当前范围内没有需关注证书" />
  return <div className="portrait-visual">{(['REVIEW', 'FAIL', 'ERROR'] as const).map(status => {
    const items = data.portrait.filter(item => item.status === status)
    if (!items.length) return null
    const rows = status === 'ERROR' ? [items] : [items.slice(0, 2), items.slice(2, 4)].filter(row => row.length)
    return <div className={`portrait-group ${status.toLowerCase()}`} style={{ flexGrow: Math.max(items.reduce((sum, item) => sum + item.count, 0), status === 'ERROR' ? 18 : 32) }} key={status}>
      {rows.map((row, index) => <div className="portrait-row" key={index}>{row.map(item => <div className="portrait-tile" key={item.key} style={{ flexGrow: Math.max(item.count, 1) }}>
        <span className="portrait-label">{item.label}</span><strong>{item.count}</strong>
        <span className="portrait-checks" aria-label="五项核验的主要状态">{Object.entries(checks).map(([key, label]) => <i className={`portrait-dot ${item.checks[key]?.toLowerCase() || 'unknown'}`} key={key} title={`${label}：${labels[item.checks[key]] || '待归类'}`} />)}</span>
      </div>)}</div>)}
    </div>
  })}</div>
}

function TrendChart({ data }: { data: Analytics }) {
  if (!data.total) return <NoData text="完成核验后将显示变化趋势" />
  const dates = data.daily.map(item => item.date.slice(5))
  const axis = { type: 'category', data: dates, axisLabel: { interval: Math.max(0, Math.ceil(dates.length / 6) - 1), fontSize: 11, color: '#52615d' }, axisTick: { show: false }, axisLine: { lineStyle: { color: '#cbd3ce' } } }
  return <div className="trend-stack"><span>近段时间需复核比例</span><Chart height={94} option={{ grid: { top: 8, left: 39, right: 11, bottom: 20 }, tooltip: { trigger: 'axis' }, xAxis: axis, yAxis: { type: 'value', min: 0, max: 100, axisLabel: { formatter: '{value}%' }, splitLine: { lineStyle: { color: '#edf0ed' } } }, series: [{ type: 'line', data: data.daily.map(item => item.total ? +(item.REVIEW / item.total * 100).toFixed(1) : null), symbolSize: 4, smooth: .25, lineStyle: { color: colors.REVIEW, width: 2 }, itemStyle: { color: colors.REVIEW } }] }} />
    <span>同期核验量</span><Chart height={58} option={{ grid: { top: 5, left: 39, right: 11, bottom: 18 }, tooltip: { trigger: 'axis' }, xAxis: axis, yAxis: { type: 'value', minInterval: 1, splitLine: { lineStyle: { color: '#edf0ed' } } }, series: [{ type: 'bar', data: data.daily.map(item => item.total), barMaxWidth: 12, itemStyle: { color: '#8aabbf' } }] }} /></div>
}

function Heatmap({ data }: { data: Analytics }) {
  if (!data.matrix.length) return <NoData text="暂无可分析的仪器类别与核验项" />
  const categories = data.instruments
  const checkKeys = Object.keys(checks)
  return <Chart height={155} option={{
    grid: { top: 10, left: 90, right: 18, bottom: 25 },
    tooltip: { formatter: (item: { data: { value: number[]; rate: number | null } }) => `${categories[item.data.value[1]]} / ${checks[checkKeys[item.data.value[0]]]}<br/>关注比例：${item.data.rate === null ? '数据不足' : `${item.data.rate}%`}<br/>已归类：${item.data.value[3]} 项` },
    xAxis: { type: 'category', data: checkKeys.map(key => checks[key]), axisTick: { show: false }, axisLine: { show: false }, axisLabel: { fontSize: 11, color: '#52615d' } },
    yAxis: { type: 'category', data: categories, axisTick: { show: false }, axisLine: { show: false }, axisLabel: { width: 76, overflow: 'truncate', fontSize: 11, color: '#52615d' } },
    series: [{ type: 'heatmap', data: data.matrix.map(item => ({ value: [checkKeys.indexOf(item.check), categories.indexOf(item.instrument), item.rate ?? 0, item.count], rate: item.rate, itemStyle: { color: item.rate === null ? '#edf0ed' : item.rate >= 40 ? '#a83b43' : item.rate >= 20 ? '#d99079' : item.rate >= 1 ? '#ebc9b9' : '#dce9e2' }, label: { color: item.rate !== null && item.rate >= 40 ? '#fff' : '#263331' } })), label: { show: true, formatter: (item: { data: { rate: number | null } }) => item.data.rate === null ? '—' : `${item.data.rate}%`, color: '#263331', fontSize: 12 }, itemStyle: { borderColor: '#fff', borderWidth: 3 } }],
  }} />
}

function DurationChart({ data }: { data: Analytics }) {
  const navigate = useNavigate()
  if (!data.scatter.length) return <NoData text="暂无参数点数与耗时数据" />
  return <Chart height={155} onClick={item => item.taskId && navigate(`/workbench/records/${item.taskId}`)} option={{
    grid: { top: 10, left: 57, right: 16, bottom: 40 },
    tooltip: { formatter: (item: { data: { value: number[]; filename: string; outcome: AnalyticsOutcome } }) => `${item.data.filename}<br/>${labels[item.data.outcome]} · ${item.data.value[0]} 个测量点 · ${item.data.value[1]} 秒` },
    xAxis: { type: 'value', name: '测量点数', nameLocation: 'middle', nameGap: 29, minInterval: 1, splitLine: { lineStyle: { color: '#edf0ed' } } },
    yAxis: { type: 'value', name: '耗时（秒）', nameLocation: 'middle', nameGap: 42, splitLine: { lineStyle: { color: '#edf0ed' } } },
    series: [{ type: 'scatter', symbolSize: 10, data: data.scatter.map(item => ({ value: [item.points, item.seconds], taskId: item.task_id, filename: item.filename, outcome: item.outcome, itemStyle: { color: colors[item.outcome] } })) }],
  }} />
}

export default function OverviewPage() {
  const [range, setRange] = useState<[Dayjs, Dayjs]>([dayjs().subtract(29, 'day'), dayjs()])
  const [instrument, setInstrument] = useState('')
  const start = range[0].format('YYYY-MM-DD')
  const end = range[1].format('YYYY-MM-DD')
  const { data, error, isLoading, refetch } = useQuery({ queryKey: ['analytics', start, end, instrument], queryFn: () => api.analytics(start, end, instrument), refetchInterval: 30000 })
  const { data: knowledge } = useQuery({ queryKey: ['knowledge-status'], queryFn: api.knowledgeStatus })
  const metrics = [
    { label: '已核验', value: data?.total || 0, tone: 'neutral', note: '选定范围内' },
    { label: '通过', value: data?.outcomes.PASS || 0, tone: 'green', note: '五项均明确通过' },
    { label: '需复核', value: data?.outcomes.REVIEW || 0, tone: 'amber', note: '存在待人工判定项' },
    { label: '不通过', value: data?.outcomes.FAIL || 0, tone: 'red', note: '存在明确不符合项' },
    { label: '系统异常', value: data?.outcomes.ERROR || 0, tone: 'violet', note: '任务或规则执行异常' },
  ]
  const heading = <div className="page-heading analytics-heading compact-heading"><div className="heading-inline"><h1>数据总览</h1><p>核验数据可视化分析</p></div>
    <div className="analytics-filters"><DatePicker.RangePicker value={range} allowClear={false} onChange={value => { if (value?.[0] && value?.[1]) setRange([value[0], value[1]]) }} /><Select value={instrument} onChange={setInstrument} aria-label="仪器类别" options={[{ label: '全部仪器', value: '' }, ...(data?.instruments || []).map(value => ({ label: value, value }))]} /></div></div>
  if (error && !data) return <div className="page analytics-page analytics-error">{heading}<Alert type="error" showIcon message="数据总览暂时无法加载" description={(error as Error).message.includes('Not Found') ? '当前运行的后端尚未提供分析接口。请停止并重新启动后端，再点击重试。' : (error as Error).message} action={<Button size="small" onClick={() => void refetch()}>重试</Button>} /></div>
  return <div className="page analytics-page">
    {heading}
    {isLoading && !data ? <Skeleton active /> : <>
      <div className="metric-grid analytics-metrics">{metrics.map(item => <div className={`metric-card ${item.tone}`} key={item.label}><span className="metric-label">{item.label}</span><strong>{item.value}</strong><small>{item.note}</small></div>)}</div>
      <div className="analytics-main-grid"><section className="panel portrait-panel"><PanelTitle title="需关注证书画像" note={`需复核、不通过及系统异常共 ${(data?.outcomes.REVIEW || 0) + (data?.outcomes.FAIL || 0) + (data?.outcomes.ERROR || 0)} 份证书；每份仅计一次`} />{data && <RiskChart data={data} />}</section><section className="panel"><PanelTitle title="核验变化" note="每日核验量与需复核比例" />{data && <TrendChart data={data} />}</section></div>
      <div className="analytics-secondary-grid"><section className="panel"><PanelTitle title="仪器类别 × 核验项" note="需复核、不通过和异常占已归类检查项的比例" />{data && <Heatmap data={data} />}</section><section className="panel"><PanelTitle title="参数点数与耗时" note="每个点代表一份证书；点击查看详情" />{data && <DurationChart data={data} />}</section><section className="panel knowledge-summary"><PanelTitle title="依据库状态" note="显示存储文件与版本信息" /><div className="knowledge-status-list">{knowledge?.map(item => <div className="knowledge-status-row" key={item.type}><span>{item.label}</span><strong className={item.available ? 'available' : 'unavailable'}>{item.available ? '已检测到存储' : '未检测到'}</strong><small>{item.version || '版本未记录'}</small></div>)}{!knowledge && <NoData text="依据库状态暂不可用" />}</div><div className="knowledge-summary-foot"><Link to="/workbench/knowledge">进入知识库 <ArrowRightOutlined /></Link></div></section></div>
      <div className="analytics-footnote">统计口径：按证书任务计数，排除进行中、已取消及接口测试任务；画像按主要问题归类。日期按北京时间计算。{Boolean(data?.outcomes.UNKNOWN) && ` 另有 ${data?.outcomes.UNKNOWN} 份结果待归类。`}</div>
    </>}
  </div>
}
