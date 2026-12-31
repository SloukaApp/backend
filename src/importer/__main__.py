"""Offline dictionary operator. Run with python -m src.importer --help."""

import argparse
import asyncio
import sys
from pathlib import Path
from uuid import UUID

import httpx
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError

from src.core.config import DatabaseSettings
from src.core.db import build_engine, build_session_factory
from src.core.uow import UnitOfWork
from src.importer.catalog import fetch
from src.importer.pipeline.release import build, check_lookup, ensure, publish
from src.modules.dictionaries.errors import InvalidReleaseError
from src.modules.dictionaries.service import DictionaryService


def _expected(value: str) -> UUID | None:
    return None if value == "none" else UUID(value)


def arguments() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Build and activate a local Slouka dictionary")
    actions = parser.add_subparsers(dest="command", required=True)
    for action, description in (
        ("fetch", "download and verify the pinned assets without connecting to PostgreSQL"),
        ("build", "compile verified files into a validated, inactive release"),
        ("update", "build, validate and activate in one run using local files"),
    ):
        command = actions.add_parser(action, help=description)
        command.add_argument("--root", type=Path, default=Path("var/dictionary"))
    actions.add_parser("ensure", help="activate the pinned release, downloading only if missing")
    actions.add_parser("status", help="show the active release")
    for action in ("validate", "activate", "rollback"):
        command = actions.add_parser(action)
        command.add_argument("release", type=UUID)
        if action != "validate":
            command.add_argument(
                "--expected",
                required=True,
                type=_expected,
                help="current release UUID, or none on first use",
            )
    return parser


async def run(args: argparse.Namespace) -> str:
    if args.command == "fetch":
        fetch(args.root)
        return "Verified all dictionary assets."
    engine = build_engine(DatabaseSettings().db)
    try:
        uow = UnitOfWork(build_session_factory(engine))
        service = DictionaryService(uow)
        if args.command == "ensure":
            return (await ensure(uow, service)).model_dump_json()
        if args.command == "build":
            return (await build(args.root, uow, service)).model_dump_json()
        if args.command == "validate":
            async with uow:
                result = await service.validate(args.release)
            await check_lookup(uow, result.id)
            return result.model_dump_json()
        if args.command in ("activate", "rollback"):
            await publish(uow, service, args.release, args.expected)
            return str(args.release)
        async with uow:
            current = await service.active_id()
            if args.command == "status":
                if current is None:
                    return "none"
                return (await service.info(current)).model_dump_json()
        result = await build(args.root, uow, service)
        await publish(uow, service, result.id, current)
        return result.model_dump_json()
    finally:
        await engine.dispose()


def main() -> None:
    args = arguments().parse_args()
    try:
        print(asyncio.run(run(args)))
    except ValidationError:
        sys.exit("Invalid dictionary record or database configuration.")
    except InvalidReleaseError as exc:
        sys.exit(f"Release rejected: {exc}")
    except SQLAlchemyError:
        sys.exit("Dictionary operation failed. Check database and release state.")
    except httpx.HTTPError:
        sys.exit("Dictionary download failed.")
    except (OSError, ValueError) as exc:
        sys.exit(f"Dictionary input failure: {exc}")


if __name__ == "__main__":
    main()
