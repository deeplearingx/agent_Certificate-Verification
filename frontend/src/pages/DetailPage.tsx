import { Alert, Button, Empty, Progress, Skeleton, Tabs } from 'antd'
import { ArrowLeftOutlined, DownloadOutlined } from '@ant-design/icons'
import { useQuery } from '@tanstack/react-query'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { Link, useParams } from 'react-router'
import { api, formatDate } from '../api'
import TaskState from '../components/TaskState'
import PdfPreview from '../components/PdfPreview'
import { outcomes, verificationChecks } from '../verification'

export default function DetailPage() {
  const { id = '' } = useParams()
  const { data: task, error, isLoading } = useQuery({ queryKey: ['task', id], queryFn: () => api.task(id), refetchInterval: query => ['pending', 'running', 'cancelling'].includes(query.state.data?.status || '') ? 2500 : false })
  const { data: report } = useQuery({ queryKey: ['report', id], queryFn: () => api.report(id), enabled: task?.status === 'completed' || task?.status === 'cancelled' })
  const { data: checks, error: checksError, isLoading: checksLoading } = useQuery({ queryKey: ['checks', id], queryFn: () => api.checks(id), enabled: task?.status === 'completed' || task?.status === 'cancelled' })
  const checksWithOutput = verificationChecks.filter(check => checks?.[check.key]?.trim()).length
  function checkOutcome(key: string) {
    return outcomes[task?.check_outcomes?.[key] ?? 'UNKNOWN'] ?? outcomes.UNKNOWN
  }
  function overallOutcome() {
    return outcomes[task?.outcome ?? 'UNKNOWN'] ?? outcomes.UNKNOWN
  }
  function downloadReport() {
    if (!report?.report) return
    const url = URL.createObjectURL(new Blob([report.report], { type: 'text/markdown;charset=utf-8' }))
    const link = document.createElement('a'); link.href = url; link.download = `Report_${task?.filename.replace(/\.pdf$/i, '') || id}.md`; link.click(); URL.revokeObjectURL(url)
  }
  return <div className="page detail-page">
    {isLoading ? <Skeleton active /> : error || !task ? <Alert type="error" showIcon message={(error as Error)?.message || '记录不存在'} /> : <>
      <div className="detail-heading"><div><h1>{task.certificate_no || task.filename}</h1><div className="detail-meta"><TaskState status={task.status} /><span className="record-outcome" style={{ color: overallOutcome().color, background: overallOutcome().color + '14' }}>核验结论：{overallOutcome().label}</span><span>提交于 {formatDate(task.created_at)}</span><span>任务编号 {task.task_id}</span></div></div><div className="detail-actions"><Link className="back-link" to="/workbench/records"><ArrowLeftOutlined /> 返回证书记录</Link><Button href={`/api/v1/tasks/${id}/pdf`} target="_blank">打开原 PDF</Button><Button type="primary" icon={<DownloadOutlined />} disabled={!report} onClick={downloadReport}>下载报告</Button></div></div>
      {task.status === 'failed' && <Alert type="error" showIcon message="核验任务执行失败" description={task.errors.join('；') || '请查看执行日志'} className="space-bottom" />}
      {['pending', 'running', 'cancelling'].includes(task.status) && <section className="panel progress-panel"><div><strong>正在处理证书</strong><p>{task.current_step || '等待开始'}</p></div><Progress percent={task.progress} status="active" /></section>}
      <div className="detail-grid">
        <PdfPreview key={id} taskId={id} filename={task.filename} />
        <section className="panel check-panel">
          <div className="section-title"><div><h2>五项核验结果</h2><p>选择核验项，与证书原文对照。</p></div>{checks && <span className="check-coverage">已有输出 {checksWithOutput} / {verificationChecks.length} 项</span>}</div>
          {checksLoading ? <div className="check-evidence"><Skeleton active paragraph={{ rows: 2 }} /></div>
            : checksError ? <div className="check-evidence"><Alert type="error" showIcon message="核验结果加载失败" description={checksError.message} /></div>
            : <Tabs className="check-evidence" key={id} items={verificationChecks.map(check => {
              const output = checks?.[check.key]?.trim()
              const outcome = checkOutcome(check.key)
              return {
                key: check.key,
                label: <span className="check-tab-label"><i style={{ background: outcome.color }} />{check.short}<em className="check-tab-outcome" style={{ color: outcome.color }}>{outcome.label}</em></span>,
                children: <div className="check-evidence-body">
                  <h3>{check.label}<span className="record-outcome" style={{ color: outcome.color, background: outcome.color + '14' }}>{outcome.label}</span></h3>
                  {output ? <div className="markdown-body"><ReactMarkdown remarkPlugins={[remarkGfm]}>{output}</ReactMarkdown></div> : <Empty description="该项暂无独立结果" />}
                </div>,
              }
            })} />}
        </section>
      </div>
    </>}
  </div>
}
