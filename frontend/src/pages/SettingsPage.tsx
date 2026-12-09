import { useEffect, useState } from 'react'
import { Alert, Button, Input, InputNumber, Select, Spin, Switch, Table, Tabs, Tag, message } from 'antd'
import { ApiOutlined, CheckCircleOutlined, ReloadOutlined, SaveOutlined, SettingOutlined } from '@ant-design/icons'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import {
  api,
  formatDate,
  type LlmTestResult,
  type ModelProvider,
  type SystemLlmSettings,
  type SystemPathsSettings,
  type SystemVerificationSettings,
} from '../api'
import './settings.css'

const providerOptions: Array<{ value: ModelProvider; label: string }> = [
  { value: 'server', label: '服务端默认配置' },
  { value: 'deepseek', label: 'DeepSeek' },
  { value: 'qwen', label: '阿里云百炼' },
  { value: 'zhipu', label: '智谱 GLM' },
  { value: 'siliconflow', label: '硅基流动' },
]

const modeOptions: Array<{ value: 'live' | 'shadow' | 'off'; label: string }> = [
  { value: 'live', label: '启用接管 (live)' },
  { value: 'shadow', label: '仅记录对照 (shadow)' },
  { value: 'off', label: '关闭 (off)' },
]

function renderPathBadge(ready?: boolean, exists?: boolean) {
  if (ready) return <Tag color="success">已就绪</Tag>
  if (exists) return <Tag color="warning">目录存在但缺少数据文件</Tag>
  return <Tag color="default">未发现</Tag>
}

