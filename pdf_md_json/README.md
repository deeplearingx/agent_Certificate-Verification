# PDF → MD → JSON 解析工具

本目录包含了从 PDF 到 MD 再到 JSON 的完整解析工具链，用于校准证书的结构化数据提取。

## 快速开始

如果您是第一次使用，推荐按以下步骤操作：

```bash
# 1. 查看使用示例
python example_usage.py

# 2. 转换单个 PDF 文件
python pdf_to_json_pipeline.py --pdf path/to/your.pdf

# 3. 批量转换文件夹中的 PDF
python pdf_to_json_pipeline.py --pdf_dir local_pdf
```

## 目录结构

```
pdf_md_json/
├── paddleocr_pdf.py          # PDF 解析工具（使用 PaddleOCRVL）
├── parse_local_md_to_json.py # MD → JSON 解析工具
├── pdf_to_json_pipeline.py   # 整合流水线脚本（自动 PDF→MD→JSON）
├── test_pipeline.py          # 测试脚本
├── example_usage.py          # 使用示例（推荐先看这个）
└── README.md                  # 本文档
```

## 工具说明

### 1. paddleocr_pdf.py - PDF 解析工具

**功能**：使用 PaddleOCRVL 将 PDF 文件转换为 Markdown 和 JSON 格式。

**依赖**：
- paddleocr
- pdfplumber
- pillow

**主要函数**：

- `pdf_to_images(pdf_path, output_dir=None)`
  - 将 PDF 页面转换为高分辨率图像（300 DPI）
  - 返回图像路径列表

- `parse_pdf_with_paddleocrvl(pdf_path, output_dir=None)`
  - 使用 PaddleOCRVL 解析 PDF
  - 自动保存为 .md 和 .json 格式

**使用方法**：
```bash
# 解析整个文件夹
python paddleocr_pdf.py --pdf_dir local_pdf --output_dir paddleocr_output

# 解析单个文件
python paddleocr_pdf.py --pdf path/to/file.pdf
```

---

### 2. parse_local_md_to_json.py - MD → JSON 解析工具

**功能**：将 Markdown 格式的校准证书解析为结构化 JSON 数据。

**核心特性**：
- 字段名映射与标准化
- 数学公式格式的温湿度解析
- CNAS 标识识别
- HTML 表格解析
- 证书结论提取

**主要模块**：

#### 字段配置
- `FIELD_MAPPING`：统一输出字段名（中英文映射）
- `LABEL_PATTERNS`：支持多种标签格式的正则表达式

#### 辅助函数
- `normalize_field_name()`：字段名标准化
- `extract_value_by_patterns()`：多模式匹配提取值
- `extract_chinese_name()`：提取中文姓名

#### 专业解析函数
- `extract_cnas_info()`：CNAS 信息提取（优化版）
- `extract_temperature()`：温度解析（支持数学公式）
- `extract_humidity()`：湿度解析（支持数学公式）
- `extract_certificate_specs()`：校准依据标准提取
- `extract_conclusion()`：证书结论提取

#### HTML 表格解析
- `TableCellParser`：HTML 表格单元格解析器
- `parse_table_cells()`：解析 HTML 表格为二维列表
- `parse_table_to_rows()`：表格数据转换为行格式

#### MD 文件处理
- `split_md_to_blocks()`：将 MD 切分为章节块
- `is_skip_block()`：判断是否跳过特定块（说明、备注等）
- `extract_meta_generic()`：通用格式解析
- `parse_md_to_json()`：主解析函数

**输出 JSON 格式**：
```json
{
  "properties": {
    "证书列表": {
      "items": {
        "properties": {
          "证书编号": "2GB24013527-0009",
          "委托单位": "工业和信息化部电子第五研究所...",
          "仪器名称": "采集回放仪",
          "型号规格": "RPS100",
          "温度": "25℃",
          "湿度": "45%",
          "是否CNAS": "是",
          "结论": "所校准项目符合技术要求",
          ...
        }
      }
    }
  },
  "依据参数_中间数据": [
    {
      "测量值": "2 参考频率(Reference Frequency)",
      "数据明细": { ... }
    },
    ...
  ]
}
```

**使用方法**：
```bash
# 解析 local_md 文件夹中的所有 MD 文件
python parse_local_md_to_json.py
```

---

### 3. pdf_to_json_pipeline.py - 整合流水线脚本

**功能**：自动完成 PDF → MD → JSON 的完整转换流程，集成了上述两个工具的功能。

**主要函数**：

- `pdf_to_json_single(pdf_path, output_dir=None, keep_intermediate=True)`
  - 转换单个 PDF 文件为 JSON
  - 可选是否保留中间 MD 文件
  - 返回解析结果 JSON 数据

- `pdf_to_json_batch(pdf_dir, output_dir=None, keep_intermediate=True)`
  - 批量转换文件夹中的所有 PDF 文件
  - 显示转换统计信息
  - 返回转换结果统计

**使用方法**：
```bash
# 转换单个 PDF 文件
python pdf_to_json_pipeline.py --pdf path/to/file.pdf --output_dir output

# 批量转换文件夹中的 PDF
python pdf_to_json_pipeline.py --pdf_dir local_pdf --output_dir output

# 转换后不保留中间 MD 文件
python pdf_to_json_pipeline.py --pdf file.pdf --no_keep_md
```

---

### 4. test_pipeline.py - 测试脚本

**功能**：测试整合流水线的功能。

**使用方法**：
```bash
python test_pipeline.py
```

---

## 工作流程

```
PDF 文件
   ↓
[paddleocr_pdf.py] → PDF → 图像 → PaddleOCRVL 解析
   ↓
MD 文件（含 HTML 表格）
   ↓
[parse_local_md_to_json.py] → 字段提取 + 表格解析
   ↓
JSON 结构化数据
```

---

## 关键技术亮点

### 1. 数学公式解析
支持解析 LaTeX 数学公式格式的温湿度：
- `$(25.5\sim25.8)^\circ\mathrm{C}` → `25℃`
- `$(45\sim80)\%` → `45%`

### 2. CNAS 识别优化
避免将"非CNAS认可范围的技术依据"误判为非CNAS证书。

### 3. 结论提取优化
避免将"合格评定活动"误识别为结论"合格"。

### 4. 多格式支持
- 中英文标签同时支持
- 多种日期格式
- HTML 表格自动解析

---

## 解析准确率

根据实际测试：
- **元数据准确率**：85.7% - 92.9%
- **表格数据**：100% 解析成功
- **关键字段**：证书编号、委托单位、仪器信息等 100% 准确

---

## 依赖安装

```bash
pip install paddleocr pdfplumber pillow
```

---

## 相关文件

- `../compare_md_json.py`：MD 与 JSON 对比工具
- `../local_md/`：MD 文件存放目录
- `../local_json/`：JSON 输出目录
- `../local_pdf/`：原始 PDF 文件目录
