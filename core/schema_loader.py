"""JSON Schema Draft 2020-12 统一加载与校验器。

禁止业务模块、适配器或配置脚本自行手写字段子集检查替代 Schema 校验。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator
from referencing import Registry, Resource

from core.errors import E_SCHEMA_NOT_FOUND, E_SCHEMA_VALIDATION_FAILED
from core.report import ValidationReport


class SchemaRegistryValidator:
    """加载指定目录下的全部 JSON Schema 并按相对路径解析 $ref。"""

    def __init__(self, schemas_root: Path) -> None:
        self.schemas_root = schemas_root.resolve()
        self._schemas: dict[str, dict[str, Any]] = {}
        self._validators: dict[str, Draft202012Validator] = {}

        resources: list[tuple[str, Resource[Any]]] = []
        for schema_file in sorted(self.schemas_root.rglob("*.schema.json")):
            rel = schema_file.relative_to(self.schemas_root).as_posix()
            with schema_file.open("r", encoding="utf-8") as fp:
                schema_doc = json.load(fp)
            Draft202012Validator.check_schema(schema_doc)
            self._schemas[rel] = schema_doc
            resource = Resource.from_contents(schema_doc)
            schema_id = schema_doc.get("$id")
            if schema_id:
                resources.append((schema_id, resource))
            resources.append((rel, resource))

        def _retrieve(uri: str) -> Resource[Any]:
            clean = uri.replace("urn:cdm-uns:schema:", "").lstrip("/")
            if clean in self._schemas:
                return Resource.from_contents(self._schemas[clean])
            for candidate_key in self._schemas:
                if clean.endswith("/" + candidate_key):
                    return Resource.from_contents(self._schemas[candidate_key])
            raise KeyError(uri)

        self._registry = Registry(retrieve=_retrieve).with_resources(resources)

    @property
    def schema_keys(self) -> list[str]:
        """返回已加载的 Schema 相对路径列表。"""
        return sorted(self._schemas.keys())

    def get_validator(self, schema_rel_path: str) -> Draft202012Validator | None:
        """获取指定相对路径 Schema 的 Draft 2020-12 校验器。"""
        normalized = schema_rel_path.replace("\\", "/")
        if normalized not in self._schemas:
            return None
        if normalized not in self._validators:
            self._validators[normalized] = Draft202012Validator(
                self._schemas[normalized],
                registry=self._registry,
            )
        return self._validators[normalized]

    def validate(self, schema_rel_path: str, payload: Any, *, path_prefix: str = "$") -> ValidationReport:
        """对任意载荷执行完整的 JSON Schema 校验。"""
        report = ValidationReport()
        validator = self.get_validator(schema_rel_path)
        if validator is None:
            report.add_error(
                E_SCHEMA_NOT_FOUND,
                f"未找到 Schema 文件：{schema_rel_path}",
                path=path_prefix,
            )
            return report

        errors = sorted(validator.iter_errors(payload), key=lambda e: list(e.absolute_path))
        for err in errors:
            if err.absolute_path:
                err_path = path_prefix + "".join(
                    f"[{seg}]" if isinstance(seg, int) else f".{seg}" for seg in err.absolute_path
                )
            else:
                err_path = path_prefix
            report.add_error(
                E_SCHEMA_VALIDATION_FAILED,
                err.message,
                path=err_path,
                context={"schema": schema_rel_path, "validator": err.validator},
            )
        return report
