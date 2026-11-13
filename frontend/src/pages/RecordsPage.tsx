import { useState } from 'react'
import { Alert, Button, Empty, Input, Table } from 'antd'
import { SearchOutlined } from '@ant-design/icons'
import { useQuery } from '@tanstack/react-query'
import { Link } from 'react-router'
import { api, formatDate, type Task } from '../api'
import TaskState from '../components/TaskState'

const reviewLabels: Record<string, string> = { confirmed: '已确认', rejected: '已驳回', needs_followup: '待补充' }

export default function RecordsPage() {
  const [search, setSearch] = useState('')
  const [keyword, setKeyword] = useState('')
  const [page, setPage] = useState(1)
  const { data, error, isFetching } = useQuery({ queryKey: ['records', keyword, page], queryFn: () => api.tasks(keyword, 20, (page - 1) * 20), refetchInterval: 10000 })
  return <div className="page records-page">
    <div className="page-heading compact-heading"><div className="heading-inline"><h1>证书记录</h1><p>检索历史任务，打开原文与核验报告</p></div><Link to="/workbench/upload"><Button type="primary">上传证书</Button></Link></div>
    <section className="panel records-panel"><div className="toolbar"><Input allowClear prefix={<SearchOutlined />} placeholder="搜索文件名或任务编号" value={search} onChange={event => setSearch(event.target.value)} onPressEnter={() => { setKeyword(search); setPage(1) }} onClear={() => { setKeyword(''); setPage(1) }} /><Button onClick={() => { setKeyword(search); setPage(1) }}>搜索</Button></div>
      {error && <Alert type="error" showIcon message={(error as Error).message} className="space-bottom" />}
      <Table<Task> loading={isFetching} rowKey="task_id" dataSource={data?.items || []} locale={{ emptyText: <Empty description="没有找到证书记录" /> }} pagination={{ current: page, pageSize: 20, total: data?.total || 0, showSizeChanger: false, onChange: setPage }} columns={[
        { title: '文件名', dataIndex: 'filename', render: (name, task) => <Link className="file-link" to={`/workbench/records/${task.task_id}`}>{name}</Link> },
        { title: '提交时间', dataIndex: 'created_at', render: formatDate, responsive: ['md'] },
        { title: '任务状态', dataIndex: 'status', render: status => <TaskState status={status} /> },
        { title: '人工处理', dataIndex: 'review_status', render: value => value ? reviewLabels[value] || value : '未处理', responsive: ['lg'] },
        { title: '操作', render: (_, task) => <Link to={`/workbench/records/${task.task_id}`}>查看详情</Link> },
      ]} />
    </section>
  </div>
}
