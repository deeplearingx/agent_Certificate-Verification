import { memo, useCallback, useRef, useState } from 'react'
import { Alert, Button, Skeleton } from 'antd'
import { Document, Page, pdfjs } from 'react-pdf'
import 'react-pdf/dist/Page/TextLayer.css'
import 'react-pdf/dist/Page/AnnotationLayer.css'
import './pdf-preview.css'

pdfjs.GlobalWorkerOptions.workerSrc = new URL('pdfjs-dist/build/pdf.worker.min.mjs', import.meta.url).toString()

// Keep report queries and review-form edits from updating the PDF viewer.
export default memo(function PdfPreview({ taskId, filename }: { taskId: string; filename?: string }) {
  const [page, setPage] = useState(1)
  const [numPages, setNumPages] = useState(0)
  const [width, setWidth] = useState<number | null>(null)
  const observer = useRef<ResizeObserver | null>(null)

  const setContainer = useCallback((element: HTMLDivElement | null) => {
    observer.current?.disconnect()
    observer.current = null
    if (!element) return

    observer.current = new ResizeObserver(([entry]) => {
      // contentRect already excludes padding and the reserved scrollbar gutter.
      const nextWidth = Math.min(Math.floor(entry.contentRect.width), 720)
      if (nextWidth > 0) setWidth(current => current === nextWidth ? current : nextWidth)
    })
    observer.current.observe(element)
  }, [])

  const onLoadSuccess = useCallback(({ numPages: count }: { numPages: number }) => {
    setNumPages(count)
  }, [])

  return <section className="panel pdf-panel">
    <div className="section-title"><div><h2>证书原文</h2><p title={filename}>按页浏览{filename ? ` · ${filename}` : '上传的 PDF'}</p></div>
      <div className="pdf-tools">
        <Button size="small" disabled={page <= 1} onClick={() => setPage(value => value - 1)}>上一页</Button>
        <span>第 {page} / {numPages || '—'} 页</span>
        <Button size="small" disabled={!numPages || page >= numPages} onClick={() => setPage(value => value + 1)}>下一页</Button>
      </div>
    </div>
    <div className="pdf-view" ref={setContainer}>
      {width !== null ? <Document
        file={`/api/v1/tasks/${taskId}/pdf`}
        loading={<Skeleton />}
        error={<Alert type="error" message="PDF 加载失败，请尝试在新窗口打开" />}
        onLoadSuccess={onLoadSuccess}
      >
        <Page pageNumber={page} width={width} loading={<Skeleton />} />
      </Document> : <Skeleton />}
    </div>
  </section>
})
