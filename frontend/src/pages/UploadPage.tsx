import { useEffect, useState } from 'react'
import { Alert, Button, Empty, Input, Progress, Select, Steps, Table, Upload, message } from 'antd'
import { InboxOutlined, PlayCircleOutlined } from '@ant-design/icons'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Link } from 'react-router'
import { api, type ModelProvider, type Task } from '../api'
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
  const [providerDraft, setProviderDraft] = useState<ModelProvider | null>(null)
  const [modelDraft, setModelDraft] = useState<string | null>(null)
  const [apiKey, setApiKey] = useState('')
  const [apiBaseDraft, setApiBaseDraft] = useState<string | null>(null)
  const [settingsDirty, setSettingsDirty] = useState(false)
  const [savingSettings, setSavingSettings] = useState(false)
  const [settingsSaveError, setSettingsSaveError] = useState('')
  const [selectedTaskId, setSelectedTaskId] = useState<string | null>(null)
  const [showLogs, setShowLogs] = useState(false)
  const queryClient = useQueryClient()
  const { data, error } = useQuery({ queryKey: ['active-tasks'], queryFn: api.activeTasks, refetchInterval: query => query.state.data?.items.length ? 2500 : 10000 })
  const { data: defaults, error: settingsError } = useQuery({ queryKey: ['verification-settings'], queryFn: api.verificationSettings })
  const provider = providerDraft ?? defaults?.selected_provider ?? 'server'
  const model = modelDraft ?? defaults?.saved?.[provider]?.model ?? defaults?.model ?? ''
  const apiBase = apiBaseDraft ?? defaults?.saved?.[provider]?.api_base ?? ''
  const hasSavedKey = provider === 'server' ? defaults?.has_api_key : defaults?.saved?.[provider]?.has_api_key
  const activeTasks = data?.items || []
  const selectedTask = activeTasks.find(item => item.task_id === selectedTaskId) || activeTasks[0]

  function markSettingsDirty() {
    setSettingsDirty(true)
    setSettingsSaveError('')
  }

  async function saveSettings(showMessage = false): Promise<boolean> {
    if (!defaults || savingSettings) return false
    if (!model.trim()) {
      if (showMessage) message.error('请填写模型名称')
      return false
    }
    if (provider !== 'server' && !apiKey.trim() && !hasSavedKey) {
      if (showMessage) message.error('请填写所选提供商的 API Key')
      return false
    }
    setSavingSettings(true)
    try {
      const updated = await api.saveVerificationSettings({ provider, model: model.trim(), api_key: apiKey.trim(), api_base: apiBase.trim() })
      queryClient.setQueryData(['verification-settings'], updated)
      setProviderDraft(null)
      setModelDraft(null)
      setApiBaseDraft(null)
      setApiKey('')
      setSettingsDirty(false)
      setSettingsSaveError('')
      if (showMessage) message.success('核验设置已保存')
      return true
    } catch (cause) {
      const reason = (cause as Error).message
      setSettingsSaveError(reason)
      if (showMessage) message.error(reason)
      return false
    } finally {
      setSavingSettings(false)
    }
  }

  useEffect(() => {
    if (!settingsDirty || savingSettings || settingsSaveError || !model.trim() || (provider !== 'server' && !apiKey.trim() && !hasSavedKey)) return
    const timer = window.setTimeout(() => { void saveSettings() }, 900)
    return () => window.clearTimeout(timer)
  }, [settingsDirty, savingSettings, settingsSaveError, provider, model, apiKey, apiBase, hasSavedKey, defaults])

  async function submit() {
    if (!defaults) return
    if (settingsDirty && !await saveSettings(true)) return
    if (provider !== 'server' && !apiKey.trim() && !hasSavedKey) {
      message.error('请填写所选提供商的 API Key')
      return
    }
    setSubmitting(true)
    let successes = 0
    for (const file of files) {
      try { await api.create(file, { provider, model: model.trim() }); successes++ } catch (cause) { message.error(`${file.name}：${(cause as Error).message}`) }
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
        <Button type="primary" size="large" icon={<PlayCircleOutlined />} className="submit-button" disabled={!files.length || !defaults || savingSettings} loading={submitting} onClick={submit}>开始核验{files.length ? ` ${files.length} 份证书` : ''}</Button>
        {settingsError && <Alert className="upload-settings-error" type="error" showIcon message="核验设置加载失败，请确认后端已更新并重启" />}
      </section>

      <section className="panel verification-panel"><div className="section-title"><div><h2>本次核验</h2><p>以下设置将用于本次提交的全部证书</p></div></div>
        <ol className="verification-checks">{checks.map((check, index) => <li key={check.title}><span className="verification-number">{index + 1}</span><div><strong>{check.title}</strong><small>{check.description}</small></div></li>)}</ol>
        <div className="verification-settings"><div className="verification-settings-title"><strong>核验设置</strong><span>{savingSettings ? '正在保存…' : settingsSaveError ? '保存失败' : settingsDirty ? '修改后自动保存' : provider !== 'server' && !hasSavedKey ? '尚未配置' : '已保存'}</span></div>
          <div className="verification-fields">
            <label>模型提供商<Select value={provider} disabled={!defaults || submitting || savingSettings} onChange={(value: ModelProvider) => { setProviderDraft(value); setModelDraft(null); setApiKey(''); setApiBaseDraft(null); markSettingsDirty() }} options={[{ value: 'server', label: '服务端默认配置' }, { value: 'deepseek', label: 'DeepSeek' }, { value: 'qwen', label: '阿里云百炼' }, { value: 'zhipu', label: '智谱 GLM' }, { value: 'siliconflow', label: '硅基流动' }]} /></label>
            <label>模型名称<Input value={model} disabled={!defaults || submitting || savingSettings} onChange={event => { setModelDraft(event.target.value); markSettingsDirty() }} placeholder="填写提供商的模型 ID" /></label>
            {provider !== 'server' && <label className="verification-field-wide">API Key<Input.Password value={apiKey} disabled={submitting || savingSettings} onChange={event => { setApiKey(event.target.value); markSettingsDirty() }} autoComplete="new-password" placeholder={hasSavedKey ? '已保存密钥；输入新密钥可替换' : '填写所选提供商的 API Key'} /></label>}
            {provider === 'qwen' && <label className="verification-field-wide">接口地址（可选，业务空间专用地址时填写）<Input value={apiBase} disabled={submitting || savingSettings} onChange={event => { setApiBaseDraft(event.target.value); markSettingsDirty() }} placeholder="默认使用阿里云百炼通用接口" /></label>}
          </div>
          <div className="verification-settings-actions"><span>{settingsSaveError ? `保存失败：${settingsSaveError}` : provider === 'server' ? `服务端密钥${hasSavedKey ? '已配置' : '未配置'}` : hasSavedKey ? 'API Key 已保存，可直接提交任务' : '尚未保存 API Key'}</span><Button size="small" disabled={!settingsDirty || savingSettings || submitting} loading={savingSettings} onClick={() => { void saveSettings(true) }}>保存设置</Button></div>
          <p>密钥保存在后端，刷新页面或重启后端仍可使用；输入新密钥可替换。温度、检索数量与输出长度沿用服务端默认值。</p>
        </div>
      </section>
    </div>

    <section className="panel executing-panel"><div className="section-title"><div><h2>执行中的任务{data ? `（${data.total}）` : ''}</h2><p>等待中与执行中的任务自动更新</p></div><div className="executing-actions">{selectedTask && <Button size="small" onClick={() => setShowLogs(value => !value)}>{showLogs ? '收起执行日志' : '查看执行日志'}</Button>}<Link to="/workbench/records">全部记录 →</Link></div></div>
      {error && <Alert type="error" showIcon message={(error as Error).message} className="space-bottom" />}
      {activeTasks.length ? <Table<Task> rowKey="task_id" dataSource={activeTasks} pagination={false} rowClassName={task => task.task_id === selectedTask?.task_id ? 'selected-execution' : ''} onRow={task => ({ onClick: () => { setSelectedTaskId(task.task_id); setShowLogs(false) } })} columns={[{ title: '文件', dataIndex: 'filename', render: name => <span className="file-link">{name}</span> }, { title: '状态', dataIndex: 'status', render: status => <TaskState status={status} /> }, { title: '进度', dataIndex: 'progress', render: value => <div className="execution-progress"><Progress percent={value} size="small" showInfo={false} /><span>{value}%</span></div> }, { title: '当前步骤', render: (_, task) => currentStep(task), responsive: ['md'] }, { title: '操作', render: (_, task) => <span className="task-actions"><Link to={`/workbench/records/${task.task_id}`} onClick={event => event.stopPropagation()}>查看详情</Link>{['pending', 'running'].includes(task.status) && <Button type="link" size="small" onClick={async event => { event.stopPropagation(); try { await api.cancel(task.task_id); queryClient.invalidateQueries({ queryKey: ['active-tasks'] }) } catch (cause) { message.error((cause as Error).message) } }}>取消</Button>}</span> }]} /> : <Empty description="当前没有执行中的任务" />}
      {selectedTask && <div className="execution-detail"><div className="execution-detail-heading"><strong>当前文件：{selectedTask.filename}</strong><span>整体进度 {selectedTask.progress}%</span></div><Steps size="small" current={stageIndex(selectedTask.progress)} status={selectedTask.status === 'cancelling' ? 'error' : 'process'} items={stages.map(title => ({ title }))} />{showLogs && <div className="execution-log">{selectedTask.logs.length ? selectedTask.logs.slice(-20).map((line, index) => <div key={index}>{line}</div>) : '暂无执行日志'}</div>}</div>}
    </section>
  </div>
}
