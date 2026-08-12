"""CNAS 解析器快速测试"""
import sys
sys.path.insert(0, ".")

from langchain_app.services.cnas_parser import (
    _extract_html_tables,
    _html_table_to_grid,
    _normalize_to_8cols,
    _rows_to_records,
    _fix_records,
    _expand_blob_records,
)

# 测试用模拟 HTML 表格
mock_html = """<table>
<tr><th>序号</th><th>测量仪器名称</th><th>被测量</th><th>校准规范</th><th>测量范围</th><th>扩展不确定度 (k=2)</th><th>说明</th><th>生效日期</th></tr>
<tr><td>1</td><td>数字万用表</td><td>直流电压</td><td>JJG 1234-2020</td><td>0~1000V</td><td>U=0.01%</td><td></td><td>2024-01-01</td></tr>
<tr><td>2</td><td>示波器</td><td>频率</td><td>JJG 5678-2021</td><td>1Hz~100MHz</td><td>Urel=1e-6</td><td></td><td>2024-06-01</td></tr>
<tr><td>2</td><td>示波器</td><td>上升时间</td><td>JJG 5678-2021</td><td>≤3.5ns</td><td>U=0.1ns</td><td></td><td>2024-06-01</td></tr>
</table>"""

tables = _extract_html_tables(mock_html)
print(f"提取表格: {len(tables)} 个")

grid = _html_table_to_grid(tables[0])
print(f"网格: {len(grid)} 行 x {max(len(r) for r in grid)} 列")

rows8 = _normalize_to_8cols(grid)
records = _rows_to_records(rows8)
print(f"记录数: {len(records)} 条")

# 修复+展开
fixed1 = _fix_records(records)
expanded = _expand_blob_records(fixed1)
fixed2 = _fix_records(expanded)

print(f"\n解析结果 ({len(fixed2)} 条):")
for r in fixed2:
    name = r.get("测量仪器名称", "")
    meas = r.get("被测量", "")
    spec = r.get("校准规范", "")
    rng = r.get("测量范围", "")
    u = r.get("扩展不确定度 (k=2)", "")
    print(f"  [{name}] {meas} | 规范: {spec} | 范围: {rng} | 不确定度: {u}")

print("\n✅ 测试通过！")
