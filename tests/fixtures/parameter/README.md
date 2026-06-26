# 参数核验 per-family fixtures

每个仪器族在 `tests/fixtures/parameter/<family>/param_rows.json` 放若干**合成参数行**，
供该族规则/handler 的单元测试复用，无需 chromadb / 真实证书数据即可运行。

## 文件格式

`param_rows.json` 是一个数组，每个元素是一条参数行 + 期望标注：

```json
{
  "__expected": {
    "intent": "pass | fail | review",
    "semantic_target": "frequency_accuracy",
    "note": "用途说明"
  },
  "项目名称": "...",
  "数据明细": { "...": "..." },
  "__normalized_fields": { "...": "..." },
  "__parameter_contract": { "semantic_target": "...", "...": "..." }
}
```

约定：
- `__expected.semantic_target` 必须落在该 family 的 rule_set 白名单内
  （由 `tests/test_family_fixtures.py` 守护）。
- `intent` 只是该行设计意图，真正 PASS/FAIL/REVIEW 判定需经完整流水线（含 KB），
  在主仓库环境跑；worktree 仅校验结构与白名单一致性。

## 维护者

各仪器族 owner 维护自己 `<family>/` 下的 fixtures（见 PROFILE_ARCHITECTURE.md §6.3 分工地图）。
新增一条样例只动本族目录，不影响其他族。
