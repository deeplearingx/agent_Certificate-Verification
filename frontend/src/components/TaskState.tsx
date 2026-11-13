import { Tag } from 'antd'
import { statusLabel, type TaskStatus } from '../api'

const colors: Record<TaskStatus, string> = { pending: 'default', running: 'processing', completed: 'success', failed: 'error', cancelled: 'default', cancelling: 'warning' }
export default function TaskState({ status }: { status: TaskStatus }) { return <Tag color={colors[status]}>{statusLabel[status]}</Tag> }
