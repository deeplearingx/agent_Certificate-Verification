import { useRef, useState } from 'react'
import { Alert, Button, Collapse, Empty, Input, Progress, Select, Skeleton, Tabs, message } from 'antd'
import { ArrowLeftOutlined, DownloadOutlined } from '@ant-design/icons'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { Document, Page, pdfjs } from 'react-pdf'
import { Link, useParams } from 'react-router'
import { api, formatDate } from '../api'
import TaskState from '../components/TaskState'
import 'react-pdf/dist/Page/TextLayer.css'
import 'react-pdf/dist/Page/AnnotationLayer.css'

pdfjs.GlobalWorkerOptions.workerSrc = new URL('pdfjs-dist/build/pdf.worker.min.mjs', import.meta.url).toString()
const reviewLabels: Record<string, string> = { confirmed: '确认结论', rejected: '驳回结论', needs_followup: '待补充资料' }
const checkLabels: Record<string, string> = { integrity: '信息完整性', environment: '环境条件', location: '校准地点', cycle: '校准周期', parameter: '参数与不确定度' }

export default function DetailPage() {
  const { id = '' } = useParams()
  const queryClient = useQueryClient()
  const [page, setPage] = useState(1)
  const [numPages, setNumPages] = useState(0)
  const [reviewStatus, setReviewStatus] = useState('needs_followup')
  const [note, setNote] = useState('')
  const [reviewer, setReviewer] = useState('')
  const [saving, setSaving] = useState(false)
  const [pdfWidth, setPdfWidth] = useState(500)
  const observer = useRef<ResizeObserver | null>(null)
  const setPdfContainer = (element: HTMLDivElement | null) => {
    observer.current?.disconnect()
    if (element) { observer.current = new ResizeObserver(entries => setPdfWidth(Math.min(entries[0].contentRect.width - 24, 720))); observer.current.observe(element) }
  }
  const { data: task, error, isLoading } = useQuery({ queryKey: ['task', id], queryFn: () => api.task(id), refetchInterval: query => ['pending', 'running', 'cancelling'].includes(query.state.data?.status || '') ? 2500 : false })
  const { data: report, error: reportError } = useQuery({ queryKey: ['report', id], queryFn: () => api.report(id), enabled: task?.status === 'completed' || task?.status === 'cancelled' })
  const { data: checks } = useQuery({ queryKey: ['checks', id], queryFn: () => api.checks(id), enabled: task?.status === 'completed' || task?.status === 'cancelled' })
  const { data: reviews } = useQuery({ queryKey: ['reviews', id], queryFn: () => api.reviews(id), enabled: Boolean(task) })
  async function saveReview() {
    if (!note.trim()) { message.warning('请填写处理理由'); return }
    if (!reviewer.trim()) { message.warning('请填写处理人'); return }
    setSaving(true)
    try { await api.review(id, reviewStatus, note.trim(), reviewer.trim()); message.success('复核记录已保存'); setNote(''); queryClient.invalidateQueries({ queryKey: ['task', id] }); queryClient.invalidateQueries({ queryKey: ['reviews', id] }); queryClient.invalidateQueries({ queryKey: ['records'] }) }
    catch (cause) { message.error((cause as Error).message) }
    finally { setSaving(false) }
  }
  function downloadReport() {
    if (!report?.report) return
    const url = URL.createObjectURL(new Blob([report.report], { type: 'text/markdown;charset=utf-8' }))
    const link = document.createElement('a'); link.href = url; link.download = `Report_${task?.filename.replace(/\.pdf$/i, '') || id}.md`; link.click(); URL.revokeObjectURL(url)
  }
  return <div className="page detail-page">
    <Link className="back-link" to="/workbench/records"><ArrowLeftOutlined /> 返回证书记录</Link>
    {isLoading ? <Skeleton active /> : error || !task ? <Alert type="error" showIcon message={(error as Error)?.message || '记录不存在'} /> : <>
      <div className="detail-heading"><div><span className="eyebrow">CERTIFICATE RECORD · {task.task_id.slice(0, 8)}</span><h1>{task.filename}</h1><div className="detail-meta"><TaskState status={task.status} /><span>提交于 {formatDate(task.created_at)}</span><span>任务编号 {task.task_id}</span></div></div><div className="detail-actions"><Button href={`/api/v1/tasks/${id}/pdf`} target="_blank">打开原 PDF</Button><Button type="primary" icon={<DownloadOutlined />} disabled={!report} onClick={downloadReport}>下载报告</Button></div></div>
      {task.status === 'failed' && <Alert type="error" showIcon message="核验任务执行失败" description={task.errors.join('；') || '请查看执行日志'} className="space-bottom" />}
      {['pending', 'running', 'cancelling'].includes(task.status) && <section className="panel progress-panel"><div><strong>正在处理证书</strong><p>{task.current_step || '等待开始'}</p></div><Progress percent={task.progress} status="active" /></section>}
      <div className="detail-grid">
        <section className="panel pdf-panel"><div className="section-title"><div><h2>证书原文</h2><p>按页浏览上传的 PDF</p></div></div><div className="pdf-tools"><Button disabled={page <= 1} onClick={() => setPage(v => v - 1)}>上一页</Button><span>第 {page} / {numPages || '—'} 页</span><Button disabled={page >= numPages} onClick={() => setPage(v => v + 1)}>下一页</Button></div><div className="pdf-view" ref={setPdfContainer}><Document file={`/api/v1/tasks/${id}/pdf`} loading={<Skeleton active />} error={<Alert type="error" message="PDF 加载失败，请尝试在新窗口打开" />} onLoadSuccess={({ numPages: count }) => setNumPages(count)}><Page pageNumber={page} width={pdfWidth} /></Document></div></section>
        <div className="detail-right">
          <section className="panel check-panel"><div className="section-title"><div><h2>五项核验结果</h2><p>按流程查看各项原始输出；具体结论以内容和完整报告为准</p></div></div><Collapse ghost items={Object.entries(checkLabels).map(([key, label]) => ({ key, label, children: checks?.[key] ? <div className="markdown-body"><ReactMarkdown remarkPlugins={[remarkGfm]}>{checks[key]}</ReactMarkdown></div> : <Empty description="该项暂无独立结果" /> }))} /></section>
          <section className="panel report-panel"><div className="section-title"><div><h2>核验报告</h2><p>机器生成的原始报告；请核对证书原文与依据</p></div></div>{reportError && <Alert type="error" message={(reportError as Error).message} />}{report?.report ? <Tabs items={[{ key: 'preview', label: '阅读报告', children: <div className="markdown-body"><ReactMarkdown remarkPlugins={[remarkGfm]}>{report.report}</ReactMarkdown></div> }, { key: 'raw', label: '原始文本', children: <pre className="raw-report">{report.report}</pre> }]} /> : <Empty description={task.status === 'completed' ? '报告暂不可用' : '报告将在核验完成后显示'} />}</section>
          <section className="panel review-panel"><div className="section-title"><div><h2>人工处理</h2><p>记录对机器结论的处理意见</p></div></div>{task.review_status && <Alert type="info" showIcon className="space-bottom" message={`${reviewLabels[task.review_status] || task.review_status} · ${task.reviewed_at ? formatDate(task.reviewed_at) : ''}`} description={task.review_note} />}
            <div className="review-form"><Input value={reviewer} onChange={event => setReviewer(event.target.value)} maxLength={80} placeholder="处理人姓名" disabled={task.status !== 'completed'} /><Select value={reviewStatus} onChange={setReviewStatus} options={Object.entries(reviewLabels).map(([value, label]) => ({ value, label }))} disabled={task.status !== 'completed'} /><Input.TextArea value={note} onChange={event => setNote(event.target.value)} rows={3} maxLength={1000} showCount placeholder="填写判定依据、待补资料或处理理由" disabled={task.status !== 'completed'} /><Button type="primary" onClick={saveReview} loading={saving} disabled={task.status !== 'completed'}>保存处理记录</Button></div>
            {Boolean(reviews?.length) && <div className="review-history"><strong>处理历史</strong>{reviews?.map((item, index) => <div className="review-event" key={`${item.created_at}-${index}`}><span>{reviewLabels[item.status] || item.status} · {item.reviewer} · {formatDate(item.created_at)}</span><p>{item.note}</p></div>)}</div>}
          </section>
          <section className="panel log-panel"><div className="section-title"><div><h2>执行信息</h2><p>任务步骤、警告与错误</p></div></div><Tabs items={[{ key: 'logs', label: `日志 ${task.logs.length}`, children: <div className="log-list">{task.logs.length ? task.logs.map((item, index) => <p key={index}>{item}</p>) : <Empty description="暂无日志" />}</div> }, { key: 'warnings', label: `警告 ${task.warnings.length}`, children: <div className="log-list">{task.warnings.length ? task.warnings.map((item, index) => <p key={index}>{item}</p>) : <Empty description="暂无警告" />}</div> }, { key: 'errors', label: `错误 ${task.errors.length}`, children: <div className="log-list">{task.errors.length ? task.errors.map((item, index) => <p key={index}>{item}</p>) : <Empty description="暂无错误" />}</div> }]} /></section>
        </div>
      </div>
    </>}
  </div>
}
