# 候选版 0.2.0 测试与缺陷报告

| 项目 | 内容 |
| --- | --- |
| 日期 | 2026-12-22 |
| 版本 | 产品候选版 `0.2.0` |
| 关联门禁 | [PC-1](../reviews/gate-PC-1.md)～[PC-7](../reviews/gate-PC-7.md)、[PC-0 缺陷优先级表](../baselines/PC-0-defect-register.md)、[已知限制与豁免](../releases/known-limitations.md) |
| 结论 | P1/P2 全部关闭，DEF-011～DEF-015 与 TE-001～TE-004 关闭；DEF-016～DEF-018 按 P4 记录豁免；TE-005 为可选改进不阻塞；PC-6 回归稳定性排序修复已关闭；PC-7 无新增未关闭缺陷 |

## 1. 测试集与结果

| 测试集 | 范围 | 命令 | 结果 | 证据 |
| --- | --- | --- | --- | --- |
| 非 Docker 全量回归 | 单元 + 模拟集成 + 两个场景 + 部署安全/运维 + 候选版验收 | `.venv\Scripts\python.exe -m pytest -m "not integration" -q --junitxml docs\evidence\PC-7\non-docker.xml` | **76 passed, 5 deselected** | `docs/evidence/PC-7/non-docker.txt`、`non-docker.xml` |
| Docker 集成 | 真实模拟器容器/EMQX/IoTDB 集成 | `.venv\Scripts\python.exe -m pytest -m "integration" -q --junitxml docs\evidence\PC-7\docker.xml` | **5 passed, 76 deselected** | `docs/evidence/PC-7/docker.txt`、`docker.xml`、`docker-services.txt` |
| 契约测试集 | REST/MQTT/控制面能力 13 项 | `.venv\Scripts\python.exe scripts\run_contract_tests.py --env-file profiles\contract\environment.example.json --with-mqtt --output docs\evidence\PC-7\contract-report.json` | **13 passed, 0 failed, 0 skipped** | `docs/evidence/PC-7/contract-report.json`、`contract-report.txt` |
| 发布包验收 | 版本化部署包生成、哈希清单、解压安装 | 由 `tests/test_pc7_candidate_acceptance.py` 与 `scripts/package_release.py` 覆盖 | 通过 | `docs/evidence/PC-7/release-package-manifest.json`、`release-package-result.json` |
| 合计 | — | — | **81/81 自动化测试通过；契约 13/13** | `docs/evidence/PC-7/` |

非 Docker 76 项构成：PC-0 基线 31 项 + PC-1 新增 9 项 + PC-2 新增 4 项 + PC-3 新增 7 项 + PC-4 新增 7 项 + PC-5 新增 7 项 + PC-6 新增 8 项 + PC-7 新增 3 项。PC-7 新增 3 项位于 `tests/test_pc7_candidate_acceptance.py`：分级验证状态接口/UI/版本匹配与未验证场景；版本化发布包生成/哈希/排除敏感文件/解压安装；交付文档与已知限制完整性。

## 2. 缺陷状态

### 2.1 已关闭前置缺陷

| 编号范围 | 优先级 | 状态 | 证据 |
| --- | --- | --- | --- |
| DEF-001～DEF-004、TE-001～TE-004 | P1 | 已关闭 | PC-1 门禁记录第 2 节；PC-5 完成 TE-003 备份恢复演练与 TE-004 凭据/越权测试收口 |
| DEF-005～DEF-010、DEF-011 | P2/P3 | 已关闭 | PC-1 门禁记录第 2 节逐条正向/反向/重复/失败测试映射 |
| DEF-012～DEF-015 | P3 | 已关闭 | PC-3 门禁记录第 2 节；错误分类与对账、数据集幂等/游标、映射校验执行与审计、接入即分析只读候选边界 |
| PC-6 回归稳定性修复 | 非产品新增缺陷 | 已关闭 | `ledger/store.py::list_quality_gate_releases` 追加 `rowid DESC` 决胜，消除 Windows 时钟粒度下同时间戳排序不确定性，全量回归稳定 |

### 2.2 候选版豁免与已知限制

| 编号 | 优先级 | 处理 | 说明 |
| --- | --- | --- | --- |
| DEF-016 | P4 | 候选版记录豁免，不阻塞 PC-7 | 影响分析为配置区段级粒度，缺字段级/关系级差异与跨系统影响清单；见[已知限制](../releases/known-limitations.md) |
| DEF-017 | P4 | 候选版记录豁免，不阻塞 PC-7 | 兼容性检查未覆盖字段类型、枚举收缩、必填新增、映射版本与订阅者兼容；见[已知限制](../releases/known-limitations.md) |
| DEF-018 | P4 | 候选版已知限制（ADR Q12 已裁决） | 审批固定角色 `governance-approver`，未接企业组织/岗位/代理审批；客户环境阶段接入 |
| TE-005 | P3 | 不阻塞门禁 | 测试分类 marker 改进为可选事项；当前使用 `integration` marker 区分 Docker 集成与其余全量回归 |

## 3. 回归与证据完整性

- 两个场景在同一候选版独立配置运行：首场景 `pilot-tightening-helium` 与第二场景 `material-lot-impact` 的配置、站点、部署 profile、角色权限与模拟样例互不覆盖；PC-6 8 项场景隔离/复用测试与 PC-7 验证状态测试均通过。
- 部署安全与运维回归：干净安装、重复安装/升级、降级拒绝、站点切换、角色越权、凭据加密生命周期、备份同根/干净根恢复与 CLI 冒烟均通过。
- 契约测试 `datasetSha256` 保持 `f7895921bd71dbcb71ec42de993e8bd156161b4f0da74403bd352b9899e096ea`，默认样例未被修改。
- 验证状态接口与 UI 截图/响应快照见 `docs/evidence/PC-7/validation-status.json`；发布包与逐文件 SHA-256 清单见 `docs/evidence/PC-7/release-package-manifest.json`。
- 所有原始证据位于 `docs/evidence/PC-7/`，不包含凭据明文或主密钥。

## 4. 未验证范围（不属于候选版测试失败）

客户真实 MES/ERP/PLM/QMS/WMS 连通性与接口兼容、客户身份系统/SSO、客户网络与安全策略、生产容量/性能/SLA、客户数据语义确权、现场 FAT/SAT 与生产投运均未在候选版验证，归客户环境阶段；不得用本报告自动关闭客户现场工作项。