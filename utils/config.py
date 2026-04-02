#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
配置管理模块 - LangChain重构版

与原始项目 config/settings.py 完全兼容的配置管理
"""

import os
from dataclasses import dataclass, replace
from pathlib import Path
from types import SimpleNamespace

ROOT_DIR = Path(__file__).resolve().parent.parent.parent


def _env_str(name: str, default: str) -> str:
    value = os.getenv(name)
    return value if value not in (None, "") else default


def _env_float(name: str, default: float) -> float:
    value = os.getenv(name)
    if value in (None, ""):
        return default
    return float(value)


def _env_int(name: str, default: int) -> int:
    value = os.getenv(name)
    if value in (None, ""):
        return default
    return int(value)


def _env_bool(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value in (None, ""):
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class AppConfig:
    """应用配置类 - 与原始项目完全兼容"""
    root_dir: Path
    api_key: str
    api_base: str
    model: str
    temperature: float
    max_tokens: int
    topk: int
    batch_size: int
    max_workers: int
    embed_model_path: str
    cnas_db_dir: str
    temperature_db_dir: str
    general_cycle_db_dir: str
    huawei_cycle_db_dir: str
    address_db_dir: str
    cnas_collection: str
    address_collection: str
    default_cycle: str
    use_llm_verification: bool
    use_llm_location_check: bool
    must_match_threshold: float
    optional_match_threshold: float
    llm_temperature: float
    llm_max_tokens: int
    local_pdf_dir: Path
    local_md_dir: Path
    local_json_dir: Path
    final_reports_dir: Path
    reports_dir: Path

    @classmethod
    def from_env(cls) -> "AppConfig":
        """从环境变量加载配置"""
        root_dir = Path(os.getenv("PROJECT_ROOT", ROOT_DIR)).resolve()
        return cls(
            root_dir=root_dir,
            api_key=_env_str("DEEPSEEK_API_KEY", ""),
            api_base=_env_str("DEEPSEEK_API_BASE", "https://api.deepseek.com/v1"),
            model=_env_str("DEEPSEEK_MODEL", "deepseek-chat"),
            temperature=_env_float("DEEPSEEK_TEMPERATURE", 0.1),
            max_tokens=_env_int("DEEPSEEK_MAX_TOKENS", 2048),
            topk=_env_int("TOPK", 50),
            batch_size=_env_int("BATCH_SIZE", 5),
            max_workers=_env_int("MAX_WORKERS", 5),
            embed_model_path=_env_str("EMBED_MODEL_PATH", str(root_dir / "models")),
            cnas_db_dir=_env_str("CNAS_DB_DIR", str(root_dir / "vector_db" / "cnas_calibration")),
            temperature_db_dir=_env_str("TEMPERATURE_DB_DIR", str(root_dir / "vector_db" / "temperature")),
            general_cycle_db_dir=_env_str("GENERAL_CYCLE_DB_DIR", str(root_dir / "vector_db" / "general_cycle")),
            huawei_cycle_db_dir=_env_str("HUAWEI_CYCLE_DB_DIR", str(root_dir / "vector_db" / "huawei_cycle")),
            address_db_dir=_env_str("ADDRESS_DB_DIR", str(root_dir / "vector_db" / "address")),
            cnas_collection=_env_str("CNAS_COLLECTION", "calibration_data"),
            address_collection=_env_str("ADDRESS_COLLECTION", "calibration_address"),
            default_cycle=_env_str("DEFAULT_CYCLE", "12个月"),
            use_llm_verification=_env_bool("USE_LLM_VERIFICATION", True),
            use_llm_location_check=_env_bool("USE_LLM_LOCATION_CHECK", True),
            must_match_threshold=_env_float("MUST_MATCH_THRESHOLD", 0.45),
            optional_match_threshold=_env_float("OPTIONAL_MATCH_THRESHOLD", 0.45),
            llm_temperature=_env_float("LOCATION_LLM_TEMPERATURE", 0.0),
            llm_max_tokens=_env_int("LOCATION_LLM_MAX_TOKENS", 256),
            local_pdf_dir=Path(_env_str("LOCAL_PDF_DIR", str(root_dir / "local_pdf"))),
            local_md_dir=Path(_env_str("LOCAL_MD_DIR", str(root_dir / "local_md"))),
            local_json_dir=Path(_env_str("LOCAL_JSON_DIR", str(root_dir / "local_json"))),
            final_reports_dir=Path(_env_str("FINAL_REPORTS_DIR", str(root_dir / "final_reports"))),
            reports_dir=Path(_env_str("REPORTS_DIR", str(root_dir / "reports"))),
        )

    def ensure_directories(self) -> "AppConfig":
        """确保目录存在"""
        for path in [
            self.local_pdf_dir,
            self.local_md_dir,
            self.local_json_dir,
            self.final_reports_dir,
            self.reports_dir,
        ]:
            path.mkdir(parents=True, exist_ok=True)
        return self

    def with_overrides(self, **overrides) -> "AppConfig":
        """覆盖配置"""
        return replace(self, **overrides)

    def apply_environment(self) -> None:
        """应用到环境变量"""
        if self.api_key:
            os.environ["DEEPSEEK_API_KEY"] = self.api_key

    def to_runtime_namespace(self) -> SimpleNamespace:
        """转换为运行时命名空间"""
        def str_path(p):
            if isinstance(p, Path):
                try:
                    rel = p.relative_to(self.root_dir)
                    return str(rel)
                except:
                    return str(p)
            return str(p)

        return SimpleNamespace(
            API_KEY=self.api_key,
            API_BASE=self.api_base,
            MODEL=self.model,
            TEMPERATURE=self.temperature,
            MAX_TOKENS=self.max_tokens,
            TOPK=self.topk,
            BATCH_SIZE=self.batch_size,
            max_workers=self.max_workers,
            EMBED_MODEL_PATH=str_path(self.embed_model_path),
            DB_DIR=str_path(self.cnas_db_dir),
            TEMP_DB_DIR=str_path(self.temperature_db_dir),
            GENERAL_DB_DIR=str_path(self.general_cycle_db_dir),
            HUAWEI_DB_DIR=str_path(self.huawei_cycle_db_dir),
            CNAS_DB_DIR=str_path(self.cnas_db_dir),
            CNAS_COLLECTION=self.cnas_collection,
            COLLECTION=self.cnas_collection,
            ADDR_DB_DIR=str_path(self.address_db_dir),
            ADDR_COLLECTION=self.address_collection,
            MUST_MATCH_THRESHOLD=self.must_match_threshold,
            OPTIONAL_MATCH_THRESHOLD=self.optional_match_threshold,
            DEFAULT_CYCLE=self.default_cycle,
            USE_LLM_VERIFICATION=self.use_llm_verification,
            USE_LLM_LOCATION_CHECK=self.use_llm_location_check,
            LLM_TEMPERATURE=self.llm_temperature,
            LLM_MAX_TOKENS=self.llm_max_tokens,
            BASE_DIR=str_path(self.local_json_dir),
            OUTPUT_DIR=str_path(self.reports_dir),
            REPORTS_DIR=str_path(self.reports_dir),
            LOCAL_PDF_DIR=str_path(self.local_pdf_dir),
            LOCAL_MD_DIR=str_path(self.local_md_dir),
            LOCAL_JSON_DIR=str_path(self.local_json_dir),
            FINAL_REPORTS_DIR=str_path(self.final_reports_dir),
        )


def get_app_config() -> AppConfig:
    """获取应用配置"""
    return AppConfig.from_env().ensure_directories()
