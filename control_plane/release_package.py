"""候选版版本化部署包生成（PC-7）。

输出：
- `cdm-uns-product-candidate-<version>.zip`：可交付源码/配置/文档/测试包（不含运行时状态、密钥与缓存）；
- `<zip>.manifest.json`：版本、文件清单、逐文件 SHA-256 与包 SHA-256；
- `<zip>.sha256`：标准 sha256sum 校验行。
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import zipfile
from typing import Any

from control_plane.version import APP_VERSION

ROOT_DIR = Path(__file__).resolve().parents[1]
PACKAGE_SCHEMA = "cdm-uns-release-package/v1"

INCLUDE_DIRS = (
    "adapters",
    "contract_tests",
    "control_plane",
    "core",
    "data",
    "ledger",
    "packages",
    "pipeline",
    "profiles",
    "scripts",
    "simulator",
    "tests",
)
INCLUDE_DOC_PATHS = (
    "docs/README.md",
    "docs/adr",
    "docs/baselines",
    "docs/operations",
    "docs/releases",
    "docs/reviews",
    "docs/specs",
    "docs/evidence/PC-7",
)
INCLUDE_TOP_FILES = (
    "docker-compose.yml",
    "pyproject.toml",
    "requirements.txt",
)
EXCLUDED_PARTS = {
    "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache",
    ".git", ".venv", "venv", "output", "dist", "build",
}
EXCLUDED_SUFFIXES = (".pyc", ".pyo", ".db", ".db-wal", ".db-shm", ".key", ".pem")
EXCLUDED_NAMES = {".env", "master.key", "deployment.json"}
EXCLUDED_PREFIXES = (".tmp",)
# 包外生成的验收元数据不放进包内，避免旧哈希/自引用快照残留
EXCLUDED_RELEASE_PATHS = {
    "docs/evidence/PC-7/release-package-manifest.json",
    "docs/evidence/PC-7/release-package.sha256",
    "docs/evidence/PC-7/release-package-result.json",
    "docs/evidence/PC-7/validation-status.json",
    # 纯脏数据沙盘演练文件不得进入客户发布包；通用只读 SQL 连接器 adapters/sql_readonly.py 保留
    "simulator/dirty_db_sandbox.py",
    "scripts/run_dirty_sandbox.py",
    "tests/test_dirty_multisource_sandbox.py",
}


def _is_excluded(rel: Path) -> bool:
    if rel.as_posix() in EXCLUDED_RELEASE_PATHS:
        return True
    if "dirty_sandbox" in rel.name:
        return True
    if any(part.endswith(".egg-info") for part in rel.parts):
        return True
    parts = set(rel.parts)
    if parts & EXCLUDED_PARTS:
        return True
    if any(part.startswith(EXCLUDED_PREFIXES) for part in rel.parts):
        return True
    if rel.name in EXCLUDED_NAMES or rel.name.startswith(".env."):
        return True
    return rel.name.endswith(EXCLUDED_SUFFIXES)


def _iter_package_files(root: Path) -> list[Path]:
    collected: dict[str, Path] = {}
    for dirname in INCLUDE_DIRS:
        base = root / dirname
        if not base.exists():
            continue
        for path in sorted(base.rglob("*")):
            if not path.is_file():
                continue
            rel = path.relative_to(root)
            if _is_excluded(rel):
                continue
            collected[rel.as_posix()] = path
    for doc_rel in INCLUDE_DOC_PATHS:
        target = root / doc_rel
        if target.is_file():
            candidates = [target]
        elif target.is_dir():
            candidates = [p for p in sorted(target.rglob("*")) if p.is_file()]
        else:
            candidates = []
        for path in candidates:
            rel = path.relative_to(root)
            if _is_excluded(rel):
                continue
            collected[rel.as_posix()] = path
    for top in INCLUDE_TOP_FILES:
        path = root / top
        if path.is_file():
            collected[top] = path
    return [collected[key] for key in sorted(collected)]


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def build_release_package(
    output_dir: Path | str,
    *,
    version: str = APP_VERSION,
    root_dir: Path | str | None = None,
    label: str = "product-candidate",
) -> dict[str, Any]:
    root = Path(root_dir) if root_dir is not None else ROOT_DIR
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    package_name = f"cdm-uns-{label}-{version}.zip"
    package_path = out / package_name
    files = _iter_package_files(root)
    if not files:
        raise RuntimeError("没有可打包的候选版文件")

    records: list[dict[str, Any]] = []
    # 先算内部清单，再按确定性时间戳写入 zip
    for path in files:
        rel = path.relative_to(root).as_posix()
        data = path.read_bytes()
        records.append({"path": rel, "size": len(data), "sha256": _sha256_bytes(data)})

    internal_manifest = {
        "schemaVersion": PACKAGE_SCHEMA,
        "product": "CDM/UNS 制造运营平台产品候选版",
        "version": version,
        "appVersion": APP_VERSION,
        "validationStatus": "simulated_contract_verified",
        "validationStatusLabel": "模拟契约已验证",
        "validationBoundary": "仅在通用模拟器契约环境验证，不代表客户真实系统已连通或现场验收完成",
        "fileCount": len(records),
        "files": records,
    }
    internal_bytes = (json.dumps(internal_manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")
    fixed_time = (2026, 12, 22, 0, 0, 0)

    tmp_path = package_path.with_suffix(".zip.tmp")
    with zipfile.ZipFile(tmp_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for path in files:
            rel = path.relative_to(root).as_posix()
            info = zipfile.ZipInfo(rel, date_time=fixed_time)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            zf.writestr(info, path.read_bytes())
        manifest_info = zipfile.ZipInfo("RELEASE_MANIFEST.json", date_time=fixed_time)
        manifest_info.compress_type = zipfile.ZIP_DEFLATED
        manifest_info.external_attr = 0o644 << 16
        zf.writestr(manifest_info, internal_bytes)
    os.replace(tmp_path, package_path)

    package_sha = _sha256_bytes(package_path.read_bytes())
    sidecar = {
        "schemaVersion": PACKAGE_SCHEMA,
        "product": internal_manifest["product"],
        "version": version,
        "appVersion": APP_VERSION,
        "validationStatus": internal_manifest["validationStatus"],
        "validationStatusLabel": internal_manifest["validationStatusLabel"],
        "validationBoundary": internal_manifest["validationBoundary"],
        "builtAt": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "packageFile": package_name,
        "packageSize": package_path.stat().st_size,
        "packageSha256": package_sha,
        "fileCount": len(records),
        "files": records,
    }
    manifest_path = out / f"{package_name}.manifest.json"
    manifest_path.write_text(json.dumps(sidecar, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    sha_path = out / f"{package_name}.sha256"
    sha_path.write_text(f"{package_sha}  {package_name}\n", encoding="utf-8")

    return {
        "schemaVersion": PACKAGE_SCHEMA,
        "version": version,
        "appVersion": APP_VERSION,
        "packagePath": str(package_path),
        "manifestPath": str(manifest_path),
        "sha256Path": str(sha_path),
        "packageSha256": package_sha,
        "packageSize": package_path.stat().st_size,
        "fileCount": len(records),
        "validationStatusLabel": "模拟契约已验证",
        "validationBoundary": "仅在通用模拟器契约环境验证，不代表客户真实系统已连通或现场验收完成",
    }