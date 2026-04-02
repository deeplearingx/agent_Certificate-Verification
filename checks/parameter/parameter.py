#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
参数与不确定度核验模块 - 主入口文件

与原始 param_check.py 功能兼容，使用统一的 LangChain 架构
"""

import json
import re
import time
import hashlib
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from concurrent.futures import ThreadPoolExecutor, as_completed

# 本地导入
from langchain_app.utils import get_app_config, AppConfig
from langchain_app.core import LLMClient, VerificationReport, VectorDatabase
from .parser import (
    parse_value_with_unit,
    extract_basis_code,
    norm_code,
    parse_unicode_sci_number,
    _normalize_unit_text,
    _unit_multiplier_from_text,
    _extract_value_token,
    VALUE_TOKEN_PATTERN,
    SUPERSCRIPT_MAP,
    CANONICAL_UNIT_MAP,
    EXACT_UNIT_MULTIPLIERS,
    UNIT_MULTIPLIERS,
    ATOMIC_LENGTH_UNITS,
    PREFERRED_RANGE_VALUE_PATTERNS,
    RANGE_TOOL_VALUE_PATTERNS,
    RANGE_TOOL_VALUE_PATTERNS_SAFE,
)
from .retrieval import (
    search_calibration_data,
    select_best_kb_entries,
    filter_kb_entries,
    parse_kb_entry,
)
from .semantic import (
    infer_param_semantics,
    select_basis_with_audit,
    semantic_filter_basis_entries,
    FirstCandidateDecider,
)
from .validator import (
    verify_range_logic,
    verify_error_logic,
    verify_uncertainty_logic,
)
from .reporter import (
    build_param_table,
    build_batch_summary_table,
    enforce_kb_missing_fail,
    enforce_uncertainty_by_tool,
    enforce_batch_summary_from_table,
    extract_param_names_from_table,
)


LAST_QUERY_ERROR: Optional[str] = None


def _build_param_check_version_stamp() -> str:
    """构建版本戳"""
    path = Path(__file__)
    stat = path.stat()
    mtime = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(stat.st_mtime))
    digest = hashlib.sha1(path.read_bytes()).hexdigest()[:10]
    return f"langchain_app/checks/parameter | mtime={mtime} | sha1={digest}"


def collect_certificate_params(cert_root: Dict[str, Any]) -> List[Dict[str, Any]]:
    """
    兼容两种证书参数结构：
    1) 新版（行式）：依据参数_中间数据 = [{项目名称, 数据明细{...}}, ...]
    2) 旧版（列式）：参数名作为键，值是列表/对象
    """
    all_params = []
    try:
        root_props = cert_root.get("properties", {})
        if "依据参数_中间数据" in root_props:
            row_based = root_props["依据参数_中间数据"]
            if isinstance(row_based, list):
                for row in row_based:
                    if not isinstance(row, dict):
                        continue
                    param_name = row.get("项目名称", "unknown")
                    detail = row.get("数据明细", {}) or {}
                    point = {"param_name": param_name}
                    point.update(detail)
                    all_params.append(point)
            return all_params if all_params else []
    except Exception:
        pass
    try:
        props = cert_root["properties"]["证书列表"]["items"]["properties"]
    except KeyError:
        props = cert_root
    param_names = []
    for k in props.keys():
        if k.startswith("依据参数_") and "点位" not in k and "数据明细" not in k:
            param_names.append(k)
    if not param_names:
        for k in props.keys():
            if k.startswith("依据参数_") and "点位" in k:
                base = k.replace("点位", "").rstrip("_")
                if base not in param_names:
                    param_names.append(base)
    if not param_names:
        return []
    max_len = 0
    for base in param_names:
        key = f"{base}_点位"
        if key in props:
            val = props.get(key, [])
            if isinstance(val, list):
                max_len = max(max_len, len(val))
    if max_len == 0:
        max_len = 1
    for i in range(max_len):
        point = {}
        for base in param_names:
            short_name = base.replace("依据参数_", "")
            val = None
            for suffix in ["", "_点位", "_值", "_误差", "_不确定度"]:
                key = f"{base}{suffix}"
                if key in props:
                    arr = props.get(key, [])
                    if isinstance(arr, list) and i < len(arr):
                        val = arr[i]
                        break
                    elif arr:
                        val = arr
                        break
            if val is not None:
                point[short_name] = val
            point["param_name"] = short_name
        if point:
            all_params.append(point)
    return all_params


def _unique_param_names(params: List[Dict]) -> List[str]:
    """获取唯一参数名列表"""
    seen = set()
    names = []
    for p in params:
        n = p.get("param_name", "unknown")
        if n not in seen:
            seen.add(n)
            names.append(n)
    return names


def _collect_param_tables(batch_contents: List[str], batch_expected_params: Dict[int, List[str]]) -> Dict[str, List[str]]:
    """收集参数表格"""
    param_to_table = {}
    for content in batch_contents:
        if not content or "|" not in content:
            continue
        lines = content.splitlines()
        current_param = None
        current_table = []
        in_table = False
        for line in lines:
            if line.startswith("### 参数："):
                if current_param and current_table:
                    if current_param not in param_to_table:
                        param_to_table[current_param] = []
                    param_to_table[current_param].extend(current_table)
                current_param = line.replace("### 参数：", "").strip()
                current_table = []
                continue
            if line.startswith("|"):
                if not in_table:
                    in_table = True
                current_table.append(line)
            elif in_table:
                in_table = False
        if current_param and current_table:
            if current_param not in param_to_table:
                param_to_table[current_param] = []
            param_to_table[current_param].extend(current_table)
    return param_to_table


def _summarize_table_statuses(table_lines: List[str]) -> Dict[str, int]:
    """统计表格状态"""
    result = {
        "pass": 0,
        "fail": 0,
        "total": 0,
        "kb_missing_fail": 0,
        "real_fail": 0,
        "review": 0,
    }
    if not table_lines:
        return result
    in_table = False
    idx_judge = None
    idx_note = None
    header_cols = []

    def split_row(line: str) -> List[str]:
        raw = line.strip()
        if raw.startswith("|"):
            raw = raw[1:]
        if raw.endswith("|"):
            raw = raw[:-1]
        return [c.strip() for c in raw.split("|")]

    for line in table_lines:
        if line.strip().startswith("|") and "判定" in line:
            in_table = True
            header_cols = split_row(line)

            def find_idx(name: str):
                try:
                    return header_cols.index(name)
                except ValueError:
                    return None

            idx_judge = find_idx("判定")
            idx_note = find_idx("说明")
            continue
        if in_table and re.match(r"^\s*\|\s*-{2,}", line):
            continue
        if in_table and line.strip().startswith("|") and idx_judge is not None:
            cols = split_row(line)
            if len(cols) <= idx_judge:
                continue
            judge = cols[idx_judge].strip().upper()
            note = cols[idx_note].strip() if (idx_note is not None and idx_note < len(cols)) else ""
            result["total"] += 1
            if "PASS" in judge:
                result["pass"] += 1
            elif "FAIL" in judge:
                result["fail"] += 1
                if "KB无对应参数" in note or "KB未覆盖" in note:
                    result["kb_missing_fail"] += 1
                else:
                    result["real_fail"] += 1
            elif "REVIEW" in judge:
                result["review"] += 1
            continue
        if in_table and not line.strip().startswith("|"):
            in_table = False
    return result


def run_agentic_batch(
    llm_client: LLMClient,
    batch_params: List[Dict],
    kb_items: List[Dict],
    instrument: str,
    criterion: str,
    cfg: Any,
) -> str:
    """
    运行单个批次的 Agentic 核验
    """
    from .semantic import FirstCandidateDecider, select_basis_with_audit

    report = VerificationReport()

    report.add_section("## 参数核验详情")
    report.add_section("")

    # 构建表头
    table_header = [
        "序号",
        "点位",
        "测量点",
        "KB编号",
        "证书匹配项",
        "范围",
        "证书误差",
        "允许误差",
        "证书U",
        "KB_U",
        "判定",
        "说明",
    ]
    report.add_section("| " + " | ".join(table_header) + " |")
    report.add_section("| " + " | ".join(["---"] * len(table_header)) + " |")

    decider = FirstCandidateDecider()

    for idx, param in enumerate(batch_params, 1):
        param_name = param.get("param_name", "unknown")
        point_text = str(param)

        # 选择依据
        try:
            selection_result = select_basis_with_audit(
                param_name=param_name,
                point_text=point_text,
                cert_u=param.get("不确定度", ""),
                kb_entries=kb_items,
                decider=decider,
            )
            selected_kb = selection_result.selected[0] if selection_result.selected else None
        except Exception:
            selected_kb = None

        # 提取值
        measure_val = param.get("值", param.get("测量值", ""))
        error_val = param.get("误差", "")
        cert_u = param.get("不确定度", "")

        if selected_kb:
            kb_range = selected_kb.source.get("measure_range_text", "")
            kb_error = selected_kb.source.get("error_limit_text", "")
            kb_u = selected_kb.source.get("u_text", "")
            kb_code = selected_kb.source.get("file_code", "N/A")

            # 验证
            range_result = json.loads(verify_range_logic(measure_val, kb_range))
            error_result = json.loads(verify_error_logic(error_val, kb_error))
            u_result = json.loads(verify_uncertainty_logic(measure_val, cert_u, kb_u))

            # 综合判定
            status = "PASS"
            if range_result.get("status") == "FAIL" or error_result.get("status") == "FAIL" or u_result.get("status") == "FAIL":
                status = "FAIL"

            notes = []
            if range_result.get("reason"):
                notes.append(f"范围: {range_result.get('reason')}")
            if error_result.get("reason"):
                notes.append(f"误差: {error_result.get('reason')}")
            if u_result.get("reason"):
                notes.append(f"不确定度: {u_result.get('reason')}")

            table_row = [
                str(idx),
                param.get("点位", ""),
                param_name,
                kb_code,
                str(measure_val),
                str(kb_range),
                str(error_val),
                str(kb_error),
                str(cert_u),
                str(kb_u),
                status,
                "; ".join(notes)[:200],
            ]
        else:
            table_row = [
                str(idx),
                param.get("点位", ""),
                param_name,
                "无",
                str(measure_val),
                "-",
                "-",
                "-",
                "-",
                "-",
                "PASS",
                "KB未匹配到对应参数",
            ]

        report.add_section("| " + " | ".join(table_row) + " |")

    return report.render()


def check_parameters(
    json_file: str,
    cfg: Optional[AppConfig] = None,
    stop_event=None,
    embedder_obj=None,
) -> str:
    """
    参数与不确定度核验主入口（与原始函数兼容）

    Args:
        json_file: JSON 文件路径
        cfg: 配置对象
        stop_event: 停止事件
        embedder_obj: 嵌入模型对象

    Returns:
        核验报告（Markdown 格式）
    """
    cfg = cfg or get_app_config()

    # 初始刹车检查
    if stop_event and stop_event.is_set():
        print("[ParamCheck] 任务在初始化阶段被终止")
        return "[警告] 核验任务已由用户在初始化阶段取消。"

    # 读取 JSON
    with open(json_file, "r", encoding="utf-8") as f:
        data = json.load(f)
    try:
        root = data["properties"]["证书列表"]["items"]["properties"]
    except KeyError:
        root = data

    instrument_name = root.get("INSTRUMENT_NAME") or root.get("仪器名称") or "N/A"
    criteria_list = root.get("校准依据", []) or ["N/A"]
    all_cert_params = collect_certificate_params(data)

    print(f"[证书] {json_file}")
    print(f"[参数量] {len(all_cert_params)}")
    print(f"[配置] TopK={cfg.topk}, MaxWorkers={cfg.max_workers}")

    # 初始化资源
    llm_client = LLMClient(config=cfg)
    vector_db = VectorDatabase(
        collection_name=cfg.cnas_collection,
        persist_directory=str(cfg.cnas_db_dir)
    )

    report_lines = [
        "# CNAS 智能核验报告 (LangGraph Edition)",
        f"- 证书编号: {root.get('证书编号', 'N/A')}",
        f"- 仪器: {instrument_name}",
        f"- 时间: {time.strftime('%Y-%m-%d %H:%M:%S')}",
        f"- 参数核验版本: {_build_param_check_version_stamp()}",
        ""
    ]

    # 按依据循环
    for criterion in criteria_list:

        # 循环间刹车检查
        if stop_event and stop_event.is_set():
            return "[警告] 核验任务已由用户手动终止。"

        report_lines.append(f"## 依据: {criterion}")

        # 检索知识库
        global LAST_QUERY_ERROR
        LAST_QUERY_ERROR = None

        try:
            kb_items = search_calibration_data(
                query=criterion,
                cfg=cfg,
                topk=cfg.topk,
                instrument_name=instrument_name
            )
        except Exception as e:
            LAST_QUERY_ERROR = str(e)
            kb_items = []

        if LAST_QUERY_ERROR:
            report_lines.append("### 核验终止（知识库访问失败）")
            report_lines.append(
                f"- 证书依据: {criterion}\n"
                f"- 结果: 参数核验所需的向量库无法正常访问，当前不是“无匹配数据”，而是“索引读取失败”。\n"
                f"- 诊断信息: {LAST_QUERY_ERROR}\n"
                f"- 处理建议: 请检查/重建 `{cfg.cnas_db_dir}` 下的向量库索引后再重试。"
            )
            report_lines.append("\n---\n")
            continue

        # 依据一致性检查
        basis_code = extract_basis_code(criterion)
        basis_code_norm = norm_code(basis_code) if basis_code else None

        if basis_code_norm:
            kb_items_same_basis = [
                it for it in kb_items
                if norm_code(it.get("file_code")) == basis_code_norm
            ]

            if not kb_items_same_basis:
                for it in kb_items:
                    std_name = it.get("standard_name", "")
                    m2 = re.search(r"\b(JJ[GF]|GJB)\s*(\d+)(?:\s*-\s*\d{4})?\b", std_name, re.IGNORECASE)
                    if m2:
                        picked = f"{m2.group(1).upper()} {m2.group(2)}"
                        if norm_code(picked) == basis_code_norm:
                            kb_items_same_basis.append(it)

            if not kb_items_same_basis:
                report_lines.append("### [错误] 核验终止（依据一致性失败）")
                report_lines.append(
                    f"- 证书依据: {criterion}\n"
                    f"- 提取规程代号: {basis_code}\n"
                    f"- 结果: 知识库中找不到与该规程一致的条目，因此**跳过核验并返回 ERROR**。\n"
                    f"- 处理建议: 请补充/导入 {basis_code} 对应的 KB 条目后再核验。"
                )
                report_lines.append("\n---\n")
                continue

            kb_items = kb_items_same_basis
        else:
            report_lines.append("### [错误] 核验终止（依据代号无法解析）")
            report_lines.append(
                f"- 证书依据: {criterion}\n"
                f"- 结果: 无法从依据中解析 JJG/JJF 规程代号，系统不允许跨规程自动核验，因此返回 ERROR。"
            )
            report_lines.append("\n---\n")
            continue

        # 打印检索结果预览
        if kb_items:
            print("\n" + "=" * 60)
            preview_count = min(len(kb_items), 10)
            print(f"[预览] [Preview] 检索到的知识库内容（预览 {preview_count} 条，实际核验使用全部 {len(kb_items)} 条）:")
            print(f"   依据: {criterion}")
            print("-" * 60)
            for i, item in enumerate(kb_items[:preview_count], 1):
                std = item.get('file_code', 'N/A')
                measured = item.get('measured', 'N/A')
                rng = item.get('measure_range_text', '-')
                if len(rng) > 50:
                    rng = rng[:47] + "..."
                print(f"  {i:02d}. [{std}] {measured} | 范围: {rng}")
            if len(kb_items) > preview_count:
                print(f"  ... 其余 {len(kb_items) - preview_count} 条未在控制台展开，但已纳入后续核验。")
            print("=" * 60 + "\n")
        else:
            print(f"\n[警告] [Warning] 未检索到关于 '{criterion}' 的知识库条目！\n")

        # 优化 Batch 划分策略
        param_groups = {}
        for param in all_cert_params:
            param_name = param.get('param_name', 'unknown')
            if param_name not in param_groups:
                param_groups[param_name] = []
            param_groups[param_name].append(param)

        batches = []
        batch_param_names_map: Dict[int, List[str]] = {}
        current_batch = []

        for param_name, points in param_groups.items():
            if len(current_batch) + len(points) > cfg.batch_size:
                batches.append(current_batch)
                batch_param_names_map[len(batches)] = _unique_param_names(current_batch)
                current_batch = []
            current_batch.extend(points)

        if current_batch:
            batches.append(current_batch)
            batch_param_names_map[len(batches)] = _unique_param_names(current_batch)

        total_batches = len(batches)

        # 动态调整线程池大小
        max_w = cfg.max_workers
        if max_w > 5:
            max_w = min(max_w, 5)
            print(f"[警告] 自动优化线程数：从 {cfg.max_workers} 减少到 5，避免API限流")

        print(f"[启动] 启动并发处理: 共 {total_batches} 个批次，线程数: {max_w}")
        print(f"📊 参数分组: {list(param_groups.keys())}")

        batch_start_time = [time.time() for _ in range(total_batches + 1)]

        results_map = {}
        with ThreadPoolExecutor(max_workers=max_w) as executor:
            future_to_index = {}

            for idx, batch in enumerate(batches):
                batch_start_time[idx + 1] = time.time()
                if stop_event and stop_event.is_set():
                    break

                future = executor.submit(
                    run_agentic_batch,
                    llm_client,
                    batch,
                    kb_items,
                    instrument_name,
                    criterion,
                    cfg
                )
                future_to_index[future] = idx + 1

            try:
                for future in as_completed(future_to_index):
                    if stop_event and stop_event.is_set():
                        print("[ParamCheck] 接到终止指令，正在强制清理线程池...")
                        executor.shutdown(wait=False, cancel_futures=True)
                        return "[警告] 核验任务已由用户手动终止 (并发阶段)。"

                    idx = future_to_index[future]
                    try:
                        start_time = batch_start_time[idx]
                        content = future.result(timeout=600)
                        duration = time.time() - start_time

                        content = enforce_kb_missing_fail(content)
                        content = enforce_uncertainty_by_tool(content)
                        content = enforce_batch_summary_from_table(
                            content,
                            expected_param_names=batch_param_names_map.get(idx, []),
                        )

                        results_map[idx] = content
                        print(f"   [完成] Batch {idx}/{total_batches} 完成 ({duration:.1f}s)")
                    except Exception as e:
                        error_msg = f"> 🚨 Batch {idx} 失败：{e}"
                        print(error_msg)
                        results_map[idx] = error_msg

            except Exception as e:
                print(f"[错误] 线程池异常: {e}")

        # 再次检查，防止组装报告时浪费时间
        if stop_event and stop_event.is_set():
            return "[警告] 任务已终止"

        print("📊 正在整理所有结果并去重...")

        all_batch_contents = []
        for i in range(1, total_batches + 1):
            all_batch_contents.append(results_map.get(i, "> 任务被取消或执行异常"))

        param_to_table = _collect_param_tables(all_batch_contents, batch_expected_params=batch_param_names_map)

        # 最终报告生成
        report_lines.append("\n---\n\n# 📋 最终依据参数核验结果汇总")
        report_lines.append("## 核验范围")
        report_lines.append(f"- 仪器: {instrument_name}")
        report_lines.append(f"- 依据: {criterion}")
        report_lines.append(f"- 参数量: {len(param_groups)} 个")
        report_lines.append(f"- 总测量点数: {len(all_cert_params)} 个")
        report_lines.append("")

        pass_count = 0
        fail_count = 0
        total_count = 0
        kb_missing_fail_count = 0
        real_fail_count = 0

        for param_name, table_lines in param_to_table.items():
            param_md = f"### 参数：{param_name}\n" + "\n".join(table_lines)
            param_md_processed = enforce_uncertainty_by_tool(param_md)

            report_lines.extend(param_md_processed.splitlines())
            report_lines.append("")

            processed_table_lines = []
            in_processed_table = False
            for line in param_md_processed.splitlines():
                if line.startswith("|"):
                    if not in_processed_table:
                        in_processed_table = True
                    processed_table_lines.append(line)
                elif in_processed_table:
                    break

            param_summary = _summarize_table_statuses(processed_table_lines or table_lines)
            pass_count += param_summary["pass"]
            fail_count += param_summary["fail"]
            total_count += param_summary["total"]
            kb_missing_fail_count += param_summary["kb_missing_fail"]
            real_fail_count += param_summary["real_fail"]

        report_lines.append("---")
        report_lines.append("## 📊 最终核验统计")
        report_lines.append(f"- **通过(PASS)**: {pass_count} 个测量点")
        report_lines.append(f"- **失败(FAIL)**: {fail_count} 个测量点")

        review_count = 0
        for param_name, table_lines in param_to_table.items():
            param_summary = _summarize_table_statuses(table_lines)
            review_count += param_summary.get("review", 0)
        if review_count > 0:
            report_lines.append(f"- **需人工复核(REVIEW)**: {review_count} 个测量点")
        report_lines.append(f"- **总数**: {total_count} 个测量点")
        report_lines.append("")
        report_lines.insert(-1, f"- **KB未覆盖型失败**: {kb_missing_fail_count} 个测量点")
        report_lines.insert(-1, f"- **真实核验失败**: {real_fail_count} 个测量点")

        pending_count = max(len(all_cert_params) - total_count, 0)
        if pending_count > 0:
            report_lines.append(f"- **未完成**: {pending_count} 个测量点")
            report_lines.append("")

        if total_count > 0:
            pass_rate = (pass_count / total_count) * 100
            report_lines.append(f"- **通过率**: {pass_rate:.1f}%")

        report_lines.append("\n---\n\n# [预览] Batch 详细报告")
        for i in range(1, total_batches + 1):
            report_lines.append(f"#### [批次] Batch {i}")
            report_lines.append(results_map.get(i, "> 任务被取消或执行异常"))
            report_lines.append("\n---\n")

    return "\n".join(report_lines)


# ==================== 兼容旧接口 ====================

def parameter_check_wrapper(json_path: str, config):
    """
    兼容性函数，用于直接调用参数与不确定度核验

    Args:
        json_path: JSON 文件路径
        config: 配置对象（原始 AppConfig）

    Returns:
        核验报告
    """
    return check_parameters(json_path, config)


# 为了保持与原始函数名的兼容
def run_llm_mode(json_file: str, cfg, stop_event=None, embedder_obj=None) -> str:
    """
    与原始 param_check.py 中 run_llm_mode 函数兼容的包装函数
    """
    return check_parameters(json_file, cfg, stop_event, embedder_obj)
