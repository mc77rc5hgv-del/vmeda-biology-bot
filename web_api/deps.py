from services.account_blocks import BLOCKED_MESSAGE, is_blocked

from .config import BLOCKED_HEADER
from services.miniapp_testers import has_test_access

from fastapi import Depends, Header, HTTPException, Request

from . import bot_state, config
from .session import SessionTokenError, verify_session_token


def get_current_user_id(request: Request, authorization: str | None = Header(default=None)) -> int:
    """Каждый защищённый эндпоинт объявляет `user_id: int = Depends(get_current_user_id)` --
    единственный способ узнать, кто спрашивает. Никогда не читай user_id из query-параметра или
    тела запроса напрямую (см. ТЗ §5/§16 -- "нельзя доверять данным от клиента"): он приходит
    ИСКЛЮЧИТЕЛЬНО из уже провалидированного session-токена."""
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="нет Bearer-токена в заголовке Authorization")
    token = authorization.removeprefix("Bearer ").strip()
    try:
        user_id = verify_session_token(token, config.SESSION_SECRET)
    except SessionTokenError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    tb = ensure_miniapp_access(user_id)
    from .limits import user_limiter
    if not user_limiter.allow(str(user_id), 600):
        raise HTTPException(status_code=429, detail="Слишком много запросов. Подожди минуту.", headers={"Retry-After": "60"})
    path = request.url.path
    if '/subscriptions/' in path:
        if not user_limiter.allow(f"billing:{user_id}", 120):
            raise HTTPException(429, detail="Слишком много запросов оплаты. Подожди минуту.", headers={"Retry-After": "60"})
        if path in ('/api/v1/subscriptions/invoice', '/api/v1/subscriptions/sbp') and not user_limiter.allow(f"billing:invoice:{user_id}", 12):
            raise HTTPException(429, detail="Слишком много запросов оплаты. Подожди минуту.", headers={"Retry-After": "60"})
    # Public entry does not grant paid content. Enforce even on direct media/exam URLs.
    if config.MINIAPP_ACCESS_MODE == 'public':
        import re
        match = re.match(r'/api/v1/(?:subjects|materials)/([a-z_-]+)/', path)
        subject = match.group(1) if match else None
        if subject:
            from services.miniapp_policy import require_subject
            require_subject(tb, user_id, subject)
    return user_id


def ensure_miniapp_access(user_id: int):
    """Check account blocks before any public, paid or tester access."""
    tb = get_fresh_bot_module()
    if is_blocked(tb.stats, user_id):
        raise HTTPException(403, detail=BLOCKED_MESSAGE, headers={BLOCKED_HEADER: "1"})
    if config.MINIAPP_ACCESS_MODE == "public":
        return tb
    if not tb.is_admin(user_id) and not has_test_access(tb, user_id):
        raise HTTPException(
            status_code=403,
            detail="Мини-приложение пока доступно только администратору VMEDA и приглашённым тестировщикам.",
        )
    return tb


def get_fresh_bot_module():
    """Depends()-обёртка над bot_state: перечитывает stats.json заново на каждый запрос, который
    её объявляет (см. bot_state.py, пункт 3 докстринга, за тем, почему это не бесплатная, но и не
    дорогая операция) -- эндпоинт получает telegram_bot-модуль с гарантированно свежим `stats`
    внутри текущего запроса, а не то, что было в памяти на момент старта процесса web_api."""
    try:
        bot_state.refresh_stats()
    except bot_state.BotStateUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return bot_state.get_bot_module()


def require_anatomy_test_access(
    user_id: int = Depends(get_current_user_id), tb=Depends(get_fresh_bot_module),
) -> None:
    from services.miniapp_policy import require_exam_content
    require_exam_content(tb, user_id, 'anatomy_tests')
