const fs = require('fs');
const path = require('path');
const {
  Document, Packer, Paragraph, TextRun, Table, TableRow, TableCell,
  Header, Footer, AlignmentType, LevelFormat, HeadingLevel,
  BorderStyle, WidthType, ShadingType, PageNumber, PageBreak, TabStopType, TabStopPosition
} = require('docx');

// ---------------- helpers ----------------
const FONT = 'Microsoft YaHei';

function p(text, opts = {}) {
  return new Paragraph({
    spacing: { after: 80, line: 320 },
    ...opts,
    children: [new TextRun({ text, font: FONT, size: 22, ...opts.run })]
  });
}

function h1(text) {
  return new Paragraph({
    heading: HeadingLevel.HEADING_1,
    spacing: { before: 320, after: 200 },
    children: [new TextRun({ text, font: FONT, size: 36, bold: true })]
  });
}
function h2(text) {
  return new Paragraph({
    heading: HeadingLevel.HEADING_2,
    spacing: { before: 240, after: 160 },
    children: [new TextRun({ text, font: FONT, size: 30, bold: true })]
  });
}
function h3(text) {
  return new Paragraph({
    heading: HeadingLevel.HEADING_3,
    spacing: { before: 200, after: 120 },
    children: [new TextRun({ text, font: FONT, size: 26, bold: true })]
  });
}

function bullet(text, level = 0) {
  return new Paragraph({
    numbering: { reference: 'bullets', level },
    spacing: { after: 60, line: 300 },
    children: [new TextRun({ text, font: FONT, size: 22 })]
  });
}

function code(text) {
  const lines = text.split('\n');
  return lines.map(line => new Paragraph({
    spacing: { after: 0, line: 280 },
    shading: { type: ShadingType.CLEAR, fill: 'F4F4F4' },
    children: [new TextRun({ text: line || ' ', font: 'Consolas', size: 20 })]
  }));
}

const BORDER = { style: BorderStyle.SINGLE, size: 4, color: '999999' };
const BORDERS = { top: BORDER, bottom: BORDER, left: BORDER, right: BORDER };

function cell(text, opts = {}) {
  const isHeader = opts.header;
  return new TableCell({
    borders: BORDERS,
    width: { size: opts.width, type: WidthType.DXA },
    shading: isHeader ? { type: ShadingType.CLEAR, fill: 'D5E8F0' } : undefined,
    margins: { top: 80, bottom: 80, left: 120, right: 120 },
    children: [new Paragraph({
      alignment: opts.align || AlignmentType.LEFT,
      children: [new TextRun({ text: text || '', font: FONT, size: 20, bold: isHeader })]
    })]
  });
}

function makeTable(headers, rows, colWidths) {
  const total = colWidths.reduce((a, b) => a + b, 0);
  const headerRow = new TableRow({
    tableHeader: true,
    children: headers.map((h, i) => cell(h, { header: true, width: colWidths[i], align: AlignmentType.CENTER }))
  });
  const dataRows = rows.map(r => new TableRow({
    children: r.map((v, i) => cell(v, { width: colWidths[i] }))
  }));
  return new Table({
    width: { size: total, type: WidthType.DXA },
    columnWidths: colWidths,
    rows: [headerRow, ...dataRows]
  });
}

// flow box for ASCII-like flowchart using tables
function flowBox(text, fill = 'E8F0FA') {
  return new TableRow({
    children: [new TableCell({
      borders: BORDERS,
      width: { size: 8000, type: WidthType.DXA },
      shading: { type: ShadingType.CLEAR, fill },
      margins: { top: 100, bottom: 100, left: 120, right: 120 },
      children: [new Paragraph({
        alignment: AlignmentType.CENTER,
        children: [new TextRun({ text, font: FONT, size: 22, bold: true })]
      })]
    })]
  });
}
function flowArrow() {
  return new TableRow({
    children: [new TableCell({
      borders: { top: { style: BorderStyle.NONE, size: 0, color: 'FFFFFF' }, bottom: { style: BorderStyle.NONE, size: 0, color: 'FFFFFF' }, left: { style: BorderStyle.NONE, size: 0, color: 'FFFFFF' }, right: { style: BorderStyle.NONE, size: 0, color: 'FFFFFF' } },
      width: { size: 8000, type: WidthType.DXA },
      children: [new Paragraph({
        alignment: AlignmentType.CENTER,
        spacing: { after: 0 },
        children: [new TextRun({ text: '↓', font: FONT, size: 24, bold: true })]
      })]
    })]
  });
}
function flowChart(boxes) {
  const rows = [];
  boxes.forEach((b, i) => {
    rows.push(flowBox(b.text, b.fill));
    if (i < boxes.length - 1) rows.push(flowArrow());
  });
  return new Table({
    width: { size: 8000, type: WidthType.DXA },
    columnWidths: [8000],
    rows,
    alignment: AlignmentType.CENTER
  });
}

