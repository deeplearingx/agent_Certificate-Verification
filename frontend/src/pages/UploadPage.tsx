import { useState } from 'react'
import { Alert, Button, Empty, Input, InputNumber, Progress, Steps, Table, Upload, message } from 'antd'
import { InboxOutlined, PlayCircleOutlined } from '@ant-design/icons'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Link } from 'react-router'
import { api, type Task, type VerificationSettings } from '../api'
import TaskState from '../components/TaskState'
import './upload.css'

const checks = [
  { title: '信息完整性', description: '检查证书必备信息是否齐全、规范' },
  { title: '环境条件', description: '核验校准时的环境条件是否符合要求' },
  { title: '校准地点', description: '核对校准地点及机构信息是否合规' },
  { title: '校准周期', description: '检查校准周期是否在有效期内' },
  { title: '参数与不确定度', description: '核对校准参数及测量不确定度' },
]

const stages = ['解析证书', '信息完整性', '环境条件', '校准地点', '校准周期', '参数与不确定度', '生成报告']

function stageIndex(progress: number) {
  if (progress >= 100) return 6
  if (progress >= 90) return 5
  if (progress >= 70) return 4
  if (progress >= 65) return 3
  if (progress >= 50) return 2
  if (progress >= 30) return 1
  return 0
}

function currentStep(task: Task) {
  if (task.status === 'pending') return '等待开始'
  if (task.status === 'cancelling') return '正在取消'
  return stages[stageIndex(task.progress)]
}

