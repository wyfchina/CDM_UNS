# 交接包：BL6-01 `sc-cdm-core` v0.3.0、零依赖通用适配客户端与 `planning_scenario` 正式登记

- 分支：`agent/bl6-01-sc-cdm-core-v03-client`
- 基准提交：`4e07ca6716b3ffa694b2105674bb211210eb5e1d`（`origin/main`，Merge pull request #20，含 `docs/tasks/BL6-01.md`）
- 实际改动文件列表：
  - `packages/sc_cdm_core/pyproject.toml`（在 Owned Paths 内：版本 `0.2.0` → `0.3.0`，依赖严格保持 `["jsonschema>=4.20,<5.0"]`）
  - `packages/sc_cdm_core/README.md`（在 Owned Paths 内：补充 v0.3.0 变更说明）
  - `packages/sc_cdm_core/linter.py`（在 Owned Paths 内：正式登记 `planning_scenario` 视图域与允许前缀，补充 `planning_`、`scenario_` 禁用前缀）
  - `packages/sc_cdm_core/views.py`（在 Owned Paths 内：登记 `planning_scenario -> planningScenarioSha256`）
  - `packages/sc_cdm_core/client.py`（在 Owned Paths 内：新增零三方依赖轻量适配客户端）
  - `packages/sc_cdm_core/__init__.py`（在 Owned Paths 内：导出新增符号并更新 `__all__`）
  - `control_plane/anchor_bundle.py`（在 Owned Paths 内：移除 `_scan_domain_view()` 对 `planning_scenario` 的临时映射 workaround，直接调用 `sc_cdm_core.scan_domain_view_leakage()`）
  - `tests/test_sc_cdm_core_client.py`（在 Owned Paths 内：新增 16 条测试，覆盖正反例、回环免代理、5 条接口与 AST 零禁止依赖检查）
  - `tests/test_sc_cdm_core_linter.py`（在 Owned Paths 内：同步 wheel 文件名断言为 `0.3.0` 并断言含 `client.py`，补充 `planning_scenario` 用例）
  - `tests/test_sc_cdm_core_schemas.py`（**版本同步 1 行**：第 575 行 `version = "0.2.0"` → `version = "0.3.0"`，未改其余内容）
  - `docs/reviews/handoffs/BL6-01-handoff.md`（在 Owned Paths 内：本文件）
- 需主审集中收口的共享文件变更：无（仅 `tests/test_sc_cdm_core_schemas.py:575` 同步 0.3.0 版本号断言）。

## 自检结果

| 命令 | 环境（Linux/Windows、有无 Docker/浏览器） | 状态（PASS/FAIL/未执行） | 结果摘要 |
| --- | --- | --- | --- |
| `.venv\Scripts\python.exe scripts\validate_contracts.py` | Windows（Python 3.10.11，沙箱） | PASS | `overall_passed=True`，9/9 项全部 PASS |
| `.venv\Scripts\python.exe -m pytest tests\test_sc_cdm_core_client.py tests\test_sc_cdm_core_linter.py tests\test_sc_cdm_core_schemas.py tests\test_wave3_cross_product_pilots.py -k "not wheel_build_smoke" -v` | Windows（Python 3.10.11，沙箱） | PASS | `173 passed, 1 deselected in 6.19s` |
| `.venv\Scripts\python.exe -m pytest tests\test_sc_cdm_core_linter.py -k "wheel_build_smoke" -v` | Windows（Python 3.10.11，联网） | PASS | `1 passed in 8.08s`，生成 `sc_cdm_core-0.3.0-py3-none-any.whl` 并含 `client.py` 与 11 份 Schema |
| 清空 `PYTHONUTF8`/`PYTHONIOENCODING`/代理变量运行 `.venv\Scripts\python.exe -m pytest tests --ignore=tests/e2e -m "not integration and not e2e" -q` | Windows（Python 3.10.11，无网沙箱） | PASS（有效 503/503） | `502 passed, 5 deselected, 1 failed`；唯一失败为无网沙箱无法拉取 `setuptools>=61` 的 `wheel_build_smoke`（上一行已联网单跑 PASS），零 `PytestUnhandledThreadExceptionWarning` |
| Docker 集成 / Playwright E2E | 本任务仅改基础包与 `anchor_bundle` 内部域名调用 | 未执行 | 未改动容器交互、前端页面与静态 JS；留待 GitHub Actions `offline-gates` 与跨仓接入阶段复验 |

## 已知边界与风险说明

- `packages/sc_cdm_core/client.py` 仅使用 Python 标准库与包内模块，不引入 `httpx`、`requests`、`fastapi` 或仓库上层模块；
- 通用客户端仅覆盖 HTTP 通信、回环免代理、离线验签、`ExternalIdMap` 双向查表与 R6 G2–G5 门禁，各专业工具的领域语义映射仍须在 Phase 2/3（`VSMTool`/`Layout`/`Anylo`/`DFactory`）各自仓库 `integrations/cdm_uns/` 内完成。