// ---------------- content ----------------
const children = [];

// 封面
children.push(new Paragraph({
  alignment: AlignmentType.CENTER,
  spacing: { before: 2400, after: 240 },
  children: [new TextRun({ text: '智能化校准证书核验系统', font: FONT, size: 56, bold: true })]
}));
children.push(new Paragraph({
  alignment: AlignmentType.CENTER,
  spacing: { after: 240 },
  children: [new TextRun({ text: '需求文档（简明版）', font: FONT, size: 40, bold: true, color: '2E75B6' })]
}));
children.push(new Paragraph({
  alignment: AlignmentType.CENTER,
  spacing: { before: 600 },
  children: [new TextRun({ text: '版本：v1.0    日期：2026-06', font: FONT, size: 24 })]
}));
children.push(new Paragraph({
  alignment: AlignmentType.CENTER,
  children: [new TextRun({ text: '基于 LangChain / LangGraph 主线', font: FONT, size: 24 })]
}));
children.push(new Paragraph({ children: [new PageBreak()] }));

// 1. 项目简介
children.push(h1('一、项目简介'));
children.push(p('本系统用于对 CNAS 校准证书 PDF 文件进行自动化合规核验。系统读取 PDF 证书并提取结构化字段，结合知识库（向量数据库）进行环境、地点、周期、参数等多维度核验，最终输出可追溯的 Markdown 核验报告。'));
children.push(p('核心价值：替代人工核验大部分机械性比较工作，给出 PASS / FAIL / REVIEW / ERROR 四种判定，并保留证据用于人工复核。'));

children.push(h2('1.1 输入与输出'));
children.push(p('输入：'));
children.push(bullet('CNAS 校准证书 PDF（如 1GA25010883-0005.pdf）'));
children.push(bullet('知识库：CNAS 能力库、温湿度库、地址库、周期库'));
children.push(bullet('AppConfig 配置（API Key、模型、路径、阈值）'));
children.push(p('输出：'));
children.push(bullet('local_md/<编号>.md：PDF → Markdown'));
children.push(bullet('local_json/<编号>.json：结构化字段与参数表'));
children.push(bullet('final_reports/Report_<编号>.md：最终核验报告'));

// 2. 整体流程
children.push(h1('二、整体业务流程'));
children.push(p('系统采用 LangGraph 编排，串联解析、检索、核验、报告生成。主流程如下：'));
children.push(flowChart([
  { text: 'PDF 上传 / 任务创建', fill: 'D5E8F0' },
  { text: 'PDF → Markdown 解析', fill: 'E8F0FA' },
  { text: 'Markdown → JSON 结构化', fill: 'E8F0FA' },
  { text: '完整性核验（字段是否齐全）', fill: 'FFF4D5' },
  { text: '基础核验：环境 / 地点 / 周期（并行）', fill: 'FFF4D5' },
  { text: '参数核验（按仪器类型分流）', fill: 'FFF4D5' },
  { text: '聚合 Markdown 报告 → 下发 / 下载', fill: 'D5F0D5' }
]));
children.push(p('关键设计：'));
children.push(bullet('非 CNAS 证书在完整性核验后提前跳过，生成解释性报告。'));
children.push(bullet('任一核验失败不会中断流程，最终报告仍能生成。'));
children.push(bullet('所有模块统一使用 PASS / FAIL / REVIEW / ERROR 四态。'));

