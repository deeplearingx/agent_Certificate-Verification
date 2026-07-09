
# -*- coding: utf-8 -*-
import pdfplumber
from pathlib import Path

def main():
    pdf_path = Path("页面提取自－认可的校准和测量能力范围(中文)-无线电+光学+时间频率(1).pdf")
    output_file = Path("test_pdfplumber_output.txt")

    all_records = []

    with pdfplumber.open(pdf_path) as pdf:
        print(f"PDF 总页数: {len(pdf.pages)}")

        for page_num, page in enumerate(pdf.pages):
            tables = page.extract_tables()
            print(f"第 {page_num + 1} 页: {len(tables)} 个表格")

            for table_idx, table in enumerate(tables):
                if len(table) > 1:  # 过滤空表或只有表头的表
                    all_records.append((page_num + 1, table_idx + 1, len(table)))

    print(f"\n表格统计:")
    print(f"总页数: {len(pdf.pages)}")
    print(f"总表格数: {len(all_records)}")

    with open(output_file, "w", encoding="utf-8") as f:
        for page_num, table_idx, row_count in all_records:
            f.write(f"第 {page_num} 页, 表格 {table_idx}: {row_count} 行\n")

    print(f"详细结果已保存到: {output_file}")

if __name__ == "__main__":
    main()
