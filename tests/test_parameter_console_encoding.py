from langchain_app.checks.parameter.parameter import _console_safe_text


def test_console_safe_text_escapes_unicode_not_supported_by_gbk():
    rendered = _console_safe_text("最大输入频率偏差 1×10⁻¹¹", encoding="gbk")

    assert "最大输入频率偏差" in rendered
    assert "\\u207b" in rendered
    assert "\\xb9" in rendered


def test_console_safe_text_preserves_utf8_text():
    text = "最大输入频率偏差 1×10⁻¹¹"

    assert _console_safe_text(text, encoding="utf-8") == text