export default function UploadPage() {
  const [files, setFiles] = useState<File[]>([])
  const [submitting, setSubmitting] = useState(false)
  const [settingsDraft, setSettingsDraft] = useState<Partial<VerificationSettings>>({})
  const [selectedTaskId, setSelectedTaskId] = useState<string | null>(null)
  const [showLogs, setShowLogs] = useState(false)
  const queryClient = useQueryClient()
  const { data, error } = useQuery({ queryKey: ['active-tasks'], queryFn: api.activeTasks, refetchInterval: query => query.state.data?.items.length ? 2500 : 10000 })
  const { data: defaults, error: settingsError } = useQuery({ queryKey: ['verification-settings'], queryFn: api.verificationSettings })
  const settings: VerificationSettings | null = defaults ? { ...defaults, ...settingsDraft } : null
  const activeTasks = data?.items || []
  const selectedTask = activeTasks.find(item => item.task_id === selectedTaskId) || activeTasks[0]

  async function submit() {
    if (!settings) return
    if (!settings.model.trim() || settings.temperature < 0 || settings.temperature > 2 || settings.max_tokens < 1 || settings.topk < 1 || settings.topk > 100) {
      message.error('请检查本次核验设置')
      return
    }
    setSubmitting(true)
    let successes = 0
    for (const file of files) {
      try { await api.create(file, settings); successes++ } catch (cause) { message.error(`${file.name}：${(cause as Error).message}`) }
    }
    setFiles([])
    setSubmitting(false)
    queryClient.invalidateQueries({ queryKey: ['active-tasks'] })
    queryClient.invalidateQueries({ queryKey: ['tasks'] })
    queryClient.invalidateQueries({ queryKey: ['analytics'] })
    if (successes) message.success(`已提交 ${successes} 份证书`)
  }

  return <div className="page task-upload-page">
    <div className="page-heading compact-heading"><div className="heading-inline"><h1>任务上传</h1><p>上传 PDF 证书，按本次设置执行五项核验</p></div></div>
    <div className="upload-grid task-upload-grid">
      <section className="panel upload-panel"><div className="section-title"><div><h2>上传 PDF 证书</h2><p>可一次选择多份文件，系统将逐份提交</p></div></div>
        <Upload.Dragger multiple accept=".pdf,application/pdf" fileList={files.map((file, index) => ({ uid: `${index}-${file.name}`, name: file.name, status: 'done' as const }))} beforeUpload={file => { if (file.type !== 'application/pdf' && !file.name.toLowerCase().endsWith('.pdf')) { message.error('仅支持 PDF 文件'); return Upload.LIST_IGNORE } setFiles(current => [...current, file]); return false }} onRemove={file => { const index = Number(file.uid.split('-')[0]); setFiles(current => current.filter((_, itemIndex) => itemIndex !== index)); return true }} disabled={submitting}>
          <p className="ant-upload-drag-icon"><InboxOutlined /></p><p className="ant-upload-text">点击选择或拖拽 PDF 文件到这里</p><p className="ant-upload-hint">上传前请确认文件内容和名称正确</p>
        </Upload.Dragger>
        <Button type="primary" size="large" icon={<PlayCircleOutlined />} className="submit-button" disabled={!files.length || !settings} loading={submitting} onClick={submit}>开始核验{files.length ? ` ${files.length} 份证书` : ''}</Button>
        {settingsError && <Alert className="upload-settings-error" type="error" showIcon message="核验设置加载失败，请确认后端已更新并重启" />}
      </section>

      <section className="panel verification-panel"><div className="section-title"><div><h2>本次核验</h2><p>以下设置将用于本次提交的全部证书</p></div></div>
        <ol className="verification-checks">{checks.map((check, index) => <li key={check.title}><span className="verification-number">{index + 1}</span><div><strong>{check.title}</strong><small>{check.description}</small></div></li>)}</ol>
        <div className="verification-settings"><div className="verification-settings-title"><strong>核验设置</strong><span>修改后仅对新提交的任务生效</span></div>
          <div className="verification-fields">
            <label>核验模型<Input value={settings?.model || ''} disabled={!defaults || submitting} onChange={event => setSettingsDraft(current => ({ ...current, model: event.target.value }))} placeholder="使用服务端模型" /></label>
            <label>检索 Top K<InputNumber value={settings?.topk} disabled={!defaults || submitting} onChange={value => setSettingsDraft(current => ({ ...current, topk: value ?? undefined }))} min={1} max={100} precision={0} controls className="setting-number" /></label>
            <label>生成温度<InputNumber value={settings?.temperature} disabled={!defaults || submitting} onChange={value => setSettingsDraft(current => ({ ...current, temperature: value ?? undefined }))} min={0} max={2} step={0.1} precision={2} controls className="setting-number" /></label>
            <label>最大输出 Token<InputNumber value={settings?.max_tokens} disabled={!defaults || submitting} onChange={value => setSettingsDraft(current => ({ ...current, max_tokens: value ?? undefined }))} min={1} max={32768} precision={0} controls className="setting-number" /></label>
          </div>
          <p>模型、温度和输出长度用于核验中的模型调用；Top K 控制知识库检索数量。</p>
        </div>
        <Alert type="info" showIcon message="任务执行成功表示报告已生成，不等于证书通过。" />
      </section>
    </div>

    <section className="panel executing-panel"><div className="section-title"><div><h2>执行中的任务{data ? `（${data.total}）` : ''}</h2><p>等待中与执行中的任务自动更新</p></div><div className="executing-actions">{selectedTask && <Button size="small" onClick={() => setShowLogs(value => !value)}>{showLogs ? '收起执行日志' : '查看执行日志'}</Button>}<Link to="/workbench/records">全部记录 →</Link></div></div>
      {error && <Alert type="error" showIcon message={(error as Error).message} className="space-bottom" />}
      {activeTasks.length ? <Table<Task> rowKey="task_id" dataSource={activeTasks} pagination={false} rowClassName={task => task.task_id === selectedTask?.task_id ? 'selected-execution' : ''} onRow={task => ({ onClick: () => { setSelectedTaskId(task.task_id); setShowLogs(false) } })} columns={[{ title: '文件', dataIndex: 'filename', render: name => <span className="file-link">{name}</span> }, { title: '状态', dataIndex: 'status', render: status => <TaskState status={status} /> }, { title: '进度', dataIndex: 'progress', render: value => <div className="execution-progress"><Progress percent={value} size="small" showInfo={false} /><span>{value}%</span></div> }, { title: '当前步骤', render: (_, task) => currentStep(task), responsive: ['md'] }, { title: '操作', render: (_, task) => <span className="task-actions"><Link to={`/workbench/records/${task.task_id}`} onClick={event => event.stopPropagation()}>查看详情</Link>{['pending', 'running'].includes(task.status) && <Button type="link" size="small" onClick={async event => { event.stopPropagation(); try { await api.cancel(task.task_id); queryClient.invalidateQueries({ queryKey: ['active-tasks'] }) } catch (cause) { message.error((cause as Error).message) } }}>取消</Button>}</span> }]} /> : <Empty description="当前没有执行中的任务" />}
      {selectedTask && <div className="execution-detail"><div className="execution-detail-heading"><strong>当前文件：{selectedTask.filename}</strong><span>整体进度 {selectedTask.progress}%</span></div><Steps size="small" current={stageIndex(selectedTask.progress)} status={selectedTask.status === 'cancelling' ? 'error' : 'process'} items={stages.map(title => ({ title }))} />{showLogs && <div className="execution-log">{selectedTask.logs.length ? selectedTask.logs.slice(-20).map((line, index) => <div key={index}>{line}</div>) : '暂无执行日志'}</div>}</div>}
    </section>
  </div>
}
