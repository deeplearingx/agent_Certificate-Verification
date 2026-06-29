#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
PDF → MD → JSON 转换流水线（仅使用当前目录下的两个文件）
只集成当前目录下的：
1. paddleocr_pdf.py - 负责 PDF 到 MD 的转换
2. parse_local_md_to_json.py - 负责 MD 到 JSON 的转换
"""

import os
import sys
import shutil
from pathlib import Path
# 添加当前目录到 Python 路径
sys.path.insert(0, str(Path(__file__).parent))


def check_dependencies():
    """检查必要的依赖"""
    try:
        import paddleocr
        return True
    except ImportError:
        print("警告: 未找到 paddleocr 模块")
        print("请运行以下命令安装依赖：")
        print("pip install paddleocr")
        # 不阻止程序继续，让实际导入时再报错
        return True


def clean_temp_images(temp_dir):
    """清理临时图像目录"""
    temp_dir = Path(temp_dir)
    if temp_dir.exists():
        try:
            shutil.rmtree(temp_dir)
        except Exception as e:
            print(f"清理临时文件时出错: {e}")


def pdf_to_json_single(pdf_path, output_dir=None, keep_intermediate=True):
    """
    转换单个 PDF 文件为 JSON（使用当前目录下的两个文件）

    Args:
        pdf_path: PDF 文件路径
        output_dir: 输出目录
        keep_intermediate: 是否保留中间 MD 文件

    Returns:
        dict: 解析结果 JSON 数据
    """
    if not check_dependencies():
        return None

    pdf_path = Path(pdf_path)
    if not pdf_path.exists():
        print(f"错误: PDF 文件不存在: {pdf_path}")
        return None

    if output_dir is None:
        output_dir = Path("output")

    output_dir = Path(output_dir)
    output_dir.mkdir(exist_ok=True)

    # 步骤 1: PDF → MD (使用当前目录下的 paddleocr_pdf.py)
    print(f"\n{'='*80}")
    print(f"步骤 1/2: PDF → MD (使用 paddleocr_pdf.py)")
    print(f"{'='*80}")

    paddleocr_output = output_dir / "paddleocr_output"
    paddleocr_output.mkdir(exist_ok=True)

    try:
        from paddleocr_pdf import parse_pdf_with_paddleocrvl
        md_results = parse_pdf_with_paddleocrvl(str(pdf_path), str(paddleocr_output))
        if not md_results:
            print("错误: PDF 解析失败")
            return None
    except Exception as e:
        print(f"PDF 解析异常: {e}")
        import traceback
        traceback.print_exc()
        return None

    # 查找生成的 MD 文件
    md_files = list(paddleocr_output.glob(f"{pdf_path.stem}*.md"))
    if not md_files:
        print("错误: 未找到生成的 MD 文件")
        return None

    # 使用最新生成的 MD 文件
    md_file = sorted(md_files, key=lambda x: x.stat().st_mtime, reverse=True)[0]
    print(f"\n使用 MD 文件: {md_file}")

    # 步骤 2: MD → JSON (使用当前目录下的 parse_local_md_to_json.py)
    print(f"\n{'='*80}")
    print(f"步骤 2/2: MD → JSON (使用 parse_local_md_to_json.py)")
    print(f"{'='*80}")

    json_output = output_dir / "json_output"
    json_output.mkdir(exist_ok=True)

    try:
        from parse_local_md_to_json import parse_md_to_json
        json_result = parse_md_to_json(str(md_file), str(json_output))
    except Exception as e:
        print(f"MD → JSON 转换异常: {e}")
        import traceback
        traceback.print_exc()
        return None

    # 清理临时图像目录
    temp_images = Path("temp_images")
    clean_temp_images(temp_images)

    # 如果不保留中间文件，删除 MD 文件
    if not keep_intermediate:
        if paddleocr_output.exists():
            try:
                shutil.rmtree(paddleocr_output)
                print(f"已删除中间 MD 文件")
            except Exception as e:
                print(f"删除中间文件时出错: {e}")

    print(f"\n{'='*80}")
    print(f"转换完成!")
    print(f"{'='*80}")

    # 查找生成的 JSON 文件
    json_files = list(json_output.glob(f"{pdf_path.stem}*.json"))
    if json_files:
        print(f"JSON 文件: {json_files[0]}")

    return json_result


def pdf_to_json_batch(pdf_dir, output_dir=None, keep_intermediate=True):
    """
    批量转换文件夹中的所有 PDF 文件

    Args:
        pdf_dir: PDF 文件夹路径
        output_dir: 输出目录
        keep_intermediate: 是否保留中间 MD 文件

    Returns:
        dict: 转换结果统计
    """
    pdf_dir = Path(pdf_dir)
    if not pdf_dir.exists():
        print(f"错误: PDF 文件夹不存在: {pdf_dir}")
        return None

    pdf_files = list(pdf_dir.glob("*.pdf"))
    if not pdf_files:
        print(f"错误: 未找到 PDF 文件")
        return None

    print(f"\n{'='*80}")
    print(f"批量转换: {len(pdf_files)} 个 PDF 文件")
    print(f"{'='*80}")

    results = {
        "total": len(pdf_files),
        "success": 0,
        "failed": 0,
        "failed_files": []
    }

    for i, pdf_file in enumerate(pdf_files, 1):
        print(f"\n\n{'='*80}")
        print(f"处理文件 {i}/{len(pdf_files)}: {pdf_file.name}")
        print(f"{'='*80}")

        try:
            result = pdf_to_json_single(pdf_file, output_dir, keep_intermediate)
            if result:
                results["success"] += 1
            else:
                results["failed"] += 1
                results["failed_files"].append(pdf_file.name)
        except Exception as e:
            print(f"处理 {pdf_file.name} 失败: {e}")
            results["failed"] += 1
            results["failed_files"].append(pdf_file.name)

    # 打印统计
    print(f"\n\n{'='*80}")
    print(f"批量转换完成!")
    print(f"{'='*80}")
    print(f"总计: {results['total']}")
    print(f"成功: {results['success']}")
    print(f"失败: {results['failed']}")
    if results["failed_files"]:
        print(f"失败文件: {', '.join(results['failed_files'])}")

    return results


def main():
    """主函数"""
    import argparse

    parser = argparse.ArgumentParser(description="PDF → MD → JSON 转换流水线（仅使用当前目录下的文件）")
    parser.add_argument("--pdf", type=str, help="单个 PDF 文件路径")
    parser.add_argument("--pdf_dir", type=str, default="local_pdf", help="PDF 文件夹路径")
    parser.add_argument("--output_dir", type=str, default="output", help="输出文件夹路径")
    parser.add_argument("--keep_md", action="store_true", default=True, help="保留中间 MD 文件")
    parser.add_argument("--no_keep_md", action="store_false", dest="keep_md", help="不保留中间 MD 文件")

    args = parser.parse_args()

    if args.pdf:
        # 单个文件模式
        print(f"单个文件模式: {args.pdf}")
        result = pdf_to_json_single(args.pdf, args.output_dir, args.keep_md)
    else:
        # 批量模式
        print(f"批量模式: {args.pdf_dir}")
        result = pdf_to_json_batch(args.pdf_dir, args.output_dir, args.keep_md)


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

