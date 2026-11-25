import { useState } from 'react'
import { Alert, Button, DatePicker, Select, Skeleton, Tooltip } from 'antd'
import { ArrowRightOutlined, FileSearchOutlined, RightOutlined, UploadOutlined } from '@ant-design/icons'
import { useQuery } from '@tanstack/react-query'
import ReactEChartsCore from 'echarts-for-react/lib/core'
import * as echarts from 'echarts/core'
import { BarChart, ScatterChart } from 'echarts/charts'
import { GridComponent, TooltipComponent } from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'
import dayjs, { type Dayjs } from 'dayjs'
import { Link, useNavigate } from 'react-router'
import { api, formatDate, type Analytics, type AnalyticsOutcome } from '../api'
import { formatNumber, formatPercent, outcomeKeys, outcomes, verificationChecks } from '../verification'
import './overview.css'

echarts.use([BarChart, ScatterChart, GridComponent, TooltipComponent, CanvasRenderer])

const attentionOutcomes = ['REVIEW', 'FAIL', 'ERROR'] as const
const chartAxisStyle = {
  nameLocation: 'middle' as const,
  nameTextStyle: { color: '#334b5d', fontSize: 12 },
  axisLine: { show: true, lineStyle: { color: '#758695' } },
  axisTick: { show: true, length: 4 },
  axisLabel: { color: '#526575', hideOverlap: true },
}
const heatBands = [
  { key: 'missing', label: '未归类' },
  { key: 'clear', label: '0%' },
  { key: 'low', label: '＞0%–＜20%' },
  { key: 'medium', label: '20%–＜40%' },
  { key: 'high', label: '≥40%' },
] as const

function PanelTitle({ title }: { title: string }) {
  return <div className="section-title"><h2>{title}</h2></div>
}

function NoData({ text, detail }: { text: string; detail?: string }) {
  return <div className="analysis-empty"><FileSearchOutlined aria-hidden="true" /><strong>{text}</strong>{detail && <p>{detail}</p>}</div>
}

function Status({ status }: { status: AnalyticsOutcome }) {
  return <span className="analysis-status"><i style={{ background: outcomes[status].color }} />{outcomes[status].label}</span>
}

function OutcomeLegend() {
  return <div className="analysis-legend footer-legend">{outcomeKeys.map(status => <Status key={status} status={status} />)}</div>
}

function VerdictSummary({ data }: { data: Analytics }) {
  return <section className="verdict-summary" aria-labelledby="verdict-title">
    <div className="verdict-total">
      <h2 id="verdict-title">核验结论分布</h2>
      <div><strong>{formatNumber(data.total)}</strong><span>次任务</span></div>
    </div>
    <div className="verdict-distribution">
      <div className="verdict-scale" aria-hidden="true">
        <div className="verdict-ticks"><span>0%</span><span>25%</span><span>50%</span><span>75%</span><span>100%</span></div>
        <div className="verdict-track">
          {outcomeKeys.map(status => data.outcomes[status] > 0 && <span key={status}
            style={{ flexGrow: data.outcomes[status], flexBasis: 0, background: outcomes[status].color }}
          />)}
        </div>
      </div>
      <ul className="verdict-legend" aria-label="各核验结论的任务数和占比">
        {outcomeKeys.map(status => <li key={status}>
          <span><i style={{ background: outcomes[status].color }} />{outcomes[status].label}</span>
          <div><strong>{formatNumber(data.outcomes[status])}</strong><small>{data.total ? formatPercent(data.outcomes[status] / data.total) : '—'}</small></div>
        </li>)}
      </ul>
    </div>
  </section>
}

