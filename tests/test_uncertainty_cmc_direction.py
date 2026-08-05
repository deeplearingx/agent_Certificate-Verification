import json

from langchain_app.checks.parameter.judgment.validator import verify_uncertainty_logic


def _result(cert_u: str, kb_u: str) -> dict:
    return json.loads(verify_uncertainty_logic("10 m/s", cert_u, kb_u))


def test_certificate_uncertainty_above_cmc_passes():
    assert _result("1.20 m/s", "U=1 m/s")["status"] == "PASS"


def test_certificate_uncertainty_below_cmc_fails():
    assert _result("0.30 m/s", "U=1 m/s")["status"] == "FAIL"


def test_overlapping_cmc_interval_passes():
    assert _result("0.20 dB", "U=(0.12～0.20)dB")["status"] == "PASS"


def test_certificate_interval_below_cmc_interval_fails():
    assert _result("U=(0.05～0.10)dB", "U=(0.12～0.20)dB")["status"] == "FAIL"
