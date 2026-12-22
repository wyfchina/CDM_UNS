# PC-0 基线测试报告

| 项目 | 内容 |
| --- | --- |
| 基线 commit | `637cba4`（`docs: finalize ADR 0001 and index candidate-version docs`） |
| 分支 | `refactor/cdm-uns-ontology-operations` |
| 执行日期 | 2026-12-21 |
| 执行人 | 项目负责人（AI 代理执行） |
| 关联文档 | [产品候选版开发计划](../product-candidate-development-plan.md)、[ADR 0001](../adr/0001-product-candidate-validation-boundary.md)、[ADR 0002](../adr/0002-candidate-technical-baseline.md) |

> PC-0 配套交付物：[Q1–Q15 追踪表](PC-0-q-traceability.md)、[缺陷优先级表](PC-0-defect-register.md)、[工作包依赖图与任务清单](PC-0-work-package-dependency.md)。

## 1. 基线定义

- 代码基线为 commit `637cba4`。执行测试时工作树相对该 commit 仅有文档改动（ADR 0002、`docs/evidence/PC-0/` 证据文件、本报告），未修改任何代码、配置或测试文件。
- 基线包含全部 32 个已编写用例：非 Docker 测试 31 个 + 依赖 Docker 的集成测试 1 个。
- 测试选择使用 `pyproject.toml` 已声明的 `integration` marker，未改动测试代码。

## 2. 执行环境

| 项 | 值 |
| --- | --- |
| 操作系统 | Microsoft Windows 11 专业工作站版 |
| Python | 3.10.11（仓库 `.venv` 虚拟环境） |
| pytest | 9.2.0 |
| Docker Engine | 29.7.2（Docker Desktop，compose 服务持续运行） |
| EMQX 镜像 | `emqx/emqx:5.8`（容器 `cdm-uns-emqx`，状态 healthy） |
| IoTDB 镜像 | `apache/iotdb:1.3.3-standalone`（容器 `cdm-uns-iotdb`，状态 healthy） |

Docker 服务快照见 [docker-services.txt](../evidence/PC-0/docker-services.txt)。

## 3. 执行命令与结果

### 3.1 非 Docker 测试

```powershell
.venv\Scripts\python.exe -m pytest -m "not integration" -q --durations=10 --junitxml="docs\evidence\PC-0\non-docker.xml"
```

结果：`31 passed, 1 deselected, 2 warnings in 32.00s`（JUnit 记录耗时 31.968s，退出码 0）。

证据：[non-docker.txt](../evidence/PC-0/non-docker.txt)、[non-docker.xml](../evidence/PC-0/non-docker.xml)。

### 3.2 依赖 Docker 的集成测试

前提：`docker compose ps` 显示 EMQX 与 IoTDB 均为 healthy（容器已在此前启动，本报告未重启容器）。

```powershell
.venv\Scripts\python.exe -m pytest -m "integration" -q --junitxml="docs\evidence\PC-0\docker.xml"
```

结果：`1 passed, 31 deselected, 2 warnings in 14.89s`（JUnit 记录耗时 14.368s，退出码 0）。

证据：[docker.txt](../evidence/PC-0/docker.txt)、[docker.xml](../evidence/PC-0/docker.xml)。

## 4. 逐文件统计

分类依据文件头说明与测试用途判断（仓库目前只区分 `integration` 与非 `integration`，单元测试与模拟集成测试没有各自 marker）：

| 测试文件 | 分类 | 用例数 | 通过 | 失败 | 跳过 |
| --- | --- | ---: | ---: | ---: | ---: |
| tests/test_core_rules.py | 单元测试（离线规则/契约） | 5 | 5 | 0 | 0 |
| tests/test_ledger_and_pipeline.py | 单元测试（离线账本与管道） | 3 | 3 | 0 | 0 |
| tests/test_governance_studio.py | 模拟集成（控制面 API） | 1 | 1 | 0 | 0 |
| tests/test_integration_factory.py | 模拟集成（连接器/映射/数据集） | 1 | 1 | 0 | 0 |
| tests/test_phase2_control_plane.py | 模拟集成（控制面 API/WS） | 2 | 2 | 0 | 0 |
| tests/test_phase2_wave2c.py | 模拟集成（控制面/UNS/外部探活） | 5 | 5 | 0 | 0 |
| tests/test_phase3_wave3a.py | 模拟集成（本体投影/FDL） | 2 | 2 | 0 | 0 |
| tests/test_phase4_action_closure.py | 模拟集成（业务动作闭环） | 1 | 1 | 0 | 0 |
| tests/test_phase4_business_actions.py | 模拟集成（业务动作） | 1 | 1 | 0 | 0 |
| tests/test_phase5_integrations.py | 模拟集成（集成调用） | 1 | 1 | 0 | 0 |
| tests/test_phase6_change_governance.py | 模拟集成（变更治理） | 2 | 2 | 0 | 0 |
| tests/test_scenario_layer.py | 模拟集成（场景层） | 4 | 4 | 0 | 0 |
| tests/test_vc_replay_and_bugs.py | 模拟集成（回放适配/隔离） | 3 | 3 | 0 | 0 |
| tests/test_integration_t01_t10.py | Docker 集成（EMQX + IoTDB 实跑） | 1 | 1 | 0 | 0 |
| **合计** | | **32** | **32** | **0** | **0** |

## 5. 结论与已知事项

- 基线全绿：32/32 通过，与《业务逻辑一致性审查》记录的“32 passed”一致，未发现回归或环境性失败；本轮不产生新的测试失败类缺陷。
- 非阻塞告警（2 条，均来自第三方库，不影响基线成立）：
  - `fastapi.telemetry` 引用已弃用的 `opentelemetry._logs` 模块；
  - `starlette.testclient` 提示 `httpx` 用法弃用。
- 基线全绿不等于业务闭环完备：审查文档列出的高优先级缺口仍然存在，后续在 PC-1 缺陷编号表中追踪。
- 证据文件位于 `docs/evidence/PC-0/`：`non-docker.txt`、`non-docker.xml`、`docker.txt`、`docker.xml`、`docker-services.txt`。
- 复现方式：在基线 commit 上准备 `.venv` 并安装依赖，启动 `docker compose up -d` 等待两个容器 healthy，然后依次执行第 3.1、3.2 节命令。