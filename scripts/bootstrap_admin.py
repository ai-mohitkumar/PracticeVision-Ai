"""Secure administrator bootstrap and audited recovery CLI for PracticeVision AI."""

from __future__ import annotations

import argparse
import getpass
import os
import sys

from sqlalchemy import func, select

from practicevision.backend.services.auth_service import AuthService
from practicevision.core.config import get_settings
from practicevision.database.models import Base, User
from practicevision.database.repositories import ActivationRepository, UserRepository
from practicevision.database.session import create_db_engine, create_session_factory


def _resolve_password(args: argparse.Namespace, app_env: str) -> str:
    password = args.password or os.environ.get("PV_ADMIN_PASSWORD", "")
    if not password:
        password = getpass.getpass(f"Password for administrator '{args.username}': ")
    min_len = 12 if app_env in ("production", "staging") else 8
    if len(password) < min_len:
        raise ValueError(
            f"Administrator password must be at least {min_len} characters in app_env={app_env}."
        )
    return password


def run_admin_bootstrap(argv: list[str] | None = None) -> int:
    """Create initial administrator or perform audited admin account recovery."""
    parser = argparse.ArgumentParser(
        description="Bootstrap initial PracticeVision AI administrator or recover access.",
    )
    parser.add_argument("--email", default="admin@practicevision.local", help="Admin email.")
    parser.add_argument("--username", default="admin", help="Admin username.")
    parser.add_argument(
        "--password",
        default=None,
        help="Admin password (or set PV_ADMIN_PASSWORD / interactive prompt).",
    )
    parser.add_argument(
        "--recover",
        action="store_true",
        help="Recover an existing administrator password and restore active status.",
    )
    parser.add_argument(
        "--confirm-recovery",
        action="store_true",
        help="Explicit operator confirmation required when --recover is used.",
    )
    args = parser.parse_args(argv)

    settings = get_settings()
    try:
        password = _resolve_password(args, settings.app_env)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    engine = create_db_engine(settings.database_url)
    Base.metadata.create_all(bind=engine)
    factory = create_session_factory(engine)

    try:
        with factory() as db:
            user_repo = UserRepository(db)
            act_repo = ActivationRepository(db)
            admin_count = int(
                db.scalar(select(func.count(User.id)).where(func.lower(User.role) == "admin")) or 0
            )

            if args.recover:
                if not args.confirm_recovery:
                    print(
                        "Recovery requires --confirm-recovery after verifying operator identity.",
                        file=sys.stderr,
                    )
                    return 1
                target = user_repo.get_by_username(args.username) or user_repo.get_by_email(
                    args.email
                )
                if target is None or target.role.lower() != "admin":
                    print(
                        f"Administrator account '{args.username}' not found.",
                        file=sys.stderr,
                    )
                    return 1
                target.password_hash = AuthService.hash_password(password)
                target.is_active = True
                act_repo.record_audit_event(
                    event_type="admin_recovered",
                    actor_user_id=target.id,
                    target_id=target.id,
                    result="success",
                    detail={"username": target.username, "method": "cli_recovery"},
                )
                db.commit()
                print(f"Administrator '{target.username}' recovered and active.")
                return 0

            if admin_count > 0:
                print(
                    "Refusing repeated bootstrap: an administrator already exists. "
                    "Use --recover --confirm-recovery for audited password reset.",
                    file=sys.stderr,
                )
                return 1

            if (
                user_repo.get_by_username(args.username) is not None
                or user_repo.get_by_email(args.email) is not None
            ):
                print(
                    "Username or email is already claimed by a non-admin account.",
                    file=sys.stderr,
                )
                return 1

            admin = user_repo.create(
                email=args.email,
                username=args.username,
                password_hash=AuthService.hash_password(password),
                role="admin",
            )
            act_repo.record_audit_event(
                event_type="admin_bootstrapped",
                actor_user_id=admin.id,
                target_id=admin.id,
                result="success",
                detail={"username": admin.username},
            )
            db.commit()
            print(f"Bootstrapped initial administrator '{admin.username}' (id={admin.id}).")
            return 0
    finally:
        engine.dispose()


if __name__ == "__main__":
    raise SystemExit(run_admin_bootstrap())
