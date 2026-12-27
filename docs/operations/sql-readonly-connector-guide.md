# 只读 SQL 视图连接器接入规范与客户示例配置

适用范围：[adapters/sql_readonly.py](../../adapters/sql_readonly.py) 通用只读 SQL 视图连接器（`connector_type="sql-readonly"`）。

## 一、生产接入红线

1. **只读打开与最小授权**：仅通过 SQLite `mode=ro` + `PRAGMA query_only` 打开源库；`allowed_tables` 必须按客户只读视图逐表、逐列声明，禁止 `SELECT *` 或未声明列。
2. **来源信任锚点**：注册连接器时显式配置 `enforcedDataOrigin`（`production` / `synthetic_demo` / `simulation`）。生产通道必须配置为 `production`；报文自报不同来源时由平台隔离并返回 `E_GOV_ORIGIN_OVERRIDE_FORBIDDEN`，未配置信任锚点时不得通过报文自报升级为 `production`。
3. **生产 PLM 生命周期过滤**：面向生产 PLM 的只读视图必须显式带入生命周期状态过滤条件，例如仅放行 `STATE = 'RELEASED'` 或批产冻结版本，排除草稿、工艺仿真预研方案与未发布版本。不得将全量 PLM 主表直接配置为接入查询。

## 二、客户接入示例配置（生产 PLM 只读视图）

```json
{
  "connectorId": "customer-plm-readonly",
  "connectorType": "sql-readonly",
  "systemKind": "PLM",
  "enforcedDataOrigin": "production",
  "databasePath": "D:/plm-readonly/plm_view.sqlite",
  "allowedTables": {
    "PLM_RELEASED_ROUTE_V": ["ROUTE_ID", "WORK_ORDER_ID", "STATE", "REV", "UPDATED_AT"],
    "PLM_RELEASED_TOLERANCE_V": [
      "POINT_ID", "WORK_POINT_CODE", "STANDARD_KIND", "STANDARD_ID", "STANDARD_REV",
      "TARGET_VALUE", "LOWER_LIMIT", "UPPER_LIMIT", "ENGINEERING_UNIT",
      "WORK_ORDER_ID", "STATE", "REV", "UPDATED_AT"
    ]
  },
  "queries": {
    "read_routes": {
      "sql": "SELECT ROUTE_ID, WORK_ORDER_ID, STATE, REV, UPDATED_AT FROM PLM_RELEASED_ROUTE_V WHERE STATE = 'RELEASED'",
      "sourceTable": "PLM_RELEASED_ROUTE_V",
      "recordIdColumn": "ROUTE_ID",
      "sourceVersionColumn": "REV",
      "shape": "items"
    },
    "read_tolerance": {
      "sql": "SELECT POINT_ID, WORK_POINT_CODE, STANDARD_KIND, STANDARD_ID, STANDARD_REV, TARGET_VALUE, LOWER_LIMIT, UPPER_LIMIT, ENGINEERING_UNIT, WORK_ORDER_ID, STATE, REV, UPDATED_AT FROM PLM_RELEASED_TOLERANCE_V WHERE STATE = 'RELEASED'",
      "sourceTable": "PLM_RELEASED_TOLERANCE_V",
      "recordIdColumn": "POINT_ID",
      "sourceVersionColumn": "REV",
      "shape": "items"
    },
    "incremental_tolerance": {
      "sql": "SELECT POINT_ID, WORK_POINT_CODE, STANDARD_KIND, STANDARD_ID, STANDARD_REV, TARGET_VALUE, LOWER_LIMIT, UPPER_LIMIT, ENGINEERING_UNIT, WORK_ORDER_ID, STATE, REV, UPDATED_AT FROM PLM_RELEASED_TOLERANCE_V WHERE STATE = 'RELEASED' AND (UPDATED_AT > ? OR (UPDATED_AT = ? AND POINT_ID > ?)) ORDER BY UPDATED_AT, POINT_ID LIMIT ?",
      "sourceTable": "PLM_RELEASED_TOLERANCE_V",
      "recordIdColumn": "POINT_ID",
      "sourceVersionColumn": "REV",
      "cursorTimeColumn": "UPDATED_AT",
      "cursorIdColumn": "POINT_ID",
      "cursorTimeFormat": "utc",
      "cursorIdType": "text",
      "incremental": true,
      "pageSize": 200,
      "maxRows": 1000,
      "shape": "items"
    }
  }
}
```

> 说明：上述 SQL 中的 `WHERE STATE = 'RELEASED'` 是生产 PLM 只读视图的强制过滤条件；客户应按其 PLM 厂商的实际字段名（如 `LIFECYCLE_STATE` / `VERSION_STATUS`）替换，但必须保留“仅已发布/批产冻结版本”的语义。连接器注册与查询加载阶段仍会拒绝写关键字、多语句、注释绕过和未授权表列。