// 3. 模块需求归纳
children.push(h1('三、模块需求归纳'));
children.push(p('系统共划分为八个模块，按职责拆分，便于分工与验收：'));
children.push(makeTable(
  ['编号', '模块', '职责', '关键产出'],
  [
    ['1', 'PDF 解析', '将 PDF 转 Markdown 再转 JSON，保留基础字段与参数表', 'local_md / local_json'],
    ['2', 'RAG 向量库', '维护 CNAS、温湿度、地址、周期等向量库，提供可解释检索', 'Document + diagnostic'],
    ['3', '基础核验', '完整性 / 环境 / 地点 / 周期四类合规检查', 'Markdown 报告片段'],
    ['4', '参数核验', '核验测量范围、误差、不确定度是否落在能力库内', '参数核验 Markdown 表格'],
    ['5', 'LangGraph 编排', '串联各节点，统一状态、错误捕获、报告 fallback', 'final_reports/*.md'],
    ['6', 'API / 前端', '上传 PDF、查询任务、下载报告', 'FastAPI 接口 / Streamlit UI'],
    ['7', '配置与运行', '管理 API Key、向量库路径、批处理参数', 'AppConfig'],
    ['8', '测试与验收', '主链路、解析、RAG、规则、报告格式回归测试', 'pytest 套件']
  ],
  [800, 1500, 4000, 1700]
));

children.push(h2('3.1 模块间交接关系'));
children.push(makeTable(
  ['上游', '下游', '交付物', '重点要求'],
  [
    ['PDF 解析', '基础核验', 'JSON 基础字段', '字段稳定、缺失可识别'],
    ['PDF 解析', '参数核验', '参数表 + contract + meta', '原始字段可追溯'],
    ['RAG', '环境核验', '温湿度要求', '来源与距离可解释'],
    ['RAG', '地点核验', '地址匹配结果', '能区分查不到 vs 库异常'],
    ['RAG', '周期核验', '周期要求', '支持通用与特殊库'],
    ['RAG', '参数核验', 'CNAS 能力候选', '同规程、能力项、范围、误差、U 完整'],
    ['核验模块', '报告生成', 'Markdown 片段', '状态统一可读']
  ],
  [1500, 1500, 3000, 2000]
));

// 4. 基础核验
children.push(new Paragraph({ children: [new PageBreak()] }));
children.push(h1('四、基础核验详解'));
children.push(p('基础核验包括完整性、环境、地点、周期四类，依赖 JSON 字段和向量库检索。'));

children.push(h2('4.1 基础字段完整性核验'));
children.push(p('完整性核验是整个核验链路的入口闸门，回答两件事：'));
children.push(bullet('该证书是否为 CNAS 认可证书（非 CNAS 提前跳过）。'));
children.push(bullet('关键字段是否齐全、是否有乱码 / 空值 / "N/A"，是否符合 CNAS-CL01 对环境条件的强制要求。'));

children.push(h3('① 必查字段清单'));
children.push(makeTable(
  ['分组', '字段', '缺失/异常的处理'],
  [
    ['CNAS 标识', 'CNAS / 是否CNAS / 认可实验室', '明确为"否/No/FALSE" → 提前跳过；未知 → 继续后续核验'],
    ['被测仪器', '仪器名称、型号规格、制造商、机身号/序列号、管理号', '缺失或乱码 → REVIEW（不直接 FAIL）'],
    ['委托方', '委托单位、委托方地址', '缺失 → REVIEW'],
    ['环境条件', '温度、相对湿度', '缺失 / "N/A" / 无单位 → FAIL（按 CNAS-CL01 视为致命缺陷）'],
    ['日期与周期', '接收日期、校准日期、签发日期、建议校准周期', '缺失 → REVIEW；日期格式无法解析 → ERROR'],
    ['依据', '校准依据（JJG / JJF / GJB ...）', '缺失或空数组 → REVIEW；无法解析规程号 → ERROR'],
    ['证书编号', '证书编号', '缺失 → REVIEW']
  ],
  [1500, 3500, 4360]
));

