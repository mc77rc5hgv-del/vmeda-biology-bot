"""Shared subscription purchase rules and entitlement updates."""
from __future__ import annotations

import time

SUBJECTS = {'biology': 'Биология', 'physics': 'Физика', 'chemistry': 'Химия'}


def validate_tier(tb, tier_id: int, subject: str | None, *, require_subject=True, settling=False) -> dict:
    cfg = tb.ACTIVE_SUBSCRIPTION_TIERS.get(tier_id)
    if settling and not cfg:
        retired = tb.SUBSCRIPTION_TIERS.get(tier_id, {})
        if retired.get('retired'):
            cfg = retired
    if not cfg or cfg.get('price_stars', 0) <= 0:
        raise ValueError('Тариф больше не продаётся')
    if cfg.get('expires_at') is not None and cfg['expires_at'] <= time.time():
        raise ValueError('Срок этого тарифа уже закончился')
    if cfg.get('subject_choice_required'):
        if require_subject and subject not in SUBJECTS:
            raise ValueError('Выбери биологию, физику или химию')
    elif subject is not None:
        raise ValueError('Этот тариф не требует выбора предмета')
    return cfg


def purchase_reason(tb, user_id: int, tier_id: int, subject: str | None, *, settling=False) -> str | None:
    cfg = validate_tier(tb, tier_id, subject, require_subject=subject is not None, settling=settling)
    current = tb.get_subscription(user_id)
    if not current or not tb.has_active_subscription(user_id):
        return None
    requested_subject = cfg.get('fixed_subject') or subject
    same = current.get('tier') == tier_id and current.get('restricted_subject') == requested_subject
    renewal = bool(same and cfg.get('duration_days'))
    if renewal and current.get('expires') is None:
        return 'Текущая подписка уже бессрочная'
    if same and not renewal:
        return 'Этот тариф уже активен'
    old_end = current.get('expires')
    new_end = cfg.get('expires_at')
    if new_end is None and cfg.get('duration_days'):
        new_end = max(current.get('expires') or 0, time.time()) + cfg['duration_days'] * 86400 if renewal else time.time() + cfg['duration_days'] * 86400
    if old_end is None and new_end is not None or old_end is not None and new_end is not None and new_end < old_end:
        return 'Этот тариф сократит уже оплаченный срок'
    old_subjects = {current['restricted_subject']} if current.get('restricted_subject') else {
        name for name in SUBJECTS if tb.access.subscription_grants_first_year_subject(current, name)
    }
    new_subjects = {requested_subject} if requested_subject else set(SUBJECTS) if cfg.get('first_year_access', True) else set()
    if cfg.get('anatomy') or cfg.get('scope') == 'all':
        new_subjects.add(tb.access.ANATOMY_TEST_SUBJECT)
    if not old_subjects <= new_subjects:
        return 'Этот тариф уменьшит доступ к предметам'
    old_cfg = tb.SUBSCRIPTION_TIERS.get(current.get('tier'), {})
    for name in ('anatomy', 'biology_download', 'cheat_sheets', 'future_second_year_sections'):
        old = current.get(name, current.get('scope') == 'all' or old_cfg.get(name, False))
        if old and not cfg.get(name):
            return 'Этот тариф уменьшит возможности текущей подписки'
    if tb.has_subscription_histology_access(user_id):
        rule = cfg.get('histology_until_rule')
        if not rule:
            return 'Этот тариф не включает действующий доступ к гистологии'
        old_until = min((value for value in (old_end, current.get('histology_until')) if value is not None), default=float('inf'))
        new_until = min((value for value in (new_end, rule if rule != 'expiry' else None) if value is not None), default=float('inf'))
        if new_until < old_until:
            return 'Этот тариф сократит уже оплаченный доступ к гистологии'
    old_type, old_limit = tb._sub_ai_plan(user_id)
    new_type, new_limit = cfg.get('ai_limit_type'), cfg.get('ai_limit', 0)
    if old_type == 'monthly' and (new_type != 'monthly' or new_limit < old_limit):
        return 'Этот тариф уменьшит ежемесячный лимит AI'
    new_remaining = new_limit
    if renewal and new_type == 'period':
        new_remaining += tb.sub_ai_requests_left(user_id) or 0
    if new_type == 'monthly':
        new_remaining -= tb._get_sub_ai_used(current, 'monthly')
    if old_type == 'period' and new_remaining < (tb.sub_ai_requests_left(user_id) or 0):
        return 'Этот тариф уменьшит оставшийся оплаченный лимит AI'
    return None


def grant_preserving_history(tb, user_id, tier_id, subject, method, price, old):
    cfg = tb.SUBSCRIPTION_TIERS[tier_id]
    active = bool(old and tb.has_active_subscription(user_id))
    tb.grant_subscription(user_id, tier_id, method, price,
                          subject, persist=False)
    granted = tb.get_subscription(user_id)
    merged = {**(old or {}), **granted}
    same = active and old.get('tier') == tier_id and old.get('restricted_subject') == granted.get('restricted_subject')
    if same and cfg.get('duration_days'):
        merged['expires'] = max(old['expires'] or time.time(), time.time()) + cfg['duration_days'] * 86400
        if cfg.get('ai_limit_type') == 'period':
            merged['miniapp_ai_bonus'] = old.get('miniapp_ai_bonus', 0) + cfg['ai_limit']
    else:
        merged['miniapp_ai_period_start'] = (old or {}).get('ai_used_period', 0)
        merged['miniapp_ai_bonus'] = 0
    tb.stats['subscriptions'][str(user_id)] = merged
