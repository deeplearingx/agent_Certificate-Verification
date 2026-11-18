import { useState } from 'react'
import { Alert, Button, Empty, Input, Modal, Table, Tooltip, message } from 'antd'
import { DeleteOutlined, ExclamationCircleOutlined, SearchOutlined } from '@ant-design/icons'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Link } from 'react-router'
import { api, formatDate, type AnalyticsOutcome, type Task } from '../api'
import TaskState from '../components/TaskState'
import { outcomes } from '../verification'

const reviewLabels: Record<string, string> = { confirmed: '已确认', rejected: '已驳回', needs_followup: '待补充' }
const activeStatuses = new Set(['pending', 'running', 'cancelling'])
const isDeletable = (task: Task) => !activeStatuses.has(task.status)

export default function RecordsPage() {
  const [search, setSearch] = useState('')
  const [keyword, setKeyword] = useState('')
  const [page, setPage] = useState(1)
  const [selected, setSelected] = useState<string[]>([])
  const queryClient = useQueryClient()
  const { data, error, isFetching } = useQuery({ queryKey: ['records', keyword, page], queryFn: () => api.tasks(keyword, 20, (page - 1) * 20), refetchInterval: 10000 })

  const remove = async (ids: string[]) => {
    try {
      const result = await api.deleteTasks(ids)
      message.success(`已删除 ${result.deleted.length} 条核验记录`)
      setSelected(current => current.filter(id => !result.deleted.includes(id)))
      if (page > 1 && (data?.items.length ?? 0) <= result.deleted.length) setPage(page - 1)
      queryClient.invalidateQueries({ queryKey: ['records'] })
    } catch (cause) { message.error((cause as Error).message) }
  }

  const confirmRemove = (ids: string[]) => {
    const single = ids.length === 1 ? data?.items.find(item => item.task_id === ids[0]) : undefined
    Modal.confirm({
      icon: <ExclamationCircleOutlined style={{ color: '#b3402f' }} />,
      title: single ? '删除这条核验记录？' : `删除选中的 ${ids.length} 条核验记录？`,
      content: <div className="delete-confirm">
        {single && <p>证书：<strong>{single.certificate_no || single.filename}</strong></p>}
        <p>核验记录、核验结果、报告和上传的证书文件会一起删除，删除后无法恢复。</p>
      </div>,
      okText: '删除', okButtonProps: { danger: true }, cancelText: '取消',
      onOk: () => remove(ids),
    })
  }
  return <div className="page records-page">
    <div className="page-heading compact-heading"><div className="heading-inline"><h1>证书记录</h1><p>检索历史任务，打开原文与核验报告</p></div><Link to="/workbench/upload"><Button type="primary">上传证书</Button></Link></div>
    <section className="panel records-panel"><div className="toolbar records-toolbar"><Input allowClear prefix={<SearchOutlined />} placeholder="搜索文件名、证书编号或任务编号" value={search} onChange={event => setSearch(event.target.value)} onPressEnter={() => { setKeyword(search); setPage(1) }} onClear={() => { setKeyword(''); setPage(1) }} /><Button onClick={() => { setKeyword(search); setPage(1) }}>搜索</Button>
      <div className="records-toolbar-actions">
        {selected.length > 0 && <span className="records-selection">已选 {selected.length} 项<Button type="link" size="small" onClick={() => setSelected([])}>取消选择</Button></span>}
        <Button danger={selected.length > 0} icon={<DeleteOutlined />} disabled={!selected.length} onClick={() => confirmRemove(selected)}>{selected.length ? `删除所选（${selected.length}）` : '批量删除'}</Button>
      </div></div>
      {error && <Alert type="error" showIcon message={(error as Error).message} className="space-bottom" />}
      <Table<Task> loading={isFetching} rowKey="task_id" dataSource={data?.items || []} locale={{ emptyText: <Empty description="没有找到证书记录" /> }}
        rowSelection={{
          selectedRowKeys: selected,
          onChange: keys => setSelected(keys as string[]),
          getCheckboxProps: task => ({ disabled: !isDeletable(task) }),
        }}
        pagination={{ current: page, pageSize: 20, total: data?.total || 0, showSizeChanger: false, onChange: setPage }} columns={[
        { title: '证书编号', dataIndex: 'certificate_no', render: (value, task) => <Link className="file-link" to={`/workbench/records/${task.task_id}`}>{value || '未识别编号'}</Link> },
        { title: '核验结论', dataIndex: 'outcome', render: (value: AnalyticsOutcome | undefined) => { const outcome = outcomes[value ?? 'UNKNOWN'] ?? outcomes.UNKNOWN; return <span className="record-outcome" style={{ color: outcome.color, background: outcome.color + '14' }}>{outcome.label}</span> } },
        { title: '提交时间', dataIndex: 'created_at', render: formatDate, responsive: ['lg'] },
        { title: '任务状态', dataIndex: 'status', render: status => <TaskState status={status} /> },
        { title: '人工处理', dataIndex: 'review_status', render: value => value ? reviewLabels[value] || value : '未处理', responsive: ['lg'] },
        { title: '操作', render: (_, task) => <span className="task-actions record-actions">
          <Link to={`/workbench/records/${task.task_id}`}>查看详情</Link>
          {isDeletable(task) && <Tooltip title="删除这条核验记录">
            <Button className="record-delete" type="text" size="small" icon={<DeleteOutlined />} aria-label={`删除 ${task.filename}`} onClick={() => confirmRemove([task.task_id])} />
          </Tooltip>}
        </span> },
      ]} />
    </section>
  </div>
}
