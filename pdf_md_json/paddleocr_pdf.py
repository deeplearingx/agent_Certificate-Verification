#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
使用 PaddleOCRVL 解析 local_pdf 文件夹中的 PDF 并测试解析准确率
"""

import os
import sys
from pathlib import Path
from paddleocr import PaddleOCRVL


def pdf_to_images(pdf_path, output_dir=None):
    """将 PDF 转换为图像"""
    try:
        import pdfplumber
        from PIL import Image
    except ImportError:
        print("需要安装 pdfplumber 和 pillow: pip install pdfplumber pillow")
        sys.exit(1)

    if output_dir is None:
        output_dir = Path(pdf_path).parent / "temp_images"

    output_dir = Path(output_dir)
    output_dir.mkdir(exist_ok=True)

    image_paths = []

    try:
        with pdfplumber.open(pdf_path) as pdf:
            for i, page in enumerate(pdf.pages):
                # 将页面转换为图像
                page_image = page.to_image(resolution=300)
                img_path = output_dir / f"{Path(pdf_path).stem}_page_{i+1}.png"
                page_image.save(str(img_path))
                image_paths.append(str(img_path))
                print(f"已转换: {img_path}")

    except Exception as e:
        print(f"PDF 转换失败: {e}")
        import traceback
        traceback.print_exc()

    return image_paths


def parse_pdf_with_paddleocrvl(pdf_path, output_dir=None):
    """使用 PaddleOCRVL 解析 PDF"""
    pdf_path = Path(pdf_path)

    if output_dir is None:
        output_dir = Path("paddleocr_output")

    output_dir = Path(output_dir)
    output_dir.mkdir(exist_ok=True)

    print(f"正在初始化 PaddleOCRVL...")
    try:
        pipeline = PaddleOCRVL()
    except Exception as e:
        print(f"PaddleOCRVL 初始化失败: {e}")
        import traceback
        traceback.print_exc()
        return None

    # 将 PDF 转换为图像
    print(f"正在转换 PDF 为图像: {pdf_path}")
    image_paths = pdf_to_images(pdf_path, output_dir)

    if not image_paths:
        print("没有转换出图像")
        return None

    results = []

    for i, img_path in enumerate(image_paths):
        print(f"\n正在解析第 {i+1}/{len(image_paths)} 页: {img_path}")
        try:
            output = pipeline.predict(img_path)

            for res in output:
                # 保存结果
                base_name = f"{pdf_path.stem}_page_{i+1}"
                res.save_to_json(save_path=str(output_dir / f"{base_name}.json"))
                res.save_to_markdown(save_path=str(output_dir / f"{base_name}.md"))
                print(f"已保存: {output_dir / f'{base_name}.md'}")
                results.append(res)

        except Exception as e:
            print(f"解析第 {i+1} 页失败: {e}")
            import traceback
            traceback.print_exc()

    return results


def merge_single_page_md(pdf_stem: str, output_dir: Path) -> Path:
    """合并单页 MD 文件为一个完整的 MD 文件"""
    # 找到所有单页 MD 文件
    page_md_files = sorted(output_dir.glob(f"{pdf_stem}_page_*.md"))

    if not page_md_files:
        return None

    # 合并内容
    merged_content = []

    for page_md_file in page_md_files:
        content = page_md_file.read_text(encoding='utf-8', errors='ignore')
        merged_content.append(content)

    # 保存合并后的 MD 文件
    merged_md_path = output_dir / f"{pdf_stem}.md"
    merged_md_path.write_text('\n\n'.join(merged_content), encoding='utf-8')

    return merged_md_path


def pdf_to_md_with_paddleocr(pdf_path: str, output_dir: str = None) -> Path:
    """
    使用 PaddleOCRVL 解析 PDF 为 MD 文件（与 app.py 配合使用的接口）

    Args:
        pdf_path: PDF 文件路径
        output_dir: 输出目录

    Returns:
        MD 文件路径
    """
    pdf_path = Path(pdf_path)
    print(f"[DEBUG] 输入 PDF 路径: {pdf_path}")

    if output_dir is None:
        output_dir = Path("paddleocr_output")

    output_dir = Path(output_dir)
    output_dir.mkdir(exist_ok=True)
    print(f"[DEBUG] 输出目录: {output_dir}")

    # 解析 PDF
    results = parse_pdf_with_paddleocrvl(pdf_path, output_dir)
    print(f"[DEBUG] 解析结果数量: {len(results) if results else 0}")

    if not results:
        print(f"[ERROR] 没有解析到结果")
        return None

    # 查看输出目录中的文件
    print(f"[DEBUG] 输出目录文件列表: {list(output_dir.glob('*'))}")

    # 合并单页 MD 文件
    merged_md_path = merge_single_page_md(pdf_path.stem, output_dir)
    print(f"[DEBUG] 合并后的 MD 路径: {merged_md_path}")

    return merged_md_path


def main():
    """主函数"""
    import argparse

    parser = argparse.ArgumentParser(description="使用 PaddleOCRVL 解析 PDF")
    parser.add_argument("--pdf_dir", type=str, default="local_pdf", help="PDF 文件夹路径")
    parser.add_argument("--output_dir", type=str, default="paddleocr_output", help="输出文件夹路径")
    parser.add_argument("--pdf", type=str, help="单个 PDF 文件路径")

    args = parser.parse_args()

    output_dir = Path(args.output_dir)
    output_dir.mkdir(exist_ok=True)

    if args.pdf:
        # 单个文件
        pdf_path = Path(args.pdf)
        if pdf_path.exists():
            print(f"解析单个文件: {pdf_path}")
            md_path = pdf_to_md_with_paddleocr(pdf_path, output_dir)
            if md_path:
                print(f"MD 文件已生成: {md_path}")
        else:
            print(f"文件不存在: {pdf_path}")
    else:
        # 整个文件夹
        pdf_dir = Path(args.pdf_dir)
        if not pdf_dir.exists():
            print(f"文件夹不存在: {pdf_dir}")
            return

        pdf_files = list(pdf_dir.glob("*.pdf"))
        print(f"找到 {len(pdf_files)} 个 PDF 文件")

        for pdf_file in pdf_files:
            print(f"\n{'='*80}")
            print(f"解析: {pdf_file.name}")
            print(f"{'='*80}")
            md_path = pdf_to_md_with_paddleocr(pdf_file, output_dir)
            if md_path:
                print(f"MD 文件已生成: {md_path}")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n用户中断")
        sys.exit(0)
    except Exception as e:
        print(f"程序执行失败: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)