function CheckProfile({ data }: { data: Analytics }) {
  return <div className="check-profile">
    <div className="check-profile-row check-profile-scale" aria-hidden="true">
      <span>核验项</span>
      <div className="check-profile-ticks"><span>0%</span><span>50%</span><span>100%</span></div>
      <small>需关注 / 总数</small>
    </div>
    {verificationChecks.map(({ key, label }) => {
      const counts = data.check_counts[key]
      const total = outcomeKeys.reduce((sum, status) => sum + (counts?.[status] ?? 0), 0)
      const flagged = attentionOutcomes.reduce((sum, status) => sum + (counts?.[status] ?? 0), 0)
      const summary = outcomeKeys.map(status => outcomes[status].label + ' ' + formatNumber(counts?.[status] ?? 0) + ' 次').join('，')
      return <Tooltip key={key} title={summary} trigger={['hover', 'focus']}><div className="check-profile-row" tabIndex={0} aria-label={label + '，' + summary}>
        <span>{label}</span>
        <div className="check-profile-track" aria-hidden="true">
          {outcomeKeys.map(status => Boolean(counts?.[status]) && <i key={status} style={{ flexGrow: counts[status], background: outcomes[status].color }} />)}
        </div>
        <small aria-hidden="true"><strong>{formatNumber(flagged)}</strong> / {formatNumber(total)}</small>
      </div></Tooltip>
    })}
  </div>
}

function AttentionQueue({ data }: { data: Analytics }) {
  const [filter, setFilter] = useState<AnalyticsOutcome>()
  const visible = data.attention.filter(item => !filter || item.outcome === filter)
  return <div className="attention-body">
    <div className="attention-controls">
      <Select aria-label="记录结论" allowClear placeholder="全部关注结论" value={filter} onChange={setFilter}
        options={[...attentionOutcomes, 'UNKNOWN' as const].map(status => ({ value: status, label: outcomes[status].label }))} />
      <span>最多展示最近 20 条</span>
    </div>
    {visible.length > 0 ? <ul className="attention-list">{visible.map(item => <li key={item.task_id}>
      <Link to={'/workbench/records/' + item.task_id}>
        <span className="attention-file"><strong title={item.certificate_no || item.filename}>{item.certificate_no || item.filename}</strong><small>{item.instrument} · {formatDate(item.created_at)}</small></span>
        <Status status={item.outcome} /><RightOutlined aria-hidden="true" />
      </Link>
    </li>)}</ul> : <NoData text={filter ? '最近记录中没有这个结论' : '当前范围没有需关注证书'} />}
  </div>
}

function TrendChart({ data }: { data: Analytics }) {
  const isEmpty = data.total === 0
  return <div className="analysis-chart">
    <div className="chart-fill"><ReactEChartsCore echarts={echarts} style={{ width: '100%', height: '100%' }} notMerge option={{
      animation: false,
      grid: { top: 14, left: 68, right: 18, bottom: 48 },
      tooltip: { show: !isEmpty, trigger: 'axis', confine: true, axisPointer: { type: 'shadow' }, valueFormatter: (value: number) => formatNumber(value) + ' 次' },
      xAxis: {
        ...chartAxisStyle, type: 'category', name: '提交日期', nameGap: 30,
        data: data.daily.map(item => item.date),
        axisTick: { ...chartAxisStyle.axisTick, alignWithLabel: true },
        axisLabel: { ...chartAxisStyle.axisLabel, formatter: (date: string) => date.slice(5) },
      },
      yAxis: {
        ...chartAxisStyle, type: 'value', name: '核验任务数（次）', nameGap: 48,
        min: 0, max: isEmpty ? 1 : undefined, minInterval: 1, splitNumber: 4,
        splitLine: { lineStyle: { color: '#e7edf1', type: 'dashed' } },
      },
      series: outcomeKeys.map(status => ({
        name: outcomes[status].label, type: 'bar', stack: 'tasks', barMaxWidth: 24,
        data: data.daily.map(item => item[status]), itemStyle: { color: outcomes[status].color },
      })),
    }} />{isEmpty && <span className="chart-empty-label">所选日期暂无核验记录</span>}</div>
    <div className="analysis-legend">{outcomeKeys.map(status => <Status key={status} status={status} />)}</div>
  </div>
}

