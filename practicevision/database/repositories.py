"""Repository layer encapsulating persistence, usage aggregation, and retention."""

from __future__ import annotations

from collections import defaultdict
from datetime import UTC, datetime, timedelta
from typing import Any, cast

from sqlalchemy import CursorResult, delete, func, or_, select
from sqlalchemy.orm import Session

from practicevision.ai.explanation import PracticeExplanation
from practicevision.ai.provider import ProviderUsage
from practicevision.ai.verification import VerificationResult
from practicevision.database.models import (
    ActivationAuditEvent,
    ActivationDevice,
    ActivationLicense,
    Explanation,
    PracticeSession,
    ProviderConfiguration,
    Question,
    UsageRecord,
    User,
)
from practicevision.question_engine.schemas import ParsedQuestion


class UserRepository:
    """Data-access operations for User accounts."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def get_by_id(self, user_id: str) -> User | None:
        return self._session.get(User, user_id)

    def get_by_email(self, email: str) -> User | None:
        stmt = select(User).where(User.email == email.lower().strip())
        return self._session.scalar(stmt)

    def get_by_username(self, username: str) -> User | None:
        stmt = select(User).where(User.username == username.strip())
        return self._session.scalar(stmt)

    def create(
        self,
        *,
        email: str,
        username: str,
        password_hash: str,
        role: str = "user",
    ) -> User:
        normalized_role = role.strip().lower()
        if normalized_role not in ("user", "admin"):
            normalized_role = "user"
        user = User(
            email=email.lower().strip(),
            username=username.strip(),
            password_hash=password_hash,
            role=normalized_role,
        )
        self._session.add(user)
        self._session.flush()
        return user

    def touch_last_active(self, user_id: str) -> None:
        user = self.get_by_id(user_id)
        if user is not None:
            user.last_active_at = datetime.now(UTC)
            self._session.flush()

    def get_global_counts(self) -> tuple[int, int]:
        total = int(self._session.scalar(select(func.count(User.id))) or 0)
        active = int(
            self._session.scalar(select(func.count(User.id)).where(User.is_active.is_(True))) or 0
        )
        return total, active

    def list_paginated(
        self,
        *,
        search: str | None = None,
        role: str | None = None,
        is_active: bool | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[User], int]:
        stmt = select(User)
        if search and search.strip():
            term = f"%{search.strip()}%"
            stmt = stmt.where(
                or_(
                    User.username.ilike(term),
                    User.email.ilike(term),
                    User.id.ilike(term),
                )
            )
        if role and role.strip():
            stmt = stmt.where(User.role == role.strip().lower())
        if is_active is not None:
            stmt = stmt.where(User.is_active.is_(is_active))

        total = int(self._session.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
        offset = max(0, (page - 1) * page_size)
        rows = list(
            self._session.scalars(
                stmt.order_by(User.created_at.desc()).offset(offset).limit(page_size)
            ).all()
        )
        return rows, total


class PracticeRepository:
    """Data-access operations for practice sessions, questions, explanations, and usage."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def create_session(
        self,
        *,
        user_id: str,
        title: str = "Practice Session",
        adapter_name: str = "generic_practice",
        retention_days: int = 30,
    ) -> PracticeSession:
        expires_at = datetime.now(UTC) + timedelta(days=retention_days)
        record = PracticeSession(
            user_id=user_id,
            title=title,
            adapter_name=adapter_name,
            screenshot_stored=False,
            expires_at=expires_at,
        )
        self._session.add(record)
        self._session.flush()
        return record

    def get_session(self, session_id: str) -> PracticeSession | None:
        return self._session.get(PracticeSession, session_id)

    def list_user_sessions(self, user_id: str, *, limit: int = 50) -> list[PracticeSession]:
        stmt = (
            select(PracticeSession)
            .where(PracticeSession.user_id == user_id)
            .order_by(PracticeSession.created_at.desc())
            .limit(limit)
        )
        return list(self._session.scalars(stmt).all())

    def delete_session(self, *, session_id: str, user_id: str) -> bool:
        stmt = delete(PracticeSession).where(
            PracticeSession.id == session_id,
            PracticeSession.user_id == user_id,
        )
        result = cast(CursorResult[Any], self._session.execute(stmt))
        self._session.expire_all()
        return (result.rowcount or 0) > 0

    def delete_user_records(self, user_id: str) -> int:
        """Delete all practice sessions, questions, explanations, and usage for a user."""
        stmt = delete(PracticeSession).where(PracticeSession.user_id == user_id)
        sess_res = cast(CursorResult[Any], self._session.execute(stmt))
        usage_stmt = delete(UsageRecord).where(UsageRecord.user_id == user_id)
        self._session.execute(usage_stmt)
        self._session.expire_all()
        return int(sess_res.rowcount or 0)

    def purge_expired_sessions(self, *, now: datetime | None = None) -> int:
        """Delete expired practice sessions and cascading child rows."""
        cutoff = now or datetime.now(UTC)
        stmt = delete(PracticeSession).where(
            PracticeSession.expires_at.is_not(None),
            PracticeSession.expires_at < cutoff,
        )
        result = cast(CursorResult[Any], self._session.execute(stmt))
        self._session.expire_all()
        return int(result.rowcount or 0)

    def create_question(
        self,
        *,
        session_id: str,
        user_id: str,
        parsed: ParsedQuestion,
    ) -> Question:
        record = Question(
            session_id=session_id,
            user_id=user_id,
            question_type=parsed.question_type.value,
            question_number=parsed.question_number,
            context_or_passage=parsed.context_or_passage,
            stem=parsed.stem,
            options_json=[opt.model_dump() for opt in parsed.options],
            code_snippet=parsed.code_snippet,
            raw_ocr_text=parsed.raw_ocr_text,
            corrected_text=parsed.corrected_text,
            ocr_confidence=parsed.ocr_confidence,
            adapter_name=parsed.adapter_name,
            warnings_json=list(parsed.warnings),
            needs_human_review=parsed.needs_human_review,
        )
        self._session.add(record)
        self._session.flush()
        return record

    def get_question(self, question_id: str) -> Question | None:
        return self._session.get(Question, question_id)

    def create_explanation(
        self,
        *,
        question_id: str,
        user_id: str,
        explanation: PracticeExplanation,
    ) -> Explanation:
        record = Explanation(
            question_id=question_id,
            user_id=user_id,
            provider_name=explanation.provider_name,
            model_name=explanation.model_name,
            recognized_question=explanation.recognized_question,
            relevant_concepts_json=list(explanation.relevant_concepts),
            explanation_text=explanation.explanation,
            solution_steps_json=list(explanation.solution_steps),
            final_answer=explanation.final_answer,
            confidence=explanation.confidence,
            abstained=explanation.abstained,
            abstention_reason=explanation.abstention_reason,
            is_verified=None,
            verification_notes_json=list(explanation.verification_notes),
        )
        self._session.add(record)
        self._session.flush()
        return record

    def get_explanation(self, explanation_id: str) -> Explanation | None:
        return self._session.get(Explanation, explanation_id)

    def update_explanation_verification(
        self,
        *,
        explanation_id: str,
        verification: VerificationResult,
    ) -> Explanation | None:
        record = self._session.get(Explanation, explanation_id)
        if record is None:
            return None
        record.is_verified = verification.is_verified
        record.verification_notes_json = list(verification.verification_notes) + list(
            verification.detected_errors
        )
        self._session.flush()
        return record

    def record_usage(
        self,
        *,
        user_id: str,
        usage: ProviderUsage,
        operation: str,
        explanation_id: str | None = None,
    ) -> UsageRecord:
        record = UsageRecord(
            user_id=user_id,
            explanation_id=explanation_id,
            provider_name=usage.provider_name,
            model_name=usage.model_name,
            operation=operation,
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            total_tokens=usage.total_tokens,
            estimated_cost_usd=usage.estimated_cost_usd,
            latency_ms=usage.latency_ms,
        )
        self._session.add(record)
        self._session.flush()
        return record

    def get_usage_summary(self, user_id: str) -> dict[str, Any]:
        totals_stmt = select(
            func.count(UsageRecord.id),
            func.coalesce(func.sum(UsageRecord.input_tokens), 0),
            func.coalesce(func.sum(UsageRecord.output_tokens), 0),
            func.coalesce(func.sum(UsageRecord.total_tokens), 0),
            func.coalesce(func.sum(UsageRecord.estimated_cost_usd), 0.0),
        ).where(UsageRecord.user_id == user_id)
        row = self._session.execute(totals_stmt).one()

        by_provider_stmt = (
            select(
                UsageRecord.provider_name,
                func.count(UsageRecord.id),
                func.coalesce(func.sum(UsageRecord.total_tokens), 0),
                func.coalesce(func.sum(UsageRecord.estimated_cost_usd), 0.0),
            )
            .where(UsageRecord.user_id == user_id)
            .group_by(UsageRecord.provider_name)
        )
        breakdown = [
            {
                "provider_name": prov,
                "request_count": int(cnt),
                "total_tokens": int(tok),
                "estimated_cost_usd": round(float(cost), 6),
            }
            for prov, cnt, tok, cost in self._session.execute(by_provider_stmt).all()
        ]
        by_model_stmt = (
            select(
                UsageRecord.provider_name,
                UsageRecord.model_name,
                func.count(UsageRecord.id),
                func.coalesce(func.sum(UsageRecord.total_tokens), 0),
                func.coalesce(func.sum(UsageRecord.estimated_cost_usd), 0.0),
            )
            .where(UsageRecord.user_id == user_id)
            .group_by(UsageRecord.provider_name, UsageRecord.model_name)
        )
        model_breakdown = [
            {
                "provider_name": prov,
                "model_name": model,
                "request_count": int(cnt),
                "total_tokens": int(tok),
                "estimated_cost_usd": round(float(cost), 6),
            }
            for prov, model, cnt, tok, cost in self._session.execute(by_model_stmt).all()
        ]
        return {
            "total_requests": int(row[0]),
            "input_tokens": int(row[1]),
            "output_tokens": int(row[2]),
            "total_tokens": int(row[3]),
            "estimated_cost_usd": round(float(row[4]), 6),
            "by_provider": breakdown,
            "by_model": model_breakdown,
        }

    def record_ocr_activity(self, *, user_id: str, engine_name: str) -> UsageRecord:
        """Record a zero-cost OCR event so OCR activity metrics come from real backend data."""
        record = UsageRecord(
            user_id=user_id,
            explanation_id=None,
            provider_name="ocr",
            model_name=engine_name or "auto",
            operation="ocr",
            input_tokens=0,
            output_tokens=0,
            total_tokens=0,
            estimated_cost_usd=0.0,
            latency_ms=0.0,
        )
        self._session.add(record)
        self._session.flush()
        return record

    def get_usage_analytics(
        self,
        *,
        user_id: str | None = None,
        days: int = 14,
    ) -> dict[str, Any]:
        """Compute genuine user-scoped or platform-wide usage, operation, and daily series."""
        cutoff = datetime.now(UTC) - timedelta(days=max(1, days - 1))
        stmt = select(UsageRecord)
        if user_id is not None:
            stmt = stmt.where(UsageRecord.user_id == user_id)
        rows = list(self._session.scalars(stmt).all())

        ocr_requests = 0
        explain_requests = 0
        verify_requests = 0
        input_tokens = 0
        output_tokens = 0
        total_tokens = 0
        estimated_cost_usd = 0.0

        by_provider: dict[str, dict[str, Any]] = {}
        by_model: dict[tuple[str, str], dict[str, Any]] = {}
        by_user: dict[str, dict[str, Any]] = {}
        daily: dict[str, dict[str, int]] = defaultdict(
            lambda: {
                "ocr_requests": 0,
                "explain_requests": 0,
                "verify_requests": 0,
                "ai_requests": 0,
                "total_requests": 0,
                "total_tokens": 0,
            }
        )

        # Seed the last `days` calendar days so charts remain continuous
        today = datetime.now(UTC).date()
        for offset in range(max(1, days) - 1, -1, -1):
            _ = daily[(today - timedelta(days=offset)).isoformat()]

        for rec in rows:
            op = (rec.operation or "explain").lower()
            if op == "ocr":
                ocr_requests += 1
            elif op == "verify":
                verify_requests += 1
            else:
                explain_requests += 1

            input_tokens += int(rec.input_tokens or 0)
            output_tokens += int(rec.output_tokens or 0)
            total_tokens += int(rec.total_tokens or 0)
            estimated_cost_usd += float(rec.estimated_cost_usd or 0.0)

            if op != "ocr":
                p_entry = by_provider.setdefault(
                    rec.provider_name,
                    {
                        "provider_name": rec.provider_name,
                        "request_count": 0,
                        "total_tokens": 0,
                        "estimated_cost_usd": 0.0,
                    },
                )
                p_entry["request_count"] += 1
                p_entry["total_tokens"] += int(rec.total_tokens or 0)
                p_entry["estimated_cost_usd"] = round(
                    float(p_entry["estimated_cost_usd"]) + float(rec.estimated_cost_usd or 0.0), 6
                )

                m_key = (rec.provider_name, rec.model_name)
                m_entry = by_model.setdefault(
                    m_key,
                    {
                        "provider_name": rec.provider_name,
                        "model_name": rec.model_name,
                        "request_count": 0,
                        "total_tokens": 0,
                        "estimated_cost_usd": 0.0,
                    },
                )
                m_entry["request_count"] += 1
                m_entry["total_tokens"] += int(rec.total_tokens or 0)
                m_entry["estimated_cost_usd"] = round(
                    float(m_entry["estimated_cost_usd"]) + float(rec.estimated_cost_usd or 0.0), 6
                )

            u_entry = by_user.setdefault(
                rec.user_id,
                {
                    "user_id": rec.user_id,
                    "ocr_requests": 0,
                    "ai_requests": 0,
                    "total_requests": 0,
                    "total_tokens": 0,
                    "estimated_cost_usd": 0.0,
                },
            )
            if op == "ocr":
                u_entry["ocr_requests"] += 1
            else:
                u_entry["ai_requests"] += 1
            u_entry["total_requests"] += 1
            u_entry["total_tokens"] += int(rec.total_tokens or 0)
            u_entry["estimated_cost_usd"] = round(
                float(u_entry["estimated_cost_usd"]) + float(rec.estimated_cost_usd or 0.0), 6
            )

            created = rec.created_at
            if created is not None:
                if created.tzinfo is None:
                    created = created.replace(tzinfo=UTC)
                if created >= cutoff.replace(hour=0, minute=0, second=0, microsecond=0):
                    day_key = created.date().isoformat()
                    bucket = daily[day_key]
                    if op == "ocr":
                        bucket["ocr_requests"] += 1
                    elif op == "verify":
                        bucket["verify_requests"] += 1
                        bucket["ai_requests"] += 1
                    else:
                        bucket["explain_requests"] += 1
                        bucket["ai_requests"] += 1
                    bucket["total_requests"] += 1
                    bucket["total_tokens"] += int(rec.total_tokens or 0)

        daily_series = [{"date": day_key, **daily[day_key]} for day_key in sorted(daily.keys())]
        return {
            "total_ocr_requests": ocr_requests,
            "total_ai_requests": explain_requests + verify_requests,
            "explain_requests": explain_requests,
            "verify_requests": verify_requests,
            "total_requests": ocr_requests + explain_requests + verify_requests,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "total_tokens": total_tokens,
            "estimated_cost_usd": round(estimated_cost_usd, 6),
            "by_provider": sorted(
                by_provider.values(), key=lambda x: int(x["total_tokens"]), reverse=True
            ),
            "by_model": sorted(
                by_model.values(), key=lambda x: int(x["total_tokens"]), reverse=True
            ),
            "daily_activity": daily_series,
            "by_user": by_user,
        }

    def get_user_quota_usage(self, user_id: str) -> tuple[int, float]:
        """Return (ai_requests_today_utc, current_month_estimated_cost_usd) for a user."""
        now = datetime.now(UTC)
        day_start = datetime(now.year, now.month, now.day, tzinfo=UTC)
        month_start = datetime(now.year, now.month, 1, tzinfo=UTC)
        stmt = select(UsageRecord).where(
            UsageRecord.user_id == user_id,
            UsageRecord.operation != "ocr",
            UsageRecord.created_at >= month_start,
        )
        rows = list(self._session.scalars(stmt).all())
        daily_requests = 0
        monthly_cost = 0.0
        for rec in rows:
            monthly_cost += float(rec.estimated_cost_usd or 0.0)
            created = rec.created_at
            if created is not None:
                created_utc = created.replace(tzinfo=UTC) if created.tzinfo is None else created
                if created_utc >= day_start:
                    daily_requests += 1
        return daily_requests, round(monthly_cost, 6)

    def get_platform_daily_estimated_cost(self) -> float:
        """Return sum of platform-wide estimated provider cost for the current UTC day."""
        now = datetime.now(UTC)
        day_start = datetime(now.year, now.month, now.day, tzinfo=UTC)
        stmt = select(UsageRecord).where(
            UsageRecord.operation != "ocr",
            UsageRecord.created_at >= day_start,
        )
        rows = list(self._session.scalars(stmt).all())
        return round(sum(float(rec.estimated_cost_usd or 0.0) for rec in rows), 6)


