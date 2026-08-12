from scripts.import_cnas_to_sync import extract_basis_code


def test_extract_basis_code_preserves_specialty_qualifier():
    assert extract_basis_code("全球导航卫星系统信号转发器校准规范 JJF(电子)0029") == "JJF电子0029"
    assert extract_basis_code("微波功率放大器检定规程 JJG(电子)30203") == "JJG电子30203"


def test_extract_basis_code_keeps_plain_standard_behavior():
    assert extract_basis_code("JJF 1922-2021") == "JJF1922"
    assert extract_basis_code("JJG 238-2018") == "JJG238"
