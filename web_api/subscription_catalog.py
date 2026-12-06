"""Build the same catalog response for Mini App and standalone storefront routes."""

import time
from datetime import datetime, timezone

from services.miniapp_testers import has_test_access
from services.payments.runtime import available
from services.payments.subscriptions import SUBJECTS, purchase_reason, validate_tier

from .routers.access import get_subject_access
from .routers.subjects import list_subjects


def iso(value):
    return datetime.fromtimestamp(value, timezone.utc).isoformat() if value is not None else None


def plan_subjects(cfg):
    if subject := cfg.get('fixed_subject'):
        return [subject]
    subjects = list(SUBJECTS) if cfg.get('first_year_access', True) else []
    rule = cfg.get('histology_until_rule')
    if rule == 'expiry' or isinstance(rule, (int, float)) and rule > time.time() or cfg.get('scope') == 'all' or cfg.get('early_histology'):
        subjects.append('histology')
    if cfg.get('anatomy') or cfg.get('scope') == 'all':
        subjects.append('anatomy')
    return subjects


def subscription_catalog(tb, user_id):
    plans = []
    for tier_id, cfg in tb.access.sorted_active_tiers():
        try:
            validate_tier(tb, tier_id, None, require_subject=False)
        except ValueError:
            continue
        choices = [{'id': key, 'title': title, 'unavailable_reason': purchase_reason(tb, user_id, tier_id, key)}
                   for key, title in SUBJECTS.items()] if cfg.get('subject_choice_required') else []
        reason = purchase_reason(tb, user_id, tier_id, None) if not choices else (
            None if any(not choice['unavailable_reason'] for choice in choices) else choices[0]['unavailable_reason'])
        price_rub = tb.access.subscription_price(user_id, tier_id, 'rubles')
        price_stars = tb.access.subscription_price(user_id, tier_id, 'stars')
        plans.append({'id': tier_id, 'title': cfg['title'], 'short': cfg['short'], 'price_stars': price_stars, 'price_rub': price_rub,
                      'upgrade_credit_rub': cfg['price_rub'] - price_rub, 'upgrade_credit_stars': cfg['price_stars'] - price_stars,
                      'duration_days': cfg.get('duration_days'), 'expires_at': iso(cfg.get('expires_at')),
                      'benefits': cfg.get('benefits', []), 'badge': cfg.get('badge'), 'featured': cfg.get('featured', False),
                      'ai_limit': cfg.get('ai_limit'), 'ai_period': cfg.get('ai_limit_type'),
                      'courses': [course for course, name in [(1, 'year1'), (2, 'year2')] if tier_id in tb._course_tier_ids(name)],
                      'subjects': plan_subjects(cfg), 'anatomy_tests': bool(cfg.get('anatomy') or cfg.get('fixed_subject') == tb.access.ANATOMY_TEST_SUBJECT),
                      'subject_options': choices, 'unavailable_reason': reason, 'card_transfer_url': None})
    active = tb.has_active_subscription(user_id)
    sub = tb.get_subscription(user_id) if active else None
    cfg = tb.SUBSCRIPTION_TIERS.get(sub.get('tier'), {}) if sub else {}
    unlimited = has_test_access(tb, user_id) or tb.has_unlimited_ai(user_id)
    limit_type, limit = tb._sub_ai_plan(user_id)
    return {'plans': plans, 'sbp_available': available(tb), 'current': {'active': active, 'tier_id': sub.get('tier') if sub else None,
            'title': cfg.get('title'), 'expires_at': iso(sub.get('expires')) if sub else None,
            'restricted_subject': sub.get('restricted_subject') if sub else None,
            'benefits': cfg.get('benefits', []), 'ai_remaining': None if unlimited else tb.ai_requests_left(user_id),
            'ai_limit': limit, 'ai_period': limit_type,
            'access': [{'id': key, 'title': title, 'available': get_subject_access(key, user_id, tb).can_open_subject}
                       for key, title in [*((s['id'], s['title']) for s in list_subjects(user_id, tb)),
                                          (tb.access.ANATOMY_TEST_SUBJECT, 'Тесты по анатомии')]]}}