export default function SettingsPage() {
  const queryClient = useQueryClient()
  const { data: sys, isLoading: sysLoading, error: sysError } = useQuery({
    queryKey: ['system-settings'],
    queryFn: api.systemSettings,
  })
  const { data: providerDefaults } = useQuery({
    queryKey: ['verification-settings'],
    queryFn: api.verificationSettings,
  })
  const {
    data: diag,
    isFetching: diagFetching,
    refetch: refetchDiag,
  } = useQuery({
    queryKey: ['system-diagnostics'],
    queryFn: api.environmentDiagnostics,
  })

  // Provider quick-profile drafts (encrypted store)
  const [providerDraft, setProviderDraft] = useState<ModelProvider | null>(null)
  const [providerModelDraft, setProviderModelDraft] = useState<string | null>(null)
  const [providerKey, setProviderKey] = useState('')
  const [providerBaseDraft, setProviderBaseDraft] = useState<string | null>(null)
  const [savingProvider, setSavingProvider] = useState(false)
  const [testingProvider, setTestingProvider] = useState(false)
  const [providerTestResult, setProviderTestResult] = useState<LlmTestResult | null>(null)

  // Server .env LLM draft
  const [llmDraft, setLlmDraft] = useState<SystemLlmSettings | null>(null)
  const [serverApiKeyInput, setServerApiKeyInput] = useState('')
  const [savingLlm, setSavingLlm] = useState(false)
  const [testingServer, setTestingServer] = useState(false)
  const [serverTestResult, setServerTestResult] = useState<LlmTestResult | null>(null)

  // Verification policy draft
  const [verDraft, setVerDraft] = useState<SystemVerificationSettings | null>(null)
  const [savingVer, setSavingVer] = useState(false)

  // Paths draft
  const [pathsDraft, setPathsDraft] = useState<SystemPathsSettings | null>(null)
  const [savingPaths, setSavingPaths] = useState(false)

  useEffect(() => {
    if (sys) {
      setLlmDraft(sys.llm)
      setVerDraft(sys.verification)
      setPathsDraft(sys.paths)
    }
  }, [sys])

  const activeProvider = providerDraft ?? providerDefaults?.selected_provider ?? 'server'
  const activeProviderModel =
    providerModelDraft ?? providerDefaults?.saved?.[activeProvider]?.model ?? providerDefaults?.model ?? ''
  const activeProviderBase = providerBaseDraft ?? providerDefaults?.saved?.[activeProvider]?.api_base ?? ''
  const activeProviderHasKey =
    activeProvider === 'server'
      ? providerDefaults?.has_api_key
      : providerDefaults?.saved?.[activeProvider]?.has_api_key

  async function saveProviderProfile() {
    if (!activeProviderModel.trim()) {
      message.error('请填写模型名称')
      return
    }
    if (activeProvider !== 'server' && !providerKey.trim() && !activeProviderHasKey) {
      message.error('请填写所选提供商的 API Key')
      return
    }
    setSavingProvider(true)
    try {
      const updated = await api.saveVerificationSettings({
        provider: activeProvider,
        model: activeProviderModel.trim(),
        api_key: providerKey.trim(),
        api_base: activeProviderBase.trim(),
      })
      queryClient.setQueryData(['verification-settings'], updated)
      setProviderDraft(null)
      setProviderModelDraft(null)
      setProviderBaseDraft(null)
      setProviderKey('')
      message.success('提供商配置已保存（重启仍有效）')
    } catch (cause) {
      message.error((cause as Error).message)
    } finally {
      setSavingProvider(false)
    }
  }

  async function runProviderTest() {
    setTestingProvider(true)
    setProviderTestResult(null)
    try {
      const result = await api.testLlmConnection({
        provider: activeProvider,
        model: activeProviderModel.trim(),
        api_key: providerKey.trim(),
        api_base: activeProviderBase.trim(),
      })
      setProviderTestResult(result)
    } catch (cause) {
      message.error((cause as Error).message)
    } finally {
      setTestingProvider(false)
    }
  }

  async function saveServerLlm() {
    if (!llmDraft) return
    setSavingLlm(true)
    try {
      const updated = await api.saveSystemSettings({
        llm: {
          api_base: llmDraft.api_base,
          model: llmDraft.model,
          ...(serverApiKeyInput.trim() ? { server_api_key: serverApiKeyInput.trim() } : {}),
          temperature: llmDraft.temperature,
          max_tokens: llmDraft.max_tokens,
          topk: llmDraft.topk,
          batch_size: llmDraft.batch_size,
          max_workers: llmDraft.max_workers,
          use_llm_verification: llmDraft.use_llm_verification,
          use_llm_location_check: llmDraft.use_llm_location_check,
        },
      })
      queryClient.setQueryData(['system-settings'], updated)
      await queryClient.invalidateQueries({ queryKey: ['verification-settings'] })
      setServerApiKeyInput('')
      message.success('服务端 LLM 参数已保存到 .env 并立即生效')
    } catch (cause) {
      message.error((cause as Error).message)
    } finally {
      setSavingLlm(false)
    }
  }

  async function runServerTest() {
    if (!llmDraft) return
    setTestingServer(true)
    setServerTestResult(null)
    try {
      const result = await api.testLlmConnection({
        provider: 'server',
        model: llmDraft.model.trim(),
        api_key: serverApiKeyInput.trim(),
        api_base: llmDraft.api_base.trim(),
      })
      setServerTestResult(result)
    } catch (cause) {
      message.error((cause as Error).message)
    } finally {
      setTestingServer(false)
    }
  }

  async function saveVerificationRules() {
    if (!verDraft) return
    setSavingVer(true)
    try {
      const updated = await api.saveSystemSettings({ verification: verDraft })
      queryClient.setQueryData(['system-settings'], updated)
      message.success('核验规则与默认兜底策略已保存到 .env 并立即生效')
    } catch (cause) {
      message.error((cause as Error).message)
    } finally {
      setSavingVer(false)
    }
  }

  async function savePathsConfig() {
    if (!pathsDraft) return
    setSavingPaths(true)
    try {
      const updated = await api.saveSystemSettings({ paths: pathsDraft })
      queryClient.setQueryData(['system-settings'], updated)
      await queryClient.invalidateQueries({ queryKey: ['knowledge-status'] })
      await queryClient.invalidateQueries({ queryKey: ['system-diagnostics'] })
      message.success('本地路径与存储目录已保存到 .env 并立即生效')
    } catch (cause) {
      message.error((cause as Error).message)
    } finally {
      setSavingPaths(false)
    }
  }

  if (sysLoading && !sys) {
    return (
      <div className="page settings-page">
        <Spin size="large" />
      </div>
    )
  }

  return (
    <div className="page settings-page">
      <div className="page-heading compact-heading">
        <div>
          <h1><SettingOutlined /> 系统设置与部署配置</h1>
        </div>
        {sys && (
          <div className="settings-heading-meta">
            <span>配置文件：{sys.env_file}</span>
            <Tag color={sys.env_exists ? 'success' : 'warning'}>
              {sys.env_exists ? '.env 已存在' : '首次保存将创建 .env'}
            </Tag>
          </div>
        )}
      </div>

      {sysError && (
        <Alert
          className="space-bottom"
          type="error"
          showIcon
          message={`配置读取失败：${(sysError as Error).message}`}
        />
      )}

      <Tabs
        className="settings-tabs"
        defaultActiveKey="llm"
        items={[
          {
            key: 'llm',
            label: '模型与 API 配置',
            children: (
              <div className="settings-grid-two">
                <section className="panel settings-panel">
                  <div className="section-title">
                    <div>
                      <h2>多模型提供商切换（任务上传页共用）</h2>
                      <p>支持在不同云端厂商之间快速切换，API Key 使用 Fernet 本地加密保存</p>
                    </div>
                  </div>
                  <div className="settings-form-body">
                    <div className="settings-fields-grid">
                      <div className="settings-field">
                        <label>当前默认提供商</label>
                        <Select
                          value={activeProvider}
                          options={providerOptions}
                          disabled={!providerDefaults || savingProvider}
                          onChange={(value: ModelProvider) => {
                            setProviderDraft(value)
                            setProviderModelDraft(null)
                            setProviderBaseDraft(null)
                            setProviderKey('')
                            setProviderTestResult(null)
                          }}
                        />
                      </div>
                      <div className="settings-field">
                        <label>模型名称</label>
                        <Input
                          value={activeProviderModel}
                          disabled={!providerDefaults || savingProvider}
                          onChange={e => setProviderModelDraft(e.target.value)}
                          placeholder="如 deepseek-chat / qwen-plus"
                        />
                      </div>
                      {activeProvider !== 'server' && (
                        <div className="settings-field settings-field-wide">
                          <label>
                            <span>API Key</span>
                            <Tag color={activeProviderHasKey ? 'success' : 'default'}>
                              {activeProviderHasKey ? '已加密保存' : '未配置'}
                            </Tag>
                          </label>
                          <Input.Password
                            value={providerKey}
                            autoComplete="new-password"
                            disabled={savingProvider}
                            onChange={e => setProviderKey(e.target.value)}
                            placeholder={activeProviderHasKey ? '输入新密钥可替换；留空沿用已保存密钥' : '填写提供商 API Key'}
                          />
                        </div>
                      )}
                      {activeProvider === 'qwen' && (
                        <div className="settings-field settings-field-wide">
                          <label>百炼接口地址（可选，专属业务空间时填写）</label>
                          <Input
                            value={activeProviderBase}
                            disabled={savingProvider}
                            onChange={e => setProviderBaseDraft(e.target.value)}
                            placeholder="https://dashscope.aliyuncs.com/compatible-mode/v1"
                          />
                        </div>
                      )}
                    </div>

                    {providerTestResult && (
                      <Alert
                        type={providerTestResult.ok ? 'success' : 'error'}
                        showIcon
                        message={providerTestResult.ok ? '连通性测试通过' : '连通性测试失败'}
                        description={`${providerTestResult.message}（模型：${providerTestResult.model || '未指定'}）`}
                      />
                    )}
                  </div>
                  <div className="settings-actions">
                    <span className="settings-actions-hint">与“任务上传”页右侧模型设置同步生效</span>
                    <div className="settings-actions-btns">
                      <Button icon={<ApiOutlined />} loading={testingProvider} onClick={runProviderTest}>
                        测试连通性
                      </Button>
                      <Button type="primary" icon={<SaveOutlined />} loading={savingProvider} onClick={saveProviderProfile}>
                        保存提供商配置
                      </Button>
                    </div>
                  </div>
                </section>

                <section className="panel settings-panel">
                  <div className="section-title">
                    <div>
                      <h2>服务端默认 LLM 与推理参数（写入 .env）</h2>
                      <p>新部署机器在此填入默认接口与密钥，所有后台与 CLI 流程直接读取</p>
                    </div>
                  </div>
                  {llmDraft && (
                    <>
                      <div className="settings-form-body">
                        <div className="settings-fields-grid">
                          <div className="settings-field settings-field-wide">
                            <label>接口地址 (DEEPSEEK_API_BASE)</label>
                            <Input
                              value={llmDraft.api_base}
                              onChange={e => setLlmDraft({ ...llmDraft, api_base: e.target.value })}
                              placeholder="https://api.deepseek.com/v1"
                            />
                          </div>
                          <div className="settings-field">
                            <label>默认模型 (DEEPSEEK_MODEL)</label>
                            <Input
                              value={llmDraft.model}
                              onChange={e => setLlmDraft({ ...llmDraft, model: e.target.value })}
                            />
                          </div>
                          <div className="settings-field">
                            <label>
                              <span>服务端密钥 (DEEPSEEK_API_KEY)</span>
                              <Tag color={llmDraft.has_server_api_key ? 'success' : 'warning'}>
                                {llmDraft.has_server_api_key ? llmDraft.server_api_key_masked : '未配置'}
                              </Tag>
                            </label>
                            <Input.Password
                              value={serverApiKeyInput}
                              autoComplete="new-password"
                              onChange={e => setServerApiKeyInput(e.target.value)}
                              placeholder={llmDraft.has_server_api_key ? '输入新密钥可替换；留空保持不变' : '填写服务端 API Key'}
                            />
                          </div>
                          <div className="settings-field">
                            <label>采样温度 (DEEPSEEK_TEMPERATURE)</label>
                            <InputNumber
                              min={0}
                              max={2}
                              step={0.1}
                              value={llmDraft.temperature}
                              onChange={val => setLlmDraft({ ...llmDraft, temperature: Number(val ?? 0.1) })}
                            />
                          </div>
                          <div className="settings-field">
                            <label>最大生成长度 (DEEPSEEK_MAX_TOKENS)</label>
                            <InputNumber
                              min={128}
                              max={32768}
                              step={256}
                              value={llmDraft.max_tokens}
                              onChange={val => setLlmDraft({ ...llmDraft, max_tokens: Number(val ?? 2048) })}
                            />
                          </div>
                          <div className="settings-field">
                            <label>向量检索 TopK (TOPK)</label>
                            <InputNumber
                              min={1}
                              max={500}
                              value={llmDraft.topk}
                              onChange={val => setLlmDraft({ ...llmDraft, topk: Number(val ?? 50) })}
                            />
                          </div>
                          <div className="settings-field">
                            <label>参数批次 / 并发线程 (BATCH_SIZE / MAX_WORKERS)</label>
                            <div style={{ display: 'flex', gap: 8 }}>
                              <InputNumber
                                min={1}
                                max={50}
                                value={llmDraft.batch_size}
                                onChange={val => setLlmDraft({ ...llmDraft, batch_size: Number(val ?? 5) })}
                              />
                              <InputNumber
                                min={1}
                                max={32}
                                value={llmDraft.max_workers}
                                onChange={val => setLlmDraft({ ...llmDraft, max_workers: Number(val ?? 5) })}
                              />
                            </div>
                          </div>
                        </div>

                        <div className="settings-switch-row">
                          <div className="settings-switch-copy">
                            <strong>启用 LLM 辅助核验 (USE_LLM_VERIFICATION)</strong>
                            <span>对字段语义与复杂表格解析启用大模型辅助回退</span>
                          </div>
                          <Switch
                            checked={llmDraft.use_llm_verification}
                            onChange={checked => setLlmDraft({ ...llmDraft, use_llm_verification: checked })}
                          />
                        </div>

                        <div className="settings-switch-row">
                          <div className="settings-switch-copy">
                            <strong>启用地点 LLM 细粒度判断 (USE_LLM_LOCATION_CHECK)</strong>
                            <span>现场校准未直接命中地址库时允许模型辅助判断地点完整性</span>
                          </div>
                          <Switch
                            checked={llmDraft.use_llm_location_check}
                            onChange={checked => setLlmDraft({ ...llmDraft, use_llm_location_check: checked })}
                          />
                        </div>

                        {serverTestResult && (
                          <Alert
                            type={serverTestResult.ok ? 'success' : 'error'}
                            showIcon
                            message={serverTestResult.ok ? '服务端连通性测试通过' : '服务端连通性测试失败'}
                            description={`${serverTestResult.message}（${serverTestResult.api_base}）`}
                          />
                        )}
                      </div>
                      <div className="settings-actions">
                        <span className="settings-actions-hint">密钥仅写入 .env，读取接口始终脱敏返回</span>
                        <div className="settings-actions-btns">
                          <Button icon={<ApiOutlined />} loading={testingServer} onClick={runServerTest}>
                            测试服务端连通性
                          </Button>
                          <Button type="primary" icon={<SaveOutlined />} loading={savingLlm} onClick={saveServerLlm}>
                            保存模型参数
                          </Button>
                        </div>
                      </div>
                    </>
                  )}
                </section>
              </div>
            ),
          },
          {
            key: 'verification',
            label: '核验规则与默认兜底',
            children: (
              <section className="panel settings-panel">
                <div className="section-title">
                  <div>
                    <h2>业务核验策略、默认标准与超时控制</h2>
                    <p>修改后写入 .env 并立即作用于后续核验任务，无需重启后端服务</p>
                  </div>
                </div>
                {verDraft && (
                  <>
                    <div className="settings-form-body">
                      <div className="settings-fields-grid">
                        <div className="settings-field">
                          <label>CNAS 生效日期策略 (CNAS_EFFECTIVE_DATE_POLICY)</label>
                          <Select
                            value={verDraft.cnas_effective_date_policy}
                            onChange={val => setVerDraft({ ...verDraft, cnas_effective_date_policy: val })}
                            options={[
                              { value: 'warn_only', label: 'warn_only（仅日期提示，不阻断数值 PASS）' },
                              { value: 'strict', label: 'strict（晚生效或日期未确认均判 REVIEW）' },
                            ]}
                          />
                          <small>当 CNAS 条目生效日期晚于证书校准日期时，决定仅提示告警还是整点挂起复核。</small>
                        </div>
                        <div className="settings-field">
                          <label>温湿度/周期缺项兜底策略 (DEFAULT_FALLBACK_POLICY)</label>
                          <Select
                            value={verDraft.default_fallback_policy}
                            onChange={val => setVerDraft({ ...verDraft, default_fallback_policy: val })}
                            options={[
                              { value: 'pass', label: 'pass（未收录规程按下方默认条件放行）' },
                              { value: 'review', label: 'review（未收录规程保守转人工复核）' },
                            ]}
                          />
                          <small>知识库未收录某本规程的温度或周期要求时，是否采用项目默认标准直接核验。</small>
                        </div>
                        <div className="settings-field">
                          <label>默认建议校准周期 (DEFAULT_CYCLE)</label>
                          <Input
                            value={verDraft.default_cycle}
                            onChange={e => setVerDraft({ ...verDraft, default_cycle: e.target.value })}
                          />
                        </div>
                        <div className="settings-field">
                          <label>默认温度范围 (DEFAULT_TEMP_RANGE)</label>
                          <Input
                            value={verDraft.default_temp_range}
                            onChange={e => setVerDraft({ ...verDraft, default_temp_range: e.target.value })}
                          />
                        </div>
                        <div className="settings-field">
                          <label>默认相对湿度要求 (DEFAULT_HUMIDITY_RANGE)</label>
                          <Input
                            value={verDraft.default_humidity_range}
                            onChange={e => setVerDraft({ ...verDraft, default_humidity_range: e.target.value })}
                          />
                        </div>
                        <div className="settings-field">
                          <label>默认最大温差 (DEFAULT_TEMP_DELTA)</label>
                          <Input
                            value={verDraft.default_temp_delta}
                            onChange={e => setVerDraft({ ...verDraft, default_temp_delta: e.target.value })}
                          />
                        </div>
                        <div className="settings-field">
                          <label>参数规划器模式 (PARAMETER_PLANNER_MODE)</label>
                          <Select
                            value={verDraft.parameter_planner_mode}
                            options={modeOptions}
                            onChange={val => setVerDraft({ ...verDraft, parameter_planner_mode: val })}
                          />
                        </div>
                        <div className="settings-field">
                          <label>语义复核器模式 (PARAMETER_SEMANTIC_AUDITOR_MODE)</label>
                          <Select
                            value={verDraft.parameter_semantic_auditor_mode}
                            options={modeOptions}
                            onChange={val => setVerDraft({ ...verDraft, parameter_semantic_auditor_mode: val })}
                          />
                        </div>
                        <div className="settings-field">
                          <label>单任务总超时秒数 (VERIFICATION_TASK_TIMEOUT_SECONDS)</label>
                          <InputNumber
                            min={0}
                            max={7200}
                            value={verDraft.task_timeout_seconds}
                            onChange={val => setVerDraft({ ...verDraft, task_timeout_seconds: Number(val ?? 900) })}
                          />
                        </div>
                        <div className="settings-field">
                          <label>MinerU 解析超时秒数 (DOC_VERIFICATION_MINERU_PARSE_TIMEOUT_SECONDS)</label>
                          <InputNumber
                            min={0}
                            max={7200}
                            value={verDraft.mineru_parse_timeout_seconds}
                            onChange={val => setVerDraft({ ...verDraft, mineru_parse_timeout_seconds: Number(val ?? 600) })}
                          />
                        </div>
                      </div>

                      <div className="settings-switch-row">
                        <div className="settings-switch-copy">
                          <strong>启用计数器/示波器专属适配器 (PARAMETER_ENABLE_BRANCH_ADAPTERS)</strong>
                          <span>针对频率计输入灵敏度、晶振相对频偏及示波器多列布局启用专属适配规则</span>
                        </div>
                        <Switch
                          checked={verDraft.parameter_enable_branch_adapters}
                          onChange={checked => setVerDraft({ ...verDraft, parameter_enable_branch_adapters: checked })}
                        />
                      </div>

                      <div className="settings-switch-row">
                        <div className="settings-switch-copy">
                          <strong>同哈希 PDF 复用历史 Markdown 缓存 (DOC_VERIFICATION_REUSE_STALE_MD_SOURCE_MATCH)</strong>
                          <span>当 PDF 的 SHA-256 与字节大小完全一致时直接复用本地 .md 缓存，适合无 GPU 机器</span>
                        </div>
                        <Switch
                          checked={verDraft.reuse_stale_md_source_match}
                          onChange={checked => setVerDraft({ ...verDraft, reuse_stale_md_source_match: checked })}
                        />
                      </div>
                    </div>
                    <div className="settings-actions">
                      <span className="settings-actions-hint">提示：核心计量红线（如 U &lt; CMC 判 FAIL、舍入边界判 REVIEW）始终保持强制生效</span>
                      <Button type="primary" icon={<SaveOutlined />} loading={savingVer} onClick={saveVerificationRules}>
                        保存核验规则
                      </Button>
                    </div>
                  </>
                )}
              </section>
            ),
          },
          {
            key: 'paths',
            label: '本地路径与存储目录',
            children: (
              <section className="panel settings-panel">
                <div className="section-title">
                  <div>
                    <h2>模型目录、向量知识库与缓存路径</h2>
                    <p>支持相对项目根目录路径（推荐 `./...`）或目标 PC 的绝对路径</p>
                  </div>
                </div>
                {pathsDraft && sys && (
                  <>
                    <div className="settings-form-body">
                      <div className="settings-fields-grid">
                        {[
                          { key: 'embed_model_path', label: 'Embedding 模型目录 (EMBED_MODEL_PATH)' },
                          { key: 'cnas_db_dir', label: 'CNAS 能力向量库 (CNAS_DB_DIR)' },
                          { key: 'temperature_db_dir', label: '温度标准向量库 (TEMPERATURE_DB_DIR)' },
                          { key: 'general_cycle_db_dir', label: '通用周期向量库 (GENERAL_CYCLE_DB_DIR)' },
                          { key: 'huawei_cycle_db_dir', label: '华为周期向量库 (HUAWEI_CYCLE_DB_DIR)' },
                          { key: 'address_db_dir', label: '校准地点向量库 (ADDRESS_DB_DIR)' },
                          { key: 'local_pdf_dir', label: 'PDF 任务与 SQLite 目录 (LOCAL_PDF_DIR)' },
                          { key: 'local_md_dir', label: 'Markdown 缓存目录 (LOCAL_MD_DIR)' },
                          { key: 'local_json_dir', label: 'JSON 结构化目录 (LOCAL_JSON_DIR)' },
                          { key: 'final_reports_dir', label: '最终 Markdown 报告目录 (FINAL_REPORTS_DIR)' },
                          { key: 'reports_dir', label: '分项检查报告目录 (REPORTS_DIR)' },
                        ].map(item => {
                          const k = item.key as keyof SystemPathsSettings
                          const st = sys.path_status[item.key]
                          return (
                            <div className="settings-field" key={item.key}>
                              <label>
                                <span>{item.label}</span>
                                {renderPathBadge(st?.ready, st?.exists)}
                              </label>
                              <Input
                                value={pathsDraft[k]}
                                onChange={e => setPathsDraft({ ...pathsDraft, [k]: e.target.value })}
                              />
                              {st && <small>解析路径：{st.resolved}</small>}
                            </div>
                          )
                        })}
                      </div>
                    </div>
                    <div className="settings-actions">
                      <span className="settings-actions-hint">修改 Embedding 模型目录后会自动清理进程内模型缓存，下次核验按新路径加载</span>
                      <Button type="primary" icon={<SaveOutlined />} loading={savingPaths} onClick={savePathsConfig}>
                        保存路径配置
                      </Button>
                    </div>
                  </>
                )}
              </section>
            ),
          },
          {
            key: 'diagnostics',
            label: '本机部署诊断',
            children: (
              <div>
                <div className="settings-actions" style={{ borderTop: 0, marginTop: 0, padding: '0 0 14px' }}>
                  <span className="settings-actions-hint">用于新机器迁移完成后的快速环境自检（等效于运行 scripts/check_env.py）</span>
                  <Button icon={<ReloadOutlined />} loading={diagFetching} onClick={() => void refetchDiag()}>
                    重新检测环境
                  </Button>
                </div>

                {diag && (
                  <>
                    <div className="settings-diag-cards">
                      <div className="settings-diag-card">
                        <div className="settings-diag-card-top">
                          <span>Python 运行时</span>
                          <Tag color={diag.python.recommended_ok ? 'success' : 'warning'}>
                            {diag.python.recommended_ok ? '正常' : '版本偏低'}
                          </Tag>
                        </div>
                        <strong>Python {diag.python.version}</strong>
                        <small>{diag.python.executable}</small>
                      </div>

                      <div className="settings-diag-card">
                        <div className="settings-diag-card-top">
                          <span>PyTorch / GPU</span>
                          <Tag color={diag.torch.cuda_available ? 'success' : diag.torch.installed ? 'processing' : 'error'}>
                            {diag.torch.cuda_available ? 'CUDA 可用' : diag.torch.installed ? 'CPU 模式' : '未安装'}
                          </Tag>
                        </div>
                        <strong>{diag.torch.installed ? `Torch ${diag.torch.version}` : '未检测到 torch'}</strong>
                        <small>
                          {diag.torch.cuda_available
                            ? `${diag.torch.device_name}（${diag.torch.device_count} GPU）`
                            : '无可用 CUDA 设备，PDF 将按 CPU 或缓存模式运行'}
                        </small>
                      </div>

                      <div className="settings-diag-card">
                        <div className="settings-diag-card-top">
                          <span>MinerU & Embedding</span>
                          <Tag color={diag.mineru.installed && diag.embedding_model.ready ? 'success' : 'warning'}>
                            {diag.embedding_model.ready ? '模型就绪' : '缺少模型'}
                          </Tag>
                        </div>
                        <strong>MinerU: {diag.mineru.installed ? diag.mineru.version || '已安装' : '未安装'}</strong>
                        <small>Embedding: {diag.embedding_model.path}</small>
                      </div>

                      <div className="settings-diag-card">
                        <div className="settings-diag-card-top">
                          <span>配置与前端产物</span>
                          <Tag color={diag.env_config.env_exists && diag.frontend_build.ready ? 'success' : 'warning'}>
                            {diag.frontend_build.ready ? '生产包就绪' : '仅开发模式'}
                          </Tag>
                        </div>
                        <strong>
                          .env {diag.env_config.env_exists ? '已就绪' : '未创建'} · 前端 {diag.frontend_build.ready ? '已构建' : '未构建'}
                        </strong>
                        <small>
                          服务端密钥：{diag.env_config.has_server_api_key ? '已配置' : '未配置'} · 加密密钥：{diag.env_config.encryption_key_ready ? '已就绪' : '未初始化'}
                        </small>
                      </div>
                    </div>

                    <section className="panel settings-panel space-bottom">
                      <div className="section-title">
                        <h2>核心 Python 依赖检查</h2>
                      </div>
                      <div className="settings-deps-grid">
                        {diag.dependencies.map(dep => (
                          <Tag
                            key={dep.name}
                            color={dep.installed ? 'success' : 'error'}
                            icon={dep.installed ? <CheckCircleOutlined /> : undefined}
                          >
                            {dep.name}: {dep.installed ? '已安装' : '缺失'}
                          </Tag>
                        ))}
                      </div>
                    </section>

                    <section className="panel settings-panel">
                      <div className="section-title">
                        <h2>5 类向量知识库状态</h2>
                      </div>
                      <Table
                        rowKey="type"
                        pagination={false}
                        dataSource={diag.knowledge_bases}
                        columns={[
                          { title: '知识库', dataIndex: 'label' },
                          {
                            title: '状态',
                            render: (_, row) =>
                              row.usable ? (
                                <Tag color="success">可检索</Tag>
                              ) : row.available ? (
                                <Tag color="warning">目录存在但为空</Tag>
                              ) : (
                                <Tag color="error">缺失</Tag>
                              ),
                          },
                          { title: '条目数', dataIndex: 'count', render: val => val ?? '—' },
                          { title: '版本', dataIndex: 'version', render: val => val || '—' },
                          { title: '集合名', dataIndex: 'collection' },
                          { title: '最近同步', dataIndex: 'updated_at', render: val => (val ? formatDate(val) : '—') },
                        ]}
                      />
                    </section>
                  </>
                )}
              </div>
            ),
          },
        ]}
      />
    </div>
  )
}