class ProviderConfigRepository:
    """Data-access operations for non-secret ProviderConfiguration metadata."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def upsert(
        self,
        *,
        provider_name: str,
        default_model: str,
        model_revision: str | None = None,
        is_enabled: bool = True,
        priority: int = 100,
        timeout_seconds: int = 30,
        max_retries: int = 2,
        config_json: dict[str, object] | None = None,
    ) -> ProviderConfiguration:
        stmt = select(ProviderConfiguration).where(
            ProviderConfiguration.provider_name == provider_name
        )
        existing = self._session.scalar(stmt)
        if existing is None:
            existing = ProviderConfiguration(
                provider_name=provider_name,
                default_model=default_model,
                model_revision=model_revision,
                is_enabled=is_enabled,
                priority=priority,
                timeout_seconds=timeout_seconds,
                max_retries=max_retries,
                config_json=config_json or {},
            )
            self._session.add(existing)
        else:
            existing.default_model = default_model
            existing.model_revision = model_revision
            existing.is_enabled = is_enabled
            existing.priority = priority
            existing.timeout_seconds = timeout_seconds
            existing.max_retries = max_retries
            existing.config_json = config_json or {}
        self._session.flush()
        return existing

    def list_enabled(self) -> list[ProviderConfiguration]:
        stmt = (
            select(ProviderConfiguration)
            .where(ProviderConfiguration.is_enabled.is_(True))
            .order_by(ProviderConfiguration.priority.asc())
        )
        return list(self._session.scalars(stmt).all())


class ActivationRepository:
    """Data-access operations for activation licenses, bound devices, and audit events."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def create_license(
        self,
        *,
        key_prefix: str,
        key_hash: str,
        key_salt: str,
        label: str,
        max_devices: int,
        issued_by_user_id: str | None,
        assigned_username: str | None = None,
        expires_at: datetime | None = None,
        status: str = "active",
        notes: str | None = None,
    ) -> ActivationLicense:
        record = ActivationLicense(
            key_prefix=key_prefix,
            key_hash=key_hash,
            key_salt=key_salt,
            label=label,
            status=status,
            max_devices=max_devices,
            issued_by_user_id=issued_by_user_id,
            assigned_username=assigned_username,
            notes=notes,
            expires_at=expires_at,
        )
        self._session.add(record)
        self._session.flush()
        return record

    def _supports_row_locks(self) -> bool:
        bind = self._session.get_bind()
        return bind is not None and bind.dialect.name != "sqlite"

    def get_license(self, license_id: str, *, for_update: bool = False) -> ActivationLicense | None:
        if for_update and self._supports_row_locks():
            stmt = (
                select(ActivationLicense)
                .where(ActivationLicense.id == license_id)
                .with_for_update()
            )
            return self._session.scalar(stmt)
        return self._session.get(ActivationLicense, license_id)

    def find_by_prefix(
        self,
        key_prefix: str,
        *,
        for_update: bool = False,
    ) -> list[ActivationLicense]:
        stmt = select(ActivationLicense).where(ActivationLicense.key_prefix == key_prefix)
        if for_update and self._supports_row_locks():
            stmt = stmt.with_for_update()
        return list(self._session.scalars(stmt).all())

    def list_licenses(
        self,
        *,
        status: str | None = None,
        limit: int = 100,
    ) -> list[ActivationLicense]:
        stmt = select(ActivationLicense).order_by(ActivationLicense.created_at.desc()).limit(limit)
        if status is not None:
            stmt = stmt.where(ActivationLicense.status == status)
        return list(self._session.scalars(stmt).all())

    def list_all_licenses(self) -> list[ActivationLicense]:
        stmt = select(ActivationLicense).order_by(ActivationLicense.created_at.desc())
        return list(self._session.scalars(stmt).all())

    def list_active_devices(self, license_id: str) -> list[ActivationDevice]:
        stmt = (
            select(ActivationDevice)
            .where(
                ActivationDevice.license_id == license_id,
                ActivationDevice.status == "active",
            )
            .order_by(ActivationDevice.last_seen_at.desc())
        )
        return list(self._session.scalars(stmt).all())

    def list_devices(self, license_id: str) -> list[ActivationDevice]:
        stmt = (
            select(ActivationDevice)
            .where(ActivationDevice.license_id == license_id)
            .order_by(ActivationDevice.created_at.desc())
        )
        return list(self._session.scalars(stmt).all())

    def get_device_binding(self, license_id: str, device_id: str) -> ActivationDevice | None:
        stmt = select(ActivationDevice).where(
            ActivationDevice.license_id == license_id,
            ActivationDevice.device_id == device_id,
        )
        return self._session.scalar(stmt)

    def upsert_device_binding(
        self,
        *,
        license_id: str,
        device_id: str,
        device_label: str,
    ) -> ActivationDevice:
        existing = self.get_device_binding(license_id, device_id)
        now = datetime.now(UTC)
        if existing is None:
            existing = ActivationDevice(
                license_id=license_id,
                device_id=device_id,
                device_label=device_label,
                status="active",
                last_seen_at=now,
            )
            self._session.add(existing)
        else:
            existing.device_label = device_label
            existing.status = "active"
            existing.last_seen_at = now
        self._session.flush()
        return existing

    def revoke_device(self, license_id: str, device_id: str) -> bool:
        binding = self.get_device_binding(license_id, device_id)
        if binding is None:
            return False
        binding.status = "revoked"
        self._session.flush()
        return True

    def record_audit_event(
        self,
        *,
        event_type: str,
        license_id: str | None = None,
        actor_user_id: str | None = None,
        device_id: str | None = None,
        target_id: str | None = None,
        result: str = "success",
        detail: dict[str, object] | None = None,
    ) -> ActivationAuditEvent:
        event = ActivationAuditEvent(
            license_id=license_id,
            actor_user_id=actor_user_id,
            device_id=device_id,
            target_id=target_id,
            event_type=event_type,
            result=result,
            detail_json=detail or {},
        )
        self._session.add(event)
        self._session.flush()
        return event

    def list_audit_events(
        self,
        *,
        license_id: str | None = None,
        limit: int = 100,
    ) -> list[ActivationAuditEvent]:
        stmt = (
            select(ActivationAuditEvent)
            .order_by(ActivationAuditEvent.created_at.desc())
            .limit(limit)
        )
        if license_id is not None:
            stmt = stmt.where(ActivationAuditEvent.license_id == license_id)
        return list(self._session.scalars(stmt).all())

    def list_audit_events_paginated(
        self,
        *,
        license_id: str | None = None,
        event_type: str | None = None,
        result: str | None = None,
        page: int = 1,
        page_size: int = 25,
    ) -> tuple[list[ActivationAuditEvent], int]:
        stmt = select(ActivationAuditEvent)
        if license_id:
            stmt = stmt.where(ActivationAuditEvent.license_id == license_id)
        if event_type:
            stmt = stmt.where(ActivationAuditEvent.event_type == event_type.strip())
        if result:
            stmt = stmt.where(ActivationAuditEvent.result == result.strip())

        total = int(self._session.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
        offset = max(0, (page - 1) * page_size)
        rows = list(
            self._session.scalars(
                stmt.order_by(ActivationAuditEvent.created_at.desc())
                .offset(offset)
                .limit(page_size)
            ).all()
        )
        return rows, total

    def list_licenses_for_user(self, username: str) -> list[ActivationLicense]:
        stmt = (
            select(ActivationLicense)
            .where(ActivationLicense.assigned_username == username)
            .order_by(ActivationLicense.created_at.desc())
        )
        return list(self._session.scalars(stmt).all())

    def reset_license_devices(self, license_id: str) -> int:
        active = self.list_active_devices(license_id)
        for dev in active:
            dev.status = "revoked"
        self._session.flush()
        return len(active)

    def list_licenses_paginated(
        self,
        *,
        search: str | None = None,
        status: str | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[ActivationLicense], int]:
        rows = self.list_all_licenses()
        if search and search.strip():
            term = search.strip().lower()
            rows = [
                r
                for r in rows
                if term in r.id.lower()
                or term in r.key_prefix.lower()
                or term in r.label.lower()
                or (r.assigned_username and term in r.assigned_username.lower())
            ]
        if status and status.strip():
            st = status.strip().lower()
            if st == "unused":
                rows = [
                    r
                    for r in rows
                    if r.status == "active" and len(self.list_active_devices(r.id)) == 0
                ]
            else:
                rows = [r for r in rows if r.status == st]
        total = len(rows)
        offset = max(0, (page - 1) * page_size)
        return rows[offset : offset + page_size], total

    def get_overview_counts(self) -> dict[str, int]:
        all_licenses = self.list_all_licenses()
        active_licenses = sum(1 for lic in all_licenses if lic.status == "active")
        activated_devices = int(
            self._session.scalar(
                select(func.count(ActivationDevice.id)).where(ActivationDevice.status == "active")
            )
            or 0
        )
        return {
            "total_licenses": len(all_licenses),
            "active_licenses": active_licenses,
            "activated_devices": activated_devices,
        }