children.push(h3('② 三类核查规则'));
children.push(p('完整性核验同时执行规则函数与 LLM 语义核验（来源：langchain_app/checks/integrity.py）：'));
children.push(bullet('完整性：字段是否有乱码、空值或 "N/A"。'));
children.push(bullet('一致性：仪器名称 / 型号 / 制造商三者逻辑匹配（例如 Keysight 33511B 是合理组合）。'));
children.push(bullet('致命缺陷：温度和相对湿度按 CNAS-CL01 为必备，缺失或无单位则强制 FAIL，并在建议栏标注"严重不符合：环境数据缺失"。'));

children.push(h3('③ CNAS 阻断逻辑'));
children.push(...code(
`CNAS 字段值
  ∈ {"否", "No", "FALSE"}     → 跳过后续所有核验，仅生成跳过说明报告
  ∈ {"是", "Yes", "TRUE"}     → 进入完整性核验
  缺失 / "N/A" / 未知         → 继续后续流程，不静默判 FAIL`));
children.push(p('跳过报告中应包含证书文件名、证书编号、CNAS 字段原值和跳过原因，便于人工复核。'));

children.push(h3('④ 输出报告结构'));
children.push(p('完整性核验输出 Markdown 报告，固定五节：'));
children.push(...code(
`# 校准证书完整性核验报告
**证书文件**、**是否CNAS**

## 一、被测仪器信息   （仪器名称 / 型号 / 制造厂 / 机身号 / 管理号 / 委托单位 / 证书编号）
## 二、环境条件       （温度 / 相对湿度）
## 三、报告周期与依据 （建议校准周期 / 校准依据列表）
## 四、语义合理性核验 （LLM 输出字段核验表格：字段名 | 内容 | 核验结果 | 建议）
## 五、综合结论       （[完成] 信息完整 / [警告] 数据不完整）`));

children.push(h3('⑤ 状态口径'));
children.push(makeTable(
  ['状态', '触发条件'],
  [
    ['PASS', '所有必查字段非空、非 "N/A"，CNAS 标记为"是"，温湿度带单位'],
    ['FAIL', 'CNAS 明确为"否"（提前跳过路径）；或温/湿度缺失 / 无单位（致命缺陷）'],
    ['REVIEW', '非环境类字段缺失、乱码、仪器名称与型号语义不一致、LLM 不可用'],
    ['ERROR', 'JSON 结构损坏无法解析、日期格式完全不可识别、规程号无法解析']
  ],
  [1200, 7160]
));
children.push(p('注意：当前实现对非环境字段缺失统一标 "[警告] 数据不完整"，后续需统一映射为 REVIEW。'));

children.push(h2('4.2 环境条件核验'));
children.push(p('比较对象：'));
children.push(...code(
`证书温度 / 相对湿度
  vs
温湿度知识库的 温度要求 / 湿度要求 / 最大温差

证书首页温湿度
  vs
证书内页温湿度  （一致性比较）`));
children.push(p('关键规则：'));
children.push(bullet('单值或区间均须落在 KB 范围内；区间应整体合规。'));
children.push(bullet('KB 给出最大温差时，区间差值不得超出。'));
children.push(bullet('知识库未命中时进入 REVIEW，不得直接 FAIL。'));
children.push(bullet('向量库访问异常进入 ERROR。'));

children.push(h2('4.3 校准地点核验'));
children.push(p('需求：地点必须具体到建筑物、设施、房间、楼栋、车间等可溯源层级。'));
children.push(p('双链路比较：'));
children.push(...code(
`链路 1：判断同规程是否具备现场能力
  证书校准依据 → CNAS 能力库 → 仪器名称是否带 *

链路 2：判断证书地点是否命中地址库
  证书校准地点 vs 地址库（子串包含 / 向量 distance）`));
children.push(p('关键规则：'));
children.push(bullet('不带 * 的地点：必须命中授权地址库，否则 FAIL。'));
children.push(bullet('带 * 的现场地点：命中地址库或地点描述足够具体（房号、楼层、车间等）可 PASS。'));
children.push(bullet('CNAS 库未检到时不应静默当作不带 *，应进入 REVIEW。'));

