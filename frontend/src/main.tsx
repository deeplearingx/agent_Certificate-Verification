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
      colorPrimary: '#a82932', colorPrimaryHover: '#bd3540', colorPrimaryActive: '#8d2029',
      colorText: '#202c31', colorTextSecondary: '#5b686c', colorBorder: '#d9dedc',
      colorBgLayout: '#f3f4f1', colorBgContainer: '#ffffff', borderRadius: 4,
      fontSize: 15,
      fontFamily: '"Microsoft YaHei", "PingFang SC", "Noto Sans CJK SC", system-ui, sans-serif',
    } }}>
      <QueryClientProvider client={queryClient}><BrowserRouter><App /></BrowserRouter></QueryClientProvider>
    </ConfigProvider>
  </React.StrictMode>,
)
