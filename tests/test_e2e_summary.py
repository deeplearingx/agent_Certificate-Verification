from scripts.e2e_time_frequency_test import _parameter_summary


def test_e2e_summary_reads_merged_primary_result_only():
    report = """# 【主结果】多依据参数核验结果汇总
## 📊 最终核验统计
- **通过(PASS)**: 13 个测量点
- **失败(FAIL)**: 0 个测量点
- **需人工复核(REVIEW)**: 0 个测量点
## 依据级明细
## 依据: JJF1471
## 📊 依据核验统计
- **通过(PASS)**: 8 个测量点
- **失败(FAIL)**: 0 个测量点
- **需人工复核(REVIEW)**: 5 个测量点
## 依据: JJF1931
## 📊 依据核验统计
- **通过(PASS)**: 5 个测量点
- **失败(FAIL)**: 0 个测量点
- **需人工复核(REVIEW)**: 8 个测量点
"""
    assert _parameter_summary(report) == {"pass": 13, "fail": 0, "review": 0}
