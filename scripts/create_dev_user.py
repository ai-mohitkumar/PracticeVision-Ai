"""Provision a local development user account through the real AuthService & DB."""

from __future__ import annotations

import argparse
import getpass
import os
import sys

from practicevision.backend.services.auth_service import AuthService
from practicevision.core.config import get_settings
from practicevision.database.models import Base
from practicevision.database.repositories import UserRepository
from practicevision.database.session import create_db_engine, create_session_factory


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Create or reset a local development user in PracticeVision's database.",
    )
    parser.add_argument("--email", default="dev@example.com", help="Developer account email.")
    parser.add_argument("--username", default="dev_user", help="Developer account username.")
    parser.add_argument(
        "--password",
        default=None,
        help="Password (defaults to PV_DEV_PASSWORD env var or interactive prompt).",
    )
    parser.add_argument(
        "--role",
        choices=("user", "admin"),
        default="user",
        help="Account role (user or admin; default: user).",
    )
    args = parser.parse_args(argv)

    settings = get_settings()
    if settings.app_env in ("production", "staging"):
        print(
            f"Refusing to run dev seeding in app_env={settings.app_env}.",
            file=sys.stderr,
        )
        return 1

    password = args.password or os.environ.get("PV_DEV_PASSWORD", "")
    if not password:
        password = getpass.getpass(f"Password for dev user '{args.username}' (min 8 chars): ")
    if len(password) < 8:
        print("Password must be at least 8 characters.", file=sys.stderr)
        return 1

    engine = create_db_engine(settings.database_url)
    Base.metadata.create_all(bind=engine)
    session_factory = create_session_factory(engine)
    auth_service = AuthService(settings)

    with session_factory() as db:
        repo = UserRepository(db)
        existing = repo.get_by_username(args.username) or repo.get_by_email(args.email)
        pw_hash = auth_service.hash_password(password)
        if existing is not None:
            existing.password_hash = pw_hash
            existing.role = args.role
            existing.is_active = True
            db.commit()
            print(f"Updated dev user '{existing.username}' ({existing.email}, role={args.role}).")
        else:
            created = repo.create(
                email=args.email,
                username=args.username,
                password_hash=pw_hash,
                role=args.role,
            )
            db.commit()
            print(f"Created dev user '{created.username}' ({created.email}, role={args.role}).")
        print("Sign in via POST /api/v1/auth/login or the desktop API Status panel.")

    engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