children.push(h2('4.4 校准周期核验'));
children.push(p('两类比较：'));
children.push(...code(
`(1) 日期逻辑：  接收日期 <= 校准日期
(2) 周期合理性：证书建议校准周期 vs 客户周期库 / 通用周期库 / 默认周期`));
children.push(p('关键规则：'));
children.push(bullet('华为客户优先检索华为周期库，未命中回退通用周期库。'));
children.push(bullet('建议周期 > 1 年时必须有依据文件 / 规程 / 说明书支持，否则 FAIL。'));
children.push(bullet('库无匹配只能用默认周期兜底时，应在报告显式标 REVIEW。'));

// 5. 参数核验
children.push(new Paragraph({ children: [new PageBreak()] }));
children.push(h1('五、参数核验详解'));
children.push(p('参数核验是核心模块，回答三个问题：和谁比较？如何比较？判定规则是什么？'));

children.push(h2('5.1 核验链路'));
children.push(flowChart([
  { text: '证书 JSON 参数行', fill: 'D5E8F0' },
  { text: '参数合同化 ParameterContractV2', fill: 'E8F0FA' },
  { text: '语义识别 → semantic_target', fill: 'E8F0FA' },
  { text: '按仪器规则包过滤白名单 semantic targets', fill: 'FFF4D5' },
  { text: 'RAG 检索同依据 KB 候选', fill: 'FFF4D5' },
  { text: 'selector 选择最匹配候选', fill: 'FFF4D5' },
  { text: 'validator 三项比较：范围 / 误差 / 不确定度', fill: 'FFE4D5' },
  { text: '综合判定 PASS / FAIL / REVIEW / ERROR', fill: 'D5F0D5' }
]));

children.push(h2('5.2 仪器规则包分流'));
children.push(p('不同仪器走不同规则集，避免误套：'));
children.push(makeTable(
  ['规则包', '适用仪器', '允许的 semantic targets（节选）'],
  [
    ['time_frequency', '计数器、频率标准、秒表、GNSS', 'frequency_accuracy、period_accuracy、reference_oscillator'],
    ['rf_microwave', '信号源、相噪、功率、调制', 'power_accuracy、phase_noise、modulation_quality'],
    ['oscilloscope_function', '示波器、函数 / 任意波形发生器', 'frequency_accuracy、period_accuracy、power_accuracy'],
    ['generic', '未识别仪器（兜底）', '通用 semantic targets']
  ],
  [2200, 2700, 3300]
));

children.push(h2('5.3 三类比较器'));
children.push(p('在 validator.py 中实现，对应三类核心规则：'));
children.push(makeTable(
  ['比较器', '比较对象', '典型规则'],
  [
    ['范围', '证书测量点 vs KB 范围', '点位 ∈ [lower, upper]；离散频点必须命中；超出能力表须标 ▽'],
    ['误差', '证书 error_value vs KB error_limit', 'abs(误差) ≤ KB 限值；百分比限值需测量值换算'],
    ['不确定度', '证书 cert_u vs KB U', '证书 U ≥ KB_U（不能低于 CMC 声明能力下限）']
  ],
  [1500, 3300, 3400]
));

children.push(h2('5.4 测量点结论核验（JJF 1094）'));
children.push(p('对每个有技术指标的测量点，须按 JJF 1094-2002 复核证书内页 P / F / P* 结论：'));
children.push(...code(
`若  U / |MPE| <= 1/3 :
    |error| <= |MPE|        => P
    |error| >  |MPE|        => F

若  U / |MPE| >  1/3 :
    |error| <= |MPE| - U    => P
    |error| >= |MPE| + U    => F
    其余灰区，按中心要求    => P*`));
children.push(p('该规则当前主流程尚未完整落地，已列入后续迭代验收项。'));

