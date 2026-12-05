"""CLI helper for administrators to issue local/dev activation licenses directly."""

from __future__ import annotations

import argparse

from practicevision.backend.services.activation_service import ActivationService
from practicevision.backend.services.auth_service import AuthService
from practicevision.core.config import get_settings
from practicevision.database.models import Base
from practicevision.database.session import create_db_engine, create_session_factory


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Issue a PracticeVision AI desktop activation license key.",
    )
    parser.add_argument("--label", default="Local Workstation License", help="License label.")
    parser.add_argument("--max-devices", type=int, default=2, help="Maximum bound devices.")
    parser.add_argument("--days", type=int, default=90, help="Expiration in days (0 for none).")
    parser.add_argument("--username", default=None, help="Optional assigned username.")
    args = parser.parse_args(argv)

    settings = get_settings()
    engine = create_db_engine(settings.database_url)
    Base.metadata.create_all(bind=engine)
    factory = create_session_factory(engine)
    service = ActivationService(AuthService(settings))

    with factory() as db:
        row, raw_key = service.issue_license(
            db,
            label=args.label,
            max_devices=args.max_devices,
            expires_in_days=None if args.days <= 0 else args.days,
            issued_by_user_id=None,
            assigned_username=args.username,
        )
        db.commit()
        print("Activation License Issued (store key securely; it is never saved in plaintext):")
        print(f"  License ID : {row.id}")
        print(f"  Prefix     : {row.key_prefix}")
        print(f"  Label      : {row.label}")
        print(f"  Max Devices: {row.max_devices}")
        print(f"  Key        : {raw_key}")

    engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