function Heatmap({ data }: { data: Analytics }) {
  const categories = [...new Set(data.matrix.map(item => item.instrument))]
  const cells = new Map(data.matrix.map(item => [item.instrument + ':' + item.check, item]))
  return <div className="matrix-body">
    <div className="matrix-scroll" tabIndex={0} aria-label="仪器类别与核验项热力图">
      <table className="analysis-matrix">
        <thead><tr><th scope="col">仪器类别</th>{verificationChecks.map(check => <th scope="col" key={check.key}>{check.short}</th>)}</tr></thead>
        <tbody>{categories.length === 0 && <tr><td className="matrix-empty-cell" colSpan={verificationChecks.length + 1}>暂无仪器核验数据</td></tr>}
        {categories.map(category => <tr key={category}>
          <th scope="row">{category}</th>
          {verificationChecks.map(check => {
            const item = cells.get(category + ':' + check.key)
            const rate = item?.rate ?? null
            const band = rate === null ? 'missing' : rate === 0 ? 'clear' : rate < 20 ? 'low' : rate < 40 ? 'medium' : 'high'
            return <td key={check.key}><div className={'matrix-cell ' + band}>
              <strong>{rate === null ? '—' : rate + '%'}</strong>
              <small>{formatNumber(item?.count ?? 0)} 次已归类</small>
            </div></td>
          })}
        </tr>)}</tbody>
      </table>
    </div>
    <div className="analysis-legend heat-legend">{heatBands.map(band => <span key={band.key}><i className={band.key} />{band.label}</span>)}</div>
  </div>
}

function DurationChart({ data }: { data: Analytics }) {
  const navigate = useNavigate()
  const isEmpty = data.scatter.length === 0
  return <div className="analysis-chart">
    <div className="chart-fill"><ReactEChartsCore echarts={echarts} style={{ width: '100%', height: '100%' }} notMerge
      onEvents={{ click: (item: { data?: { taskId: string } }) => { if (item.data?.taskId) navigate('/workbench/records/' + item.data.taskId) } }}
      option={{
        animation: false,
        grid: { top: 18, left: 68, right: 22, bottom: 48 },
        tooltip: { show: !isEmpty, confine: true, formatter: (item: { data: { value: number[]; filename: string; outcome: AnalyticsOutcome } }) =>
          echarts.format.encodeHTML(item.data.filename) + '<br/>结论：' + outcomes[item.data.outcome].label
          + '<br/>已识别测量点：' + item.data.value[0] + ' 个<br/>任务耗时：' + item.data.value[1] + ' 秒' },
        xAxis: {
          ...chartAxisStyle, type: 'value', name: '已识别测量点数', nameGap: 30,
          min: 0, max: isEmpty ? 1 : undefined, minInterval: 1, splitLine: { lineStyle: { color: '#e7edf1' } },
        },
        yAxis: {
          ...chartAxisStyle, type: 'value', name: '任务耗时（秒）', nameGap: 48,
          min: 0, max: isEmpty ? 1 : undefined, minInterval: isEmpty ? 1 : undefined,
          splitNumber: 4, splitLine: { lineStyle: { color: '#e7edf1' } },
        },
        series: [{ type: 'scatter', clip: false, symbolSize: 11, cursor: 'pointer',
          data: data.scatter.map(item => ({ value: [item.points, item.seconds], taskId: item.task_id, filename: item.filename, outcome: item.outcome, itemStyle: { color: outcomes[item.outcome].color, borderColor: '#fff', borderWidth: 1 } })),
        }],
      }} />{isEmpty && <span className="chart-empty-label">暂无测量点与耗时数据</span>}</div>
    {!isEmpty && <p className="analysis-caption">点数来自核验报告，0 表示未提取到点位。耗时从任务提交开始计算。</p>}
    <div className="analysis-legend">{outcomeKeys.map(status => <Status key={status} status={status} />)}</div>
  </div>
}

