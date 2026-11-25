import { useState } from 'react'
import { Alert, Button, Checkbox, Empty, Input, Select, Upload, message } from 'antd'
import { DatabaseOutlined, InboxOutlined, SearchOutlined, SyncOutlined } from '@ant-design/icons'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { api, formatDate, type CnasParseResult, type KnowledgeSearch, type SyncResponse } from '../api'
import './knowledge.css'

const excelSources = [
  { value: 'temperature', label: '温度条件', description: '校准环境温度要求' },
  { value: 'address', label: '校准地点', description: '证书地点与机构信息' },
  { value: 'general_cycle', label: '通用周期', description: '仪器通用建议校准周期' },
  { value: 'huawei_cycle', label: '华为周期', description: '设备建议校准周期' },
]
const sources = [...excelSources, { value: 'cnas', label: 'CNAS能力', description: '校准能力与测量范围' }]

function timeLabel(value: string | null) {
  return value ? formatDate(value) : '未记录'
}

function statusLabel(available: boolean, usable: boolean, count: number | null) {
  if (!available) return '未发现存储'
  if (usable) return '可检索'
  return count === 0 ? '空库' : '状态待确认'
}

export default function KnowledgePage() {
  const [selectedType, setSelectedType] = useState('general_cycle')
  const [version, setVersion] = useState('')
  const [file, setFile] = useState<File | null>(null)
  const [sheetName, setSheetName] = useState('')
  const [idColumn, setIdColumn] = useState('id')
  const [textColumn, setTextColumn] = useState('content')
  const [syncing, setSyncing] = useState(false)
  const [syncResult, setSyncResult] = useState<SyncResponse | null>(null)
  const [cnasFile, setCnasFile] = useState<File | null>(null)
  const [cnasParsed, setCnasParsed] = useState<CnasParseResult | null>(null)
  const [forceReparse, setForceReparse] = useState(false)
  const [parsingCnas, setParsingCnas] = useState(false)
  const [syncingCnas, setSyncingCnas] = useState(false)
  const [cnasError, setCnasError] = useState('')
  const [query, setQuery] = useState('')
  const [searching, setSearching] = useState(false)
  const [searchResult, setSearchResult] = useState<KnowledgeSearch | null>(null)
  const [searchError, setSearchError] = useState('')
  const queryClient = useQueryClient()
  const { data: status, error: statusError } = useQuery({ queryKey: ['knowledge-status'], queryFn: api.knowledgeStatus })
  const catalogReady = status?.every(item => Object.prototype.hasOwnProperty.call(item, 'count')) ?? false
  const selected = status?.find(item => item.type === selectedType)
  const busy = syncing || parsingCnas || syncingCnas

  function chooseSource(type: string) {
    if (type !== selectedType) {
      setSheetName('')
      setIdColumn('id')
      setTextColumn('content')
    }
    setSelectedType(type)
    setFile(null)
    setVersion('')
    setSyncResult(null)
    setCnasFile(null)
    setCnasParsed(null)
    setCnasError('')
    setSearchResult(null)
    setSearchError('')
  }

  async function sync() {
    if (!file || selectedType === 'cnas') return
    if (!idColumn.trim() || !textColumn.trim()) {
      message.error('请填写标识列和内容列')
      return
    }
    setSyncing(true)
    setSyncResult(null)
    try {
      const response = await api.sync(file, selectedType, version.trim(), {
        sheetName: sheetName.trim(), idColumn: idColumn.trim(), textColumn: textColumn.trim(),
      })
      setSyncResult(response)
      if (response.success) {
        message.success('知识库同步完成')
        setFile(null)
        setSearchResult(null)
        await queryClient.invalidateQueries({ queryKey: ['knowledge-status'] })
      } else message.error(response.error_message || '同步失败')
    } catch (cause) { message.error((cause as Error).message) }
    finally { setSyncing(false) }
  }

  async function search() {
    if (!query.trim()) { message.warning('请输入检索内容'); return }
    setSearching(true)
    setSearchError('')
    setSearchResult(null)
    try { setSearchResult(await api.knowledgeSearch(selectedType, query.trim())) }
    catch (cause) { setSearchError((cause as Error).message) }
    finally { setSearching(false) }
  }

  async function parseCnas() {
    if (!cnasFile) return
    setParsingCnas(true)
    setCnasParsed(null)
    setSyncResult(null)
    setCnasError('')
    try { setCnasParsed(await api.parseCnas(cnasFile, forceReparse)) }
    catch (cause) { const detail = (cause as Error).message; setCnasError(detail.includes('Not Found') ? '后端尚未加载 CNAS 上传接口，请重启后端后重试。' : detail) }
    finally { setParsingCnas(false) }
  }

  async function syncCnas() {
    if (!cnasParsed) return
    setSyncingCnas(true)
    setCnasError('')
    try {
      const response = await api.syncCnas(cnasParsed.parse_id, version.trim())
      setSyncResult(response)
      if (response.success) {
        message.success('CNAS 能力库同步完成')
        setCnasParsed(null)
        setCnasFile(null)
        setSearchResult(null)
        await queryClient.invalidateQueries({ queryKey: ['knowledge-status'] })
      }
    } catch (cause) { setCnasError((cause as Error).message) }
    finally { setSyncingCnas(false) }
  }

  return <div className="page knowledge-page">
    <div className="page-heading knowledge-heading compact-heading"><div className="heading-inline"><h1>知识库与依据</h1><p>查看知识库状态、同步记录和检索结果</p></div></div>
    {statusError && <Alert className="space-bottom" type="error" showIcon message={`知识库状态读取失败：${(statusError as Error).message}`} />}
    {status && !catalogReady && <Alert className="space-bottom" type="warning" showIcon message="后端尚未加载新版知识库状态接口，请重启后端后刷新页面" />}

    <div className="kb-status-grid">{sources.map(source => { const item = status?.find(value => value.type === source.value); return <button type="button" key={source.value} className={`kb-status-card ${selectedType === source.value ? 'selected' : ''}`} disabled={busy} onClick={() => chooseSource(source.value)}>
      <div className="kb-status-top"><DatabaseOutlined /><strong>{source.label}</strong><span className={item?.usable ? 'ready' : 'unready'}>{item ? catalogReady ? statusLabel(item.available, item.usable, item.count) : '等待更新' : '读取中'}</span></div>
      <div className="kb-status-count">{item?.count ?? '—'}<small> 条</small></div><p>最近同步：{timeLabel(item?.updated_at || null)}</p>
    </button> })}</div>

    <div className="kb-main-grid">
      <section className="panel kb-detail-panel"><div className="section-title"><div><h2>知识库详情 · {selected?.label || sources.find(item => item.value === selectedType)?.label}</h2><p>当前版本、条目数与最近同步记录</p></div></div>
        <div className="kb-current"><div><span>当前版本</span><strong>{selected?.version || '未记录'}</strong></div><div><span>条目数</span><strong>{selected?.count ?? '—'}</strong></div><div><span>最近同步</span><strong>{timeLabel(selected?.updated_at || null)}</strong></div></div>
        <div className="kb-history-heading">同步历史 <span>最近 5 次</span></div>
        {selected?.history?.length ? <div className="kb-history-wrap"><table className="kb-history"><thead><tr><th>同步时间</th><th>版本</th><th>变更</th><th>条目</th><th>结果</th></tr></thead><tbody>{selected.history.map((record, index) => <tr key={`${record.timestamp}-${index}`}><td>{timeLabel(record.timestamp)}</td><td>{record.kb_version || '—'}</td><td>+{record.adds} / ~{record.updates} / −{record.deletes}</td><td>{record.total}</td><td className={record.success ? 'success' : 'failure'} title={record.error_message}>{record.success ? '成功' : '失败'}</td></tr>)}</tbody></table></div> : <div className="kb-history-empty"><Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无同步记录" /></div>}
        <p className="kb-detail-note">存储文件和条目数可反映数据是否存在；检索命中还需在下方进行诊断。</p>
      </section>

      <section className="panel kb-update-panel"><div className="section-title"><div><h2>更新知识库</h2><p>{selectedType === 'cnas' ? '上传 CNAS PDF，解析预览后确认同步' : '上传 Excel 文件并执行增量同步'}</p></div></div>
        {selectedType === 'cnas' ? <div className="kb-cnas-form">
          <div className="kb-cnas-version"><label>版本标识（可选）<Input value={version} onChange={event => setVersion(event.target.value)} placeholder="例如：2026.11" /></label></div>
          <Upload.Dragger accept=".pdf,application/pdf" maxCount={1} disabled={busy} fileList={cnasFile ? [{ uid: 'cnas-selected', name: cnasFile.name, status: 'done' }] : []} beforeUpload={selectedFile => { if (selectedFile.type !== 'application/pdf' && !selectedFile.name.toLowerCase().endsWith('.pdf')) { message.error('仅支持 PDF 文件'); return Upload.LIST_IGNORE } setCnasFile(selectedFile); setCnasParsed(null); setSyncResult(null); return false }} onRemove={() => { setCnasFile(null); setCnasParsed(null); return true }}><p className="ant-upload-drag-icon"><InboxOutlined /></p><p className="ant-upload-text">选择或拖入 CNAS PDF 文件</p><p className="ant-upload-hint">先解析并核对提取结果，再同步到能力库</p></Upload.Dragger>
          <div className="kb-cnas-controls"><Checkbox checked={forceReparse} disabled={busy} onChange={event => setForceReparse(event.target.checked)}>重新解析，不复用缓存</Checkbox><Button type="primary" icon={<SearchOutlined />} disabled={!cnasFile || syncingCnas} loading={parsingCnas} onClick={parseCnas}>解析 PDF</Button></div>
          {cnasParsed && <div className="kb-cnas-preview"><div className="kb-cnas-preview-head"><strong>解析结果</strong><span>{cnasParsed.preview.total} 条记录 · {cnasParsed.preview.instrument_count} 种仪器</span></div><p>解析后端：{cnasParsed.backend}{cnasParsed.cache_hit ? ' · 命中缓存' : ''}</p>{cnasParsed.warnings.length > 0 && <Alert type="warning" showIcon message={`解析质量提示（${cnasParsed.warnings.length}）`} description={cnasParsed.warnings.slice(0, 3).join('；')} />}
            <div className="kb-cnas-records">{cnasParsed.preview.records_preview.map((record, index) => <div key={index}><strong>{record['仪器名称'] || '未命名仪器'}</strong><span>{record['被测量'] || '—'} · {record['测量范围'] || '范围未提取'}</span><small>不确定度：{record['不确定度'] || '—'} · 依据：{record['校准依据'] || '—'}</small></div>)}</div>
            <p>显示前 {cnasParsed.preview.records_preview.length} 条；请核对内容后再同步。</p>
            <Button type="primary" icon={<SyncOutlined />} disabled={parsingCnas} loading={syncingCnas} onClick={syncCnas} className="kb-cnas-sync">确认同步到 CNAS 能力库</Button>
          </div>}
          {cnasError && <Alert className="kb-cnas-error" type="error" showIcon message={cnasError} />}
          {syncResult?.kb_type === 'cnas' && <Alert className="kb-cnas-error" type={syncResult.success ? 'success' : 'error'} showIcon message={syncResult.success ? `同步成功 · ${syncResult.kb_version}` : '同步失败'} description={syncResult.success ? `当前条目数：${syncResult.total_after_sync}；新增 ${syncResult.changes.adds || 0}、更新 ${syncResult.changes.updates || 0}、删除 ${syncResult.changes.deletes || 0}` : syncResult.error_message} />}
        </div> : <>
          <div className="kb-update-fields"><label>目标知识库<Select value={selectedType} disabled={busy} onChange={chooseSource} options={excelSources.map(({ value, label }) => ({ value, label }))} /></label><label>版本标识（可选）<Input value={version} onChange={event => setVersion(event.target.value)} placeholder="例如：2026.11" /></label></div>
          <Upload.Dragger accept=".xlsx,.xls" maxCount={1} disabled={busy} fileList={file ? [{ uid: 'selected', name: file.name, status: 'done' }] : []} beforeUpload={selectedFile => { setFile(selectedFile); return false }} onRemove={() => { setFile(null); return true }}>
            <p className="ant-upload-drag-icon"><InboxOutlined /></p>
            <p className="ant-upload-text">选择或拖入 Excel 文件</p>
            <p className="ant-upload-hint">支持对应知识库的原表和 id / content 模板，默认读取第一张工作表</p>
          </Upload.Dragger>
          <details className="kb-mapping"><summary>工作表与字段映射</summary><div><label>工作表名称<Input value={sheetName} placeholder="留空读取第一张" onChange={event => setSheetName(event.target.value)} /></label><label>标识列<Input value={idColumn} onChange={event => setIdColumn(event.target.value)} /></label><label>内容列<Input value={textColumn} onChange={event => setTextColumn(event.target.value)} /></label></div></details>
          <Button type="primary" size="large" icon={<SyncOutlined />} disabled={!file} loading={syncing} onClick={sync} className="submit-button">开始同步</Button>
          {syncResult && <Alert className="sync-result" type={syncResult.success ? 'success' : 'error'} showIcon message={syncResult.success ? `同步成功 · ${syncResult.kb_version}` : '同步失败'} description={<div><p>{syncResult.error_message || `当前条目数：${syncResult.total_after_sync}`}</p>{Object.entries(syncResult.changes).map(([key, value]) => <span className="change-count" key={key}>{key}：{value}</span>)}{syncResult.validation_warnings.map((warning, index) => <p key={index}>{warning}</p>)}</div>} />}
        </>}
      </section>
    </div>

    <section className="panel kb-diagnostic-panel"><div className="section-title"><div><h2>检索诊断预览</h2><p>在当前知识库中测试真实检索结果，命中不等于依据已核实</p></div><span className="kb-diagnostic-source">当前知识库：{selected?.label || '读取中'}</span></div>
      <div className="kb-search-bar"><Input value={query} onChange={event => setQuery(event.target.value)} onPressEnter={() => void search()} placeholder="输入仪器名称、校准项目或依据关键词" allowClear /><Button type="primary" icon={<SearchOutlined />} loading={searching} disabled={!selected?.usable} onClick={search}>检索依据</Button></div>
      {searchError && <Alert className="kb-search-error" type="error" showIcon message={searchError} />}
      {searchResult && <div className="kb-search-results"><div className="kb-search-result-heading">找到 {searchResult.hits.length} 条结果 · {searchResult.used_fallback ? '词法回退检索' : '向量检索'}</div>{searchResult.hits.length ? searchResult.hits.map((hit, index) => <div className="kb-search-hit" key={index}><span>{hit.source}</span><p>{hit.content}</p></div>) : <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="未找到匹配结果" />}</div>}
      {!selected?.usable && status && <div className="kb-search-placeholder">当前知识库尚无已确认可检索的条目。</div>}
    </section>
  </div>
}
