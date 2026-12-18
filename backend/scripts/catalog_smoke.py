from __future__ import annotations

import argparse
import asyncio
import json
import os
from dataclasses import asdict, replace
from pathlib import Path

from otakuneko_infrastructure.database import SqliteDatabase
from otakuneko_infrastructure.provider_registry import ProviderConfig, build_registry
from otakuneko_infrastructure.providers.bangumi.archive import BangumiArchiveImporter
from otakuneko_infrastructure.repository_sets import SqliteRepositorySet
from otakuneko_services.catalog import CatalogSearchRequest, CatalogService
from otakuneko_services.contracts import ServiceError
from otakuneko_services.identity import IdentityService


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Local Media Catalog smoke (no writes to old data)"
    )
    parser.add_argument("--sqlite", default=".artifacts/catalog-smoke.sqlite3")
    parser.add_argument("--setup-secret", default=os.environ.get("OTAKUNEKO_LOCAL_SETUP_SECRET"))
    parser.add_argument("--query", required=True)
    parser.add_argument("--limit", type=int, default=10)
    parser.add_argument("--include-private", action="store_true")
    parser.add_argument(
        "--enable",
        action="append",
        choices=("bangumi", "tmdb", "openlibrary"),
        default=[],
        help="Explicitly enable a provider for this smoke; default is none.",
    )
    parser.add_argument(
        "--archive-dir",
        action="append",
        default=[],
        help="Directory containing already-downloaded Bangumi archive *.jsonlines files.",
    )
    parser.add_argument("--import-archive", action="store_true")
    return parser


def _provider_configs(args: argparse.Namespace) -> list[ProviderConfig]:
    archive_paths: list[str] = []
    for directory in args.archive_dir:
        archive_paths.extend(str(path) for path in sorted(Path(directory).glob("*.jsonlines")))
    return [
        ProviderConfig(
            provider_id="bangumi",
            enabled="bangumi" in args.enable,
            archive_paths=tuple(archive_paths),
        ),
        ProviderConfig(
            provider_id="tmdb",
            enabled="tmdb" in args.enable,
            api_key=os.environ.get("OTAKUNEKO_TMDB_API_KEY"),
            access_token=os.environ.get("OTAKUNEKO_TMDB_ACCESS_TOKEN"),
        ),
        ProviderConfig(provider_id="openlibrary", enabled="openlibrary" in args.enable),
    ]


async def _run(args: argparse.Namespace) -> int:
    path = Path(args.sqlite)
    repositories = SqliteRepositorySet(SqliteDatabase(path))
    repositories.migrate()
    identity = IdentityService(repositories, local_setup_secret=args.setup_secret)
    try:
        owner = identity.get_local_owner()
    except ServiceError:
        owner = None
    if owner is None:
        if not args.setup_secret:
            print("FAIL: no local owner; set --setup-secret or OTAKUNEKO_LOCAL_SETUP_SECRET")
            return 2
        identity.initialize_local_owner(args.setup_secret, display_name="Catalog Smoke")
    context = identity.context_from_session(identity.issue_local_session())
    registry = build_registry(_provider_configs(args))
    service = CatalogService(repositories, registry)
    maintenance_context = replace(context, scopes=context.scopes | {"catalog.maintain"})
    if args.import_archive:
        if "bangumi" not in args.enable or not args.archive_dir:
            print("FAIL: --import-archive requires --enable bangumi and --archive-dir")
            return 2
        archive_paths = [
            str(path)
            for directory in args.archive_dir
            for path in Path(directory).glob("*.jsonlines")
        ]
        importer = BangumiArchiveImporter(archive_paths)
        manifest = importer.manifest()
        entities = [entity async for entity in importer.read()]
        result = await service.import_entities(
            maintenance_context,
            provider_id="bangumi",
            snapshot_version=manifest.snapshot_version,
            entities=entities,
            checksum=manifest.checksum,
        )
        print(json.dumps(asdict(result), ensure_ascii=False, sort_keys=True))
    result = await service.search(
        context,
        CatalogSearchRequest(
            query=args.query,
            include_private=args.include_private,
            limit=args.limit,
        ),
    )
    safe_items = []
    for item in result.items:
        safe_items.append(asdict(item))
    print(
        json.dumps(
            {
                "query": result.query,
                "items": safe_items,
                "providers": [asdict(status) for status in result.providers],
                "partial": result.partial,
                "next_cursor": result.next_cursor,
            },
            ensure_ascii=False,
            sort_keys=True,
        )
    )
    return 0


def main() -> int:
    return asyncio.run(_run(_parser().parse_args()))


if __name__ == "__main__":
    raise SystemExit(main())
