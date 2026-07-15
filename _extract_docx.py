from docx import Document

doc = Document(r"d:\code\certificate-verification\agent-certificate-verification-main\文档核验系统任务分工与代码开发规范.docx")

print("=" * 80)
print("PARAGRAPHS")
print("=" * 80)
for para in doc.paragraphs:
    print(para.text)

print("\n" + "=" * 80)
print("TABLES")
print("=" * 80)
for i, table in enumerate(doc.tables):
    print(f"\n--- Table {i+1} ---")
    for row in table.rows:
        cells = [cell.text.strip() for cell in row.cells]
        print(" | ".join(cells))
