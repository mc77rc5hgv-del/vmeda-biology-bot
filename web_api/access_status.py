"""Read models for Mini App access and subscription status."""

from datetime import datetime, timezone
import time

from fastapi import HTTPException

from services.content_access import (
    ANATOMY_MAINTENANCE_NOTICE, EXAM_TRIAL_CLOSED, EXAM_TRIAL_HOURS, EXAM_TRIAL_SUBJECTS,
    anatomy_maintenance_active, can_visit, exam_entitled, trial_active, trial_available, trial_expiry,
)
from services.miniapp_policy import full_content_access, promo_active, public_launch, subscription_access, subscription_required
from services.miniapp_testers import has_test_access

from .schemas import AccessStatusResponse


SUBJECT_IDS = {
    "physics",
    "chemistry",
    "biology",
    "anatomy",
    "histology",
    "latin",
    "law",
    "physiology",
    "operative_surgery",
    "biochemistry",
    "pharmacology",
}
GATED_SUBJECT_IDS = {"physics", "chemistry", "biology"}
MAINTENANCE_REASON = "Раздел временно закрыт на полную переработку материалов и структуры."


def require_known_subject(subject_id: str) -> None:
    if subject_id not in SUBJECT_IDS and subject_id not in EXAM_TRIAL_SUBJECTS:
        raise HTTPException(status_code=404, detail="предмет не найден")


def _subscription_fields(tb, user_id: int) -> tuple[str | None, str | None]:
    sub = tb.get_subscription(user_id)
    if not sub or not tb.has_active_subscription(user_id):
        return None, None
    cfg = tb.SUBSCRIPTION_TIERS.get(sub.get("tier"), {})
    expires = sub.get("expires")
    expires_at = (
        datetime.fromtimestamp(expires, tz=timezone.utc).isoformat()
        if isinstance(expires, (int, float))
        else None
    )
    return cfg.get("title"), expires_at


def _ai_fields(tb, user_id: int) -> tuple[bool, int | None]:
    unlimited = has_test_access(tb, user_id) or tb.has_unlimited_ai(user_id)
    requests_left = None if unlimited else tb.ai_requests_left(user_id)
    return bool(tb.ai_provider_available() and (unlimited or requests_left > 0)), requests_left


def subject_is_open(tb, user_id: int, subject_id: str) -> bool:
    if subject_under_maintenance(tb, user_id, subject_id):
        return False
    if full_content_access(tb, user_id):
        return True
    if subject_id in EXAM_TRIAL_SUBJECTS and (subject_id != 'anatomy' or public_launch() or trial_active(tb, user_id)):
        return can_visit(tb, user_id, subject_id)
    if public_launch() and subject_id in {'biology', 'physics', 'chemistry', 'anatomy'}:
        return subscription_access(tb, user_id, subject_id)
    if subject_id in GATED_SUBJECT_IDS:
        return can_visit(tb, user_id, subject_id)
    if subject_id == 'anatomy':
        return not tb.anatomy_maintenance_mode_enabled() or tb.is_admin_or_assistant(user_id)
    # У анатомии есть общедоступные модули, а остальные предметы открыты на уровне корня.
    # Более узкие ограничения должны проверяться отдельным section/material gate.
    return True


def subject_under_maintenance(tb, user_id: int, subject_id: str) -> bool:
    if subject_id == 'anatomy' and anatomy_maintenance_active(tb, user_id):
        return True
    return subject_id != 'anatomy_tests' and tb.dynamic_course_under_maintenance(subject_id) and not promo_active(tb)


def _locked_reason(tb, subject_id: str) -> str:
    if tb.dynamic_course_under_maintenance(subject_id):
        return MAINTENANCE_REASON
    if subject_id == 'anatomy':
        return 'Анатомия временно закрыта на техническую проверку.'
    if subject_id in EXAM_TRIAL_SUBJECTS:
        return EXAM_TRIAL_CLOSED
    return "Нужна подписка, временный доступ или 2 реферала в этом месяце."


def subscription_summary(user_id: int, tb) -> AccessStatusResponse:
    title, expires_at = _subscription_fields(tb, user_id)
    can_use_ai, requests_left = _ai_fields(tb, user_id)
    return AccessStatusResponse(
        tester_access=has_test_access(tb, user_id),
        promo_access=promo_active(tb),
        can_open_subject=full_content_access(tb, user_id) or tb.has_free_access(user_id),
        can_download=full_content_access(tb, user_id) or tb.biology_tickets_download_ok(user_id),
        can_use_ai=can_use_ai,
        ai_requests_left=requests_left,
        subscription_expires_at=expires_at,
        subscription_title=title,
        locked_reason=None,
    )


def subject_access(subject_id: str, user_id: int, tb) -> AccessStatusResponse:
    require_known_subject(subject_id)

    can_open = subject_is_open(tb, user_id, subject_id)
    exam_scope = subject_id in EXAM_TRIAL_SUBJECTS
    maintenance = subject_under_maintenance(tb, user_id, subject_id)
    can_start_trial = exam_scope and not can_open and not maintenance and trial_available(tb, user_id)
    expires = trial_expiry(tb, user_id) if exam_scope else 0
    in_trial = can_open and expires > time.time() and not full_content_access(tb, user_id) and not exam_entitled(tb, user_id, subject_id)
    needs_subscription = not exam_scope and subscription_required(tb, user_id, subject_id)
    title, expires_at = _subscription_fields(tb, user_id)
    can_use_ai, requests_left = _ai_fields(tb, user_id)
    can_download = can_open and (full_content_access(tb, user_id) or (
        tb.biology_tickets_download_ok(user_id)
        if subject_id == "biology"
        else subject_id in {"physics", "chemistry"} and tb.has_subject_access(user_id, subject_id)
    ))
    return AccessStatusResponse(
        tester_access=has_test_access(tb, user_id),
        promo_access=promo_active(tb),
        subscription_required=needs_subscription,
        maintenance=maintenance,
        can_open_anatomy_tests=subject_id == 'anatomy' and subject_is_open(tb, user_id, 'anatomy_tests'),
        can_open_subject=can_open,
        can_download=can_download,
        can_use_ai=can_use_ai,
        ai_requests_left=requests_left,
        subscription_expires_at=expires_at,
        subscription_title=title,
        locked_reason=(ANATOMY_MAINTENANCE_NOTICE if subject_id == 'anatomy' else MAINTENANCE_REASON) if maintenance
        else None if can_open or can_start_trial else 'Для этого предмета нужна соответствующая подписка.' if needs_subscription else _locked_reason(tb, subject_id),
        trial_available=can_start_trial,
        trial_expires_at=datetime.fromtimestamp(expires, tz=timezone.utc).isoformat() if in_trial else None,
        trial_duration_hours=EXAM_TRIAL_HOURS if exam_scope else None,
    )
