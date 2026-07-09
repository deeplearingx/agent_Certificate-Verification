
# -*- coding: utf-8 -*-
"""
CNAS PDF 解析结果准确率核对脚本
"""
import re
from pathlib import Path


def verify_extraction(txt_path):
    content = txt_path.read_text(encoding='utf-8', errors='ignore')

    print("=" * 70)
    print(f"核对文件: {txt_path.name}")
    print("=" * 70)

    # 1. 统计基本信息
    instrument_blocks = re.findall(r'关于测量仪器“([^”]+)”（序号：([^)]+)）', content)
    meas_items = re.findall(r'对于被测量“([^”]+)”', content)
    separators = content.count('-------------------')

    print(f"\n1. 基本统计")
    print(f"   仪器块数: {len(instrument_blocks)}")
    print(f"   测量项数: {len(meas_items)}")
    print(f"   分隔线数: {separators}")

    # 2. 检查每个仪器块
    print(f"\n2. 仪器清单:")
    for name, seq in instrument_blocks:
        print(f"   序号 {seq:4s}: {name}")

    # 3. 检查数据完整性
    print(f"\n3. 数据完整性检查:")

    # 检查规范格式
    spec_pattern = r'遵循的(?:标准)?规范是“([^”]+)”'
    specs = re.findall(spec_pattern, content)
    specs_with_code = [s for s in specs if re.search(r'(JJF|JJG|GJB|GB/T|GB|ISO|IEC)\s*\d+', s)]
    print(f"   规范总数: {len(specs)}")
    print(f"   含标准代码的规范: {len(specs_with_code)}")

    # 检查不确定度格式
    unc_pattern = r'扩展不确定度\(k=2\)为“([^”]+)”'
    uncs = re.findall(unc_pattern, content)
    valid_uncs = [u for u in uncs if u.startswith('U=') or u.startswith('Urel=')]
    print(f"   不确定度总数: {len(uncs)}")
    print(f"   格式正确的不确定度: {len(valid_uncs)}")

    # 检查日期格式
    date_pattern = r'生效日期为“([^”]+)”'
    dates = re.findall(date_pattern, content)
    valid_dates = [d for d in dates if re.match(r'20\d{2}-\d{2}-\d{2}', d)]
    print(f"   日期总数: {len(dates)}")
    print(f"   格式正确的日期: {len(valid_dates)}")

    # 4. 检查测量范围
    range_pattern = r'测量范围是“([^”]+)”'
    ranges = re.findall(range_pattern, content)
    ranges_with_unit = [r for r in ranges if re.search(r'(Hz|kHz|MHz|GHz|dB|dBm|V|mV|uV|A|mA|Ω|ns|ps|ms|s|%)', r)]
    print(f"   测量范围总数: {len(ranges)}")
    print(f"   含单位的测量范围: {len(ranges_with_unit)}")

    # 5. 检查空值
    empty_meas = content.count('对于被测量“—”')
    empty_range = content.count('测量范围是“—”')
    empty_unc = content.count('扩展不确定度(k=2)为“—”')
    print(f"\n4. 空值统计:")
    print(f"   被测量为空: {empty_meas}")
    print(f"   测量范围为空: {empty_range}")
    print(f"   不确定度为空: {empty_unc}")

    # 6. 抽样检查几个块
    print(f"\n5. 抽样检查 (前3个和后2个):")
    blocks = re.split(r'\n\n-------------------\n', content)
    for i, blk in enumerate(blocks[:3] + blocks[-2:], 1):
        if blk.strip():
            title_match = re.search(r'关于测量仪器“([^”]+)”', blk)
            meas_count = blk.count('对于被测量')
            title = title_match.group(1) if title_match else '未知'
            print(f"   块 {i}: {title} - {meas_count} 个测量项")

    print("\n" + "=" * 70)


if __name__ == "__main__":
    txt_file = Path("output/页面提取自－认可的校准和测量能力范围(中文)-无线电+光学+时间频率(1)_1.txt")
    if txt_file.exists():
        verify_extraction(txt_file)
    else:
        print(f"文件不存在: {txt_file}")
