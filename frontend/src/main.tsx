import React from 'react'
import ReactDOM from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { ConfigProvider } from 'antd'
import zhCN from 'antd/locale/zh_CN'
import { BrowserRouter } from 'react-router'
import App from './App'
import './styles.css'
import './review.css'
import './checks.css'
import './theme.css'

const queryClient = new QueryClient({ defaultOptions: { queries: { retry: 1, refetchOnWindowFocus: false } } })

ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <ConfigProvider locale={zhCN} theme={{ token: {
      colorPrimary: '#0e6977', colorPrimaryHover: '#167d8b', colorPrimaryActive: '#0b5360',
      colorText: '#1a3042', colorTextSecondary: '#526575', colorBorder: '#dce1e6',
      colorBgLayout: '#f3f4f6', colorBgContainer: '#ffffff', borderRadius: 6,
      fontSize: 15,
      fontFamily: '"Microsoft YaHei", "PingFang SC", "Noto Sans CJK SC", system-ui, sans-serif',
    } }}>
      <QueryClientProvider client={queryClient}><BrowserRouter><App /></BrowserRouter></QueryClientProvider>
    </ConfigProvider>
  </React.StrictMode>,
)