export default function OverviewPage() {
  const [range, setRange] = useState<[Dayjs, Dayjs]>([dayjs().subtract(29, 'day'), dayjs()])
  const [instrument, setInstrument] = useState('')
  const start = range[0].format('YYYY-MM-DD')
  const end = range[1].format('YYYY-MM-DD')
  const { data, error, isLoading, refetch } = useQuery({
    queryKey: ['analytics', start, end, instrument],
    queryFn: () => api.analytics(start, end, instrument),
    refetchInterval: 30000,
  })
  const { data: knowledge, error: knowledgeError, isLoading: knowledgeLoading } = useQuery({ queryKey: ['knowledge-status'], queryFn: api.knowledgeStatus })
  const instruments = [...new Set([...(instrument ? [instrument] : []), ...(data?.instruments ?? [])])]
  const leadingIssues = [...(data?.portrait ?? [])].sort((a, b) => b.count - a.count).slice(0, 3)

  return <div className={'page analytics-page' + (data ? ' has-data' : '')}>
    <header className="analytics-heading">
      <h1>数据总览</h1>
    </header>
    <div className="analytics-filters">
      <span className="analytics-filter-label">统计范围</span>
      <DatePicker.RangePicker value={range} format="YYYY-MM-DD" allowClear={false}
        onChange={value => { if (value?.[0] && value[1]) setRange([value[0], value[1]]) }} />
      <Select value={instrument} onChange={setInstrument} aria-label="仪器类别" options={[
        { label: '全部仪器', value: '' }, ...instruments.map(value => ({ label: value, value })),
      ]} />
      <span className="analytics-timezone">按提交日期</span>
      <Link className="analytics-upload" to="/workbench/upload"><UploadOutlined /> 上传证书</Link>
    </div>
    {error && <Alert type={data ? 'warning' : 'error'} showIcon
      message={data ? '刷新失败，当前显示上次加载的数据' : '数据总览暂时无法加载'}
      description={data ? undefined : error.message}
      action={<Button size="small" onClick={() => void refetch()}>重试</Button>} />}
    {isLoading && <Skeleton active />}
    {data && <>
      <VerdictSummary data={data} />
      <div className="analytics-grid analysis-triage">
        <section className="panel legend-bottom">
          <PanelTitle title="分项核验统计" />
          <CheckProfile data={data} />
          {leadingIssues.length > 0 && <div className="leading-issues"><h3>最常见的主要问题</h3><ul>{leadingIssues.map(issue => <li key={issue.key}>
            <i style={{ background: outcomes[issue.status].color }} />{issue.label}<strong>{formatNumber(issue.count)} 次</strong>
          </li>)}</ul></div>}
          <OutcomeLegend />
        </section>
        <section className="panel">
          <PanelTitle title="需关注证书" />
          <AttentionQueue data={data} />
        </section>
      </div>
      <div className="analytics-grid analysis-diagnostics">
        <section className="panel legend-bottom">
          <PanelTitle title="各类仪器问题率" />
          <Heatmap data={data} />
        </section>
        <section className="panel legend-bottom">
          <PanelTitle title="每日核验量" />
          <TrendChart data={data} />
        </section>
      </div>
      <section className="panel analysis-duration-panel legend-bottom">
        <PanelTitle title="测量点数与耗时" />
        <DurationChart data={data} />
      </section>
    </>}
    <section className="panel knowledge-summary">
      <div className="section-title"><h2>知识库状态</h2><Link to="/workbench/knowledge">进入知识库 <ArrowRightOutlined /></Link></div>
      {knowledgeLoading && <div className="knowledge-status-list"><Skeleton active paragraph={{ rows: 1 }} /></div>}
      {knowledgeError && <NoData text="依据库状态加载失败" />}
      {knowledge && !knowledgeError && (knowledge.length > 0 ? <ul className="knowledge-status-list">{knowledge.map(item => <li className="knowledge-status-row" key={item.type}>
        <strong>{item.label}</strong>
        <span className={item.usable ? 'available' : 'unavailable'}>{!item.available ? '未检测到存储' : item.usable ? '条目可读取' : item.count === 0 ? '暂无条目' : '存储待检查'}</span>
        <small>版本 {item.version || '未记录'} · {item.count === null ? '条目数未知' : formatNumber(item.count) + ' 条'}</small>
      </li>)}</ul> : <NoData text="暂无依据库信息" />)}
    </section>
  </div>
}
