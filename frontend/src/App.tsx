import { lazy, Suspense, useState } from 'react'
import { Button, Layout, Menu, Skeleton } from 'antd'
import { BarChartOutlined, BookOutlined, FileTextOutlined, MenuFoldOutlined, MenuUnfoldOutlined, SettingOutlined, UploadOutlined } from '@ant-design/icons'
import { Link, Navigate, Route, Routes, useLocation } from 'react-router'
const OverviewPage = lazy(() => import('./pages/OverviewPage'))
const UploadPage = lazy(() => import('./pages/UploadPage'))
const RecordsPage = lazy(() => import('./pages/RecordsPage'))
const DetailPage = lazy(() => import('./pages/DetailPage'))
const KnowledgePage = lazy(() => import('./pages/KnowledgePage'))
const SettingsPage = lazy(() => import('./pages/SettingsPage'))

const { Header, Sider, Content } = Layout

export default function App() {
  const location = useLocation()
  const [collapsed, setCollapsed] = useState(false)
  const isOverview = location.pathname === '/overview'
  const selected = location.pathname.startsWith('/workbench/records/') ? '/workbench/records' : location.pathname
  return <Layout className="app-shell">
    <Header className="topbar">
      <Link to="/overview" className="brand" aria-label="校准证书智能核验系统首页">
        <span className="brand-rule" aria-hidden="true" />
        <span className="brand-copy"><strong>校准证书智能核验系统</strong></span>
      </Link>
      <nav className="topnav" aria-label="主导航">
        <Link className={isOverview ? 'active' : ''} to="/overview"><BarChartOutlined /> 数据总览</Link>
        <Link className={!isOverview ? 'active' : ''} to="/workbench/upload">核验工作台</Link>
      </nav>
    </Header>
    <Layout>
      {!isOverview && <Sider width={218} collapsedWidth={70} collapsed={collapsed} theme="light" className="sidebar">
        <div className="sidebar-heading">{!collapsed && <span>工作台</span>}<Button type="text" aria-label={collapsed ? '展开侧栏' : '收起侧栏'} icon={collapsed ? <MenuUnfoldOutlined /> : <MenuFoldOutlined />} onClick={() => setCollapsed(!collapsed)} /></div>
        <Menu selectedKeys={[selected]} mode="inline" items={[
          { key: '/workbench/upload', icon: <UploadOutlined />, label: <Link to="/workbench/upload">任务上传</Link> },
          { key: '/workbench/records', icon: <FileTextOutlined />, label: <Link to="/workbench/records">证书记录</Link> },
          { key: '/workbench/knowledge', icon: <BookOutlined />, label: <Link to="/workbench/knowledge">知识库</Link> },
          { key: '/workbench/settings', icon: <SettingOutlined />, label: <Link to="/workbench/settings">系统设置</Link> },
        ]} />
      </Sider>}
      <Content className="content"><Suspense fallback={<div className="page"><Skeleton active /></div>}><Routes>
        <Route path="/" element={<Navigate to="/overview" replace />} />
        <Route path="/overview" element={<OverviewPage />} />
        <Route path="/workbench/upload" element={<UploadPage />} />
        <Route path="/workbench/records" element={<RecordsPage />} />
        <Route path="/workbench/records/:id" element={<DetailPage />} />
        <Route path="/workbench/knowledge" element={<KnowledgePage />} />
        <Route path="/workbench/settings" element={<SettingsPage />} />
        <Route path="*" element={<Navigate to="/overview" replace />} />
      </Routes></Suspense></Content>
    </Layout>
  </Layout>
}