// 6. 状态口径
children.push(h1('六、统一状态口径'));
children.push(p('所有核验模块统一使用四态：'));
children.push(makeTable(
  ['状态', '含义', '触发条件'],
  [
    ['PASS', '证书满足规则', '字段完整 + KB 命中 + 数值符合规则'],
    ['FAIL', '证书明确不满足规则', '已有对照对象且证书值明确违规'],
    ['REVIEW', '信息不足或需人工复核', 'KB 缺项 / 语义不确定 / 字段缺失 / LLM 无法判断'],
    ['ERROR', '系统 / 配置 / 解析异常', '向量库不可用 / JSON 结构损坏 / 规程号解析失败']
  ],
  [1200, 2600, 4400]
));
children.push(p('关键原则：'));
children.push(bullet('知识库缺项 ≠ 证书 FAIL'));
children.push(bullet('解析字段缺失 ≠ 证书 FAIL'));
children.push(bullet('LLM 不可用 ≠ 证书 FAIL'));
children.push(bullet('FAIL 必须有明确证书值、依据值和规则说明'));

// 7. 示例
children.push(new Paragraph({ children: [new PageBreak()] }));
children.push(h1('七、示例说明'));
children.push(p('以 1GA25010883-0005 微波频率计校准证书为例展示数据形态。'));

children.push(h2('7.1 证书 Markdown 解析结果（节选）'));
children.push(...code(
`# 校 准 证 书 / CALIBRATION CERTIFICATE

证书编号： 1GA25010883-0005
委托单位： 广州航新电子有限公司
委托方地址： 广州市黄埔区光宝路1号
仪器名称： 微波频率计 Pulse/CW microware frequency counter
型号/规格： EIP 585C
接收日期： 2025-09-02      校准日期： 2025-09-02
签发日期： 2025-09-03      建议校准周期： 12个月
结论： 所校准项目符合技术要求`));

children.push(h2('7.2 JSON 基础字段（节选）'));
children.push(...code(
`{
  "证书编号": "1GA25010883-0005",
  "委托单位": "广州航新电子有限公司",
  "仪器名称": "微波频率计",
  "型号规格": "EIP 585C",
  "校准依据": ["JJG 841-2012"],
  "温度": "24℃",
  "湿度": "54%",
  "校准地点": "广州市黄埔区光宝路1号3楼实验室",
  "CNAS": "是",
  "认可实验室": "CNAS L13344",
  "接收日期": "2025-09-02",
  "校准日期": "2025-09-02",
  "建议校准周期": "12个月"
}`));

children.push(h2('7.3 参数表行（含 contract / parser_meta）'));
children.push(p('以"触发灵敏度"为例，展示参数核验所依赖的标准化字段结构：'));
children.push(...code(
`{
  "项目名称": "3 触发灵敏度(Trigger Sensitivity)",
  "数据明细": {
    "通道": "Band 0",
    "频率": "100 Hz",
    "灵敏度": "-22.1 dBm",
    "允许范围": "≤-15 dBm",
    "结论": "P",
    "U (k=2)": "0.2 dB"
  },
  "__normalized_fields": {
    "point_value":  "Band 0",
    "measure_value":"100 Hz",
    "error_value": "-22.1 dBm",
    "limit_value": "≤-15 dBm",
    "result_flag": "P",
    "cert_u":      "0.2 dB"
  },
  "__parameter_contract": {
    "row_shape":        "condition_measure_limit_u",
    "semantic_target":  "input_sensitivity",
    "condition_axis":   "carrier_frequency",
    "unit_family":      "voltage_power",
    "confidence":       0.99
  }
}`));

children.push(h2('7.4 参数核验输出示例'));
children.push(p('最终参数核验报告以 Markdown 表格输出，列至少包含：'));
children.push(makeTable(
  ['列', '说明'],
  [
    ['序号 / 点位', '参数行索引与子点位'],
    ['测量点 / 测试条件', '条件轴（如载波频率）与测量值'],
    ['KB 编号 / KB 条目', '命中能力库的规程号与条目'],
    ['范围 / 证书误差 / 允许误差', '比较的三个核心数值'],
    ['证书 U / KB_U', '不确定度对照'],
    ['判定 / 说明', 'PASS / FAIL / REVIEW / ERROR + 原因']
  ],
  [3000, 6000]
));

