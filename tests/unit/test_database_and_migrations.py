"""Tests for SQLAlchemy 2.x models, repositories, retention, and Alembic migrations."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import inspect

from practicevision.ai.explanation import PracticeExplanation
from practicevision.ai.provider import ProviderUsage
from practicevision.database.models import Base
from practicevision.database.repositories import (
    PracticeRepository,
    ProviderConfigRepository,
    UserRepository,
)
from practicevision.database.session import (
    create_db_engine,
    create_session_factory,
    session_scope,
)
from practicevision.question_engine.schemas import ParsedQuestion, QuestionOption, QuestionType


def test_alembic_upgrade_and_downgrade(tmp_path: Path) -> None:
    db_file = tmp_path / "alembic_test.db"
    db_url = f"sqlite:///{db_file.as_posix()}"

    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", db_url)

    command.upgrade(cfg, "head")
    engine = create_db_engine(db_url)
    tables = set(inspect(engine).get_table_names())
    assert {
        "users",
        "practice_sessions",
        "questions",
        "explanations",
        "usage_records",
        "provider_configurations",
        "activation_licenses",
        "activation_devices",
        "activation_audit_events",
    }.issubset(tables)
    engine.dispose()

    command.downgrade(cfg, "base")
    engine2 = create_db_engine(db_url)
    tables_after = set(inspect(engine2).get_table_names())
    assert "users" not in tables_after
    assert "practice_sessions" not in tables_after
    assert "activation_licenses" not in tables_after
    engine2.dispose()


def test_repository_persistence_usage_and_retention(tmp_path: Path) -> None:
    db_url = f"sqlite:///{(tmp_path / 'repo.db').as_posix()}"
    engine = create_db_engine(db_url)
    Base.metadata.create_all(bind=engine)
    factory = create_session_factory(engine)

    with session_scope(factory) as db:
        users = UserRepository(db)
        practice = PracticeRepository(db)
        configs = ProviderConfigRepository(db)

        user = users.create(
            email="student@example.com",
            username="student1",
            password_hash="hashed",
        )
        configs.upsert(
            provider_name="huggingface",
            default_model="Qwen/Qwen2.5-7B-Instruct",
            model_revision="main",
            priority=10,
        )
        sess = practice.create_session(
            user_id=user.id,
            title="Algebra Practice",
            retention_days=7,
        )
        assert sess.screenshot_stored is False

        parsed = ParsedQuestion(
            question_type=QuestionType.NUMERICAL_APTITUDE,
            stem="Solve 2x = 10",
            options=[QuestionOption(label="A", text="5")],
            raw_ocr_text="Solve 2x = 10",
            corrected_text="Solve 2x = 10",
            ocr_confidence=0.95,
        )
        q = practice.create_question(session_id=sess.id, user_id=user.id, parsed=parsed)
        exp = practice.create_explanation(
            question_id=q.id,
            user_id=user.id,
            explanation=PracticeExplanation(
                recognized_question=parsed.stem,
                relevant_concepts=["Linear Equations"],
                explanation="Divide by 2.",
                solution_steps=["x = 10 / 2 = 5"],
                final_answer="5",
                confidence=0.96,
                provider_name="openai",
                model_name="gpt-4o-mini",
            ),
        )
        practice.record_usage(
            user_id=user.id,
            usage=ProviderUsage(
                provider_name="openai",
                model_name="gpt-4o-mini",
                input_tokens=50,
                output_tokens=25,
                total_tokens=75,
                estimated_cost_usd=0.000023,
                latency_ms=120.0,
            ),
            operation="explain",
            explanation_id=exp.id,
        )

        summary = practice.get_usage_summary(user.id)
        assert summary["total_requests"] == 1
        assert summary["total_tokens"] == 75
        assert len(configs.list_enabled()) == 1

        # Expire session manually and verify purge_expired_sessions cascades
        q_id = q.id
        sess.expires_at = datetime.now(UTC) - timedelta(hours=1)
        db.flush()
        purged = practice.purge_expired_sessions()
        assert purged == 1

    with session_scope(factory) as verify_db:
        assert PracticeRepository(verify_db).get_question(q_id) is None

    engine.dispose()
