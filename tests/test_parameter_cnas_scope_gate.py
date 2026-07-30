import json
from unittest.mock import patch

from langchain_app.checks.parameter import parameter as parameter_module


def _write_standard_parameter_json(tmp_path):
    payload = {
        "properties": {
            "证书列表": {
                "items": {
                    "properties": {
                        "证书编号": "TEST-JJG840",
                        "仪器名称": "函数信号发生器",
                        "校准依据": ["JJG 840-2015"],
                    }
                }
            }
        },
        "依据参数_中间数据": [
            {
                "项目名称": "输出频率",
                "测量值": "1.000001 MHz",
                "数据明细": {
                    "标称值": "1 MHz",
                    "标准值": "1.000001 MHz",
                    "允许误差": "±1 kHz",
                    "U (k=2)": "0.1 kHz",
                },
                "__normalized_fields": {
                    "nominal_value": "1 MHz",
                    "reference_value": "1.000001 MHz",
                    "limit_value": "±1 kHz",
                    "cert_u": "0.1 kHz",
                },
            }
        ],
    }
    json_path = tmp_path / "jjg840.json"
    json_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return json_path


def test_cnas_query_error_is_reported_as_access_failure_not_out_of_scope(tmp_path):
    json_path = _write_standard_parameter_json(tmp_path)
    parameter_module._refresh_runtime_dependency_bindings()

    with (
        patch.object(parameter_module, "_refresh_runtime_dependency_bindings", lambda: None),
        patch.object(
            parameter_module,
            "search_calibration_data",
            side_effect=RuntimeError("simulated CNAS read failure"),
        ),
    ):
        report = parameter_module.check_parameters(
            str(json_path),
            llm_client=object(),
        )

    assert "知识库访问失败" in report
    assert "simulated CNAS read failure" in report
    assert "非本部门认可范围" not in report


def test_successful_full_scan_without_exact_basis_is_out_of_scope(tmp_path, capsys):
    json_path = _write_standard_parameter_json(tmp_path)
    parameter_module._refresh_runtime_dependency_bindings()
    unrelated_items = [
        {
            "page_content": "仪器名称：函数信号发生器。校准依据：JJF 1057。",
            "metadata": {
                "file_code": "JJF1057",
                "校准依据": "数字存储示波器校准规范 JJF 1057",
            },
        }
    ]

    with (
        patch.object(parameter_module, "_refresh_runtime_dependency_bindings", lambda: None),
        patch.object(
            parameter_module,
            "search_calibration_data",
            return_value=unrelated_items,
        ),
    ):
        report = parameter_module.check_parameters(
            str(json_path),
            llm_client=object(),
        )

    captured = capsys.readouterr().out
    assert "不在 CNAS 认可范围" in captured
    assert "知识库访问失败" not in report