// 8. 验收要点
children.push(h1('八、验收要点（速查）'));
children.push(bullet('PDF 解析：正常 CNAS PDF 稳定输出 MD/JSON；非 CNAS 能识别并提前跳过；参数表原始字段可追溯。'));
children.push(bullet('RAG：每个库说明 collection、db 路径、metadata 字段；结果含 source + distance；区分查不到 vs 系统异常。'));
children.push(bullet('完整性：能列出具体缺失字段；非环境字段缺失应 REVIEW；CNAS 明确为否 → 跳过；温湿度缺失或无单位 → FAIL。'));
children.push(bullet('环境：温湿度可解析时做范围判断；首页内页一致性纳入；向量库异常进入 ERROR。'));
children.push(bullet('地点：能解释命中哪个地址或专业室；现场能力未知应 REVIEW。'));
children.push(bullet('周期：日期逻辑正确；超 1 年须有依据；默认兜底要显式标 REVIEW。'));
children.push(bullet('参数：能说明每行选中哪条 KB、范围/误差/不确定度各自如何判定；KB 缺项与证书不合格必须区分。'));
children.push(bullet('编排：正常 PDF 跑完整链路；任一模块失败不阻断报告；状态统一。'));
children.push(bullet('API：上传 / 轮询 / 下载流程顺畅；任务失败返回可读错误。'));
children.push(bullet('测试：默认测试不依赖 API Key；新增规则补回归测试。'));

// ---------------- doc ----------------
const doc = new Document({
  creator: 'doc_verification',
  title: '智能化校准证书核验系统需求文档',
  styles: {
    default: { document: { run: { font: FONT, size: 22 } } },
    paragraphStyles: [
      { id: 'Heading1', name: 'Heading 1', basedOn: 'Normal', next: 'Normal', quickFormat: true,
        run: { size: 36, bold: true, font: FONT, color: '1F4E79' },
        paragraph: { spacing: { before: 320, after: 200 }, outlineLevel: 0 } },
      { id: 'Heading2', name: 'Heading 2', basedOn: 'Normal', next: 'Normal', quickFormat: true,
        run: { size: 30, bold: true, font: FONT, color: '2E75B6' },
        paragraph: { spacing: { before: 240, after: 160 }, outlineLevel: 1 } },
      { id: 'Heading3', name: 'Heading 3', basedOn: 'Normal', next: 'Normal', quickFormat: true,
        run: { size: 26, bold: true, font: FONT },
        paragraph: { spacing: { before: 200, after: 120 }, outlineLevel: 2 } }
    ]
  },
  numbering: {
    config: [
      { reference: 'bullets',
        levels: [
          { level: 0, format: LevelFormat.BULLET, text: '•', alignment: AlignmentType.LEFT,
            style: { paragraph: { indent: { left: 720, hanging: 360 } } } },
          { level: 1, format: LevelFormat.BULLET, text: '◦', alignment: AlignmentType.LEFT,
            style: { paragraph: { indent: { left: 1440, hanging: 360 } } } }
        ] }
    ]
  },
  sections: [{
    properties: {
      page: {
        size: { width: 11906, height: 16838 }, // A4
        margin: { top: 1440, right: 1440, bottom: 1440, left: 1440 }
      }
    },
    headers: {
      default: new Header({ children: [new Paragraph({
        alignment: AlignmentType.RIGHT,
        children: [new TextRun({ text: '智能化校准证书核验系统 · 需求文档', font: FONT, size: 18, color: '888888' })]
      })] })
    },
    footers: {
      default: new Footer({ children: [new Paragraph({
        alignment: AlignmentType.CENTER,
        children: [
          new TextRun({ text: '第 ', font: FONT, size: 18, color: '888888' }),
          new TextRun({ children: [PageNumber.CURRENT], font: FONT, size: 18, color: '888888' }),
          new TextRun({ text: ' 页 / 共 ', font: FONT, size: 18, color: '888888' }),
          new TextRun({ children: [PageNumber.TOTAL_PAGES], font: FONT, size: 18, color: '888888' }),
          new TextRun({ text: ' 页', font: FONT, size: 18, color: '888888' })
        ]
      })] })
    },
    children
  }]
});

const outPath = path.join(__dirname, '需求文档_简明版.docx');
Packer.toBuffer(doc).then(buffer => {
  fs.writeFileSync(outPath, buffer);
  console.log('Written:', outPath);
});
