"""Assemble the subject summaries exposed by Mini App routes."""

from services.miniapp_policy import promo_active

from . import content, search, static_content


MAINTENANCE_REASON = (
    "Раздел временно закрыт на полную переработку материалов и структуры. "
    "Он вернётся после повторной проверки качества."
)


def with_maintenance(tb, summary: dict) -> dict:
    if tb.dynamic_course_under_maintenance(summary.get("id")) and not promo_active(tb):
        return {**summary, "maintenance": True, "maintenance_reason": MAINTENANCE_REASON}
    return summary


def subject_summaries(tb) -> list[dict]:
    summaries = [
        *[with_maintenance(tb, content.to_subject_summary(course)) for course in tb.DYNAMIC_COURSES],
        *static_content.list_subject_summaries(tb),
    ]
    # Итог по предмету здесь же, чтобы экран прогресса не запрашивал каждый предмет отдельно.
    return [{**summary, "total_items": search.total_items(tb, summary["id"])} for summary in summaries]
