from __future__ import annotations

import ast
from pathlib import Path


def test_business_services_do_not_import_core_or_infrastructure():
    source_root = Path(__file__).parents[3] / "src" / "otakuneko_services"
    forbidden = (
        "harness_core",
        "harness_application",
        "harness_adapters",
        "otakuneko_backend",
        "otakuneko_infrastructure",
    )

    for path in source_root.glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        modules = {
            node.module
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom) and node.module
        }
        modules.update(
            alias.name.split(".")[0]
            for node in ast.walk(tree)
            if isinstance(node, ast.Import)
            for alias in node.names
        )
        assert not {module for module in modules if module.split(".")[0] in forbidden}, path


def test_services_and_dtos_do_not_import_database_or_transport_sdks():
    source_root = Path(__file__).parents[3] / "src" / "otakuneko_services"
    forbidden = {"sqlite3", "psycopg", "sqlalchemy", "fastapi", "starlette", "mcp"}

    for path in source_root.glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split(".")[0])
        assert imported.isdisjoint(forbidden), path


def test_personal_domain_is_independent_of_core_business_and_infrastructure():
    source_root = Path(__file__).parents[3] / "src" / "otakuneko_personal"
    forbidden = {
        "harness_core",
        "harness_application",
        "harness_adapters",
        "harness_host",
        "otakuneko_services",
        "otakuneko_infrastructure",
        "otakuneko_backend",
        "sqlite3",
        "psycopg",
        "sqlalchemy",
        "fastapi",
        "starlette",
        "mcp",
        "openai",
    }

    for path in source_root.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        imported = {
            node.module.split(".")[0]
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom) and node.module
        }
        imported.update(
            alias.name.split(".")[0]
            for node in ast.walk(tree)
            if isinstance(node, ast.Import)
            for alias in node.names
        )
        assert imported.isdisjoint(forbidden), path


def test_personal_infrastructure_does_not_depend_on_core_or_transports():
    source_root = Path(__file__).parents[3] / "src" / "otakuneko_personal_infrastructure"
    forbidden = {
        "harness_core",
        "harness_application",
        "harness_adapters",
        "harness_host",
        "fastapi",
        "starlette",
        "mcp",
        "openai",
    }

    for path in source_root.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        imported = {
            node.module.split(".")[0]
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom) and node.module
        }
        imported.update(
            alias.name.split(".")[0]
            for node in ast.walk(tree)
            if isinstance(node, ast.Import)
            for alias in node.names
        )
        assert imported.isdisjoint(forbidden), path


def test_media_and_bangumi_mcp_catalogs_do_not_call_each_other():
    source_root = Path(__file__).parents[3] / "src" / "otakuneko_backend" / "mcp"

    def imports(path: Path) -> set[str]:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        modules = {
            node.module
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom) and node.module
        }
        modules.update(
            alias.name
            for node in ast.walk(tree)
            if isinstance(node, ast.Import)
            for alias in node.names
        )
        return modules

    media_catalog_imports = imports(source_root / "catalog.py")
    bangumi_catalog_imports = imports(source_root / "bangumi_tools.py")

    assert not any("bangumi" in module for module in media_catalog_imports)
    assert not any(
        module.startswith("otakuneko_services.media_reads")
        or module.startswith("otakuneko_services.library")
        or module == "otakuneko_backend.mcp.catalog"
        for module in bangumi_catalog_imports
    )


def test_provider_implementations_depend_only_on_business_ports():
    source_root = Path(__file__).parents[3] / "src" / "otakuneko_infrastructure" / "providers"
    allowed_ports = {
        "otakuneko_services.provider_contracts",
        "otakuneko_services.account_sync",
    }

    for path in source_root.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        services_imports = {
            node.module
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom)
            and node.module
            and node.module.startswith("otakuneko_services")
        }
        assert services_imports <= allowed_ports, (path, services_imports)


def test_repositories_do_not_reach_external_platforms():
    source_root = Path(__file__).parents[3] / "src" / "otakuneko_infrastructure"
    forbidden = {"httpx", "urllib", "urllib3", "aiohttp", "requests"}
    candidates = [source_root / "repositories.py"]
    candidates.extend(source_root.glob("*_repository.py"))

    for path in candidates:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split(".")[0])
        assert imported.isdisjoint(forbidden), path
