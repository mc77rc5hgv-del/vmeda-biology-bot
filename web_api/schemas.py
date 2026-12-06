from pydantic import BaseModel, ConfigDict, Field, StrictInt


class InvoiceRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    tier_id: StrictInt
    subject: str | None = None


class TelegramAuthRequest(BaseModel):
    init_data: str = Field(min_length=1, max_length=16384)


class TelegramAuthResponse(BaseModel):
    """first_name/last_name/username/photo_url приходят из ТОЛЬКО ЧТО провалидированной initData
    (auth.verify_telegram_init_data), не из stats.json -- Telegram передаёт их заново при каждом
    открытии Mini App, так что это самые свежие данные о пользователе, какие вообще бывают,
    точнее того, что бот успел записать при последнем /start. MeResponse (см. ниже) намеренно НЕ
    дублирует эти поля -- она читает состояние доступа/рефералов из stats.json и вызывается
    отдельно, без initData под рукой; фронт берёт профиль отсюда (из ответа на аутентификацию),
    а /api/v1/me -- только для того, что реально живёт в stats.json."""
    session_token: str
    user_id: int
    first_name: str | None = None
    last_name: str | None = None
    username: str | None = None
    photo_url: str | None = None


class HistologyTestAnswerRequest(BaseModel):
    option: int = Field(ge=1, le=4)


class QuizAnswerRequest(BaseModel):
    selected_index: int
    attempt_id: str | None = Field(default=None, min_length=8, max_length=128)


class QuizAnswerResponse(BaseModel):
    correct: bool
    correct_index: int


class AnatomyExamAnswerRequest(BaseModel):
    selected_index: int


class AnatomyExamAnswerResponse(BaseModel):
    correct: bool
    correct_index: int
    correct_letter: str
    correct_text: str
    # `explanation` сохранён как совместимый псевдоним объяснения правильного ответа для
    # старых клиентов. Новые клиенты показывают два независимых, предметных разбора.
    explanation: str
    wrong_explanation: str = ""
    correct_explanation: str = ""
    source_warning: str = ""


class HistologyPracticalGradeRequest(BaseModel):
    """Самооценка после показа ответа в практическом зачёте.

    В гистологии ответ вводится не строкой: студент сначала рассматривает препарат, затем
    открывает эталон и честно отмечает, узнал ли его. Поэтому сервер хранит ``known`` и на его
    основе формирует устойчивый список ошибок для повторения.
    """

    known: bool
    scope: str = "all"
    attempt_id: str | None = None


class LearningNavigationRequest(BaseModel):
    path: str = Field(min_length=2, max_length=512)


class LearningFlagRequest(BaseModel):
    value: bool


class LearningMaterialTouchRequest(BaseModel):
    subject_id: str
    section_id: str
    material_id: str
    subject_title: str = ""
    section_title: str = ""
    material_title: str = ""
    material_order: int = 1
    total_in_section: int = 1


class MeResponse(BaseModel):
    """См. ТЗ §16 -- все поля здесь СЧИТАЕТ backend через уже существующие предикаты бота
    (services.access, реэкспортированные на telegram_bot), фронт их только показывает."""
    user_id: int
    first_name: str | None
    username: str | None
    referral_count: int
    referral_count_this_month: int
    has_free_access: bool
    has_active_subscription: bool
    subscription_tier_title: str | None
    is_admin: bool


class DashboardStatsResponse(BaseModel):
    streak_days: int
    # Серия считается и со вчерашнего дня; флаг нужен, чтобы напомнить продлить её сегодня.
    studied_today: bool = False
    xp: int
    readiness_percent: int
    daily_goal_minutes: int
    minutes_left_today: int


class AccessStatusResponse(BaseModel):
    """Права и лимиты уже рассчитаны сервером; клиент не выводит их из названия тарифа."""
    tester_access: bool = False
    promo_access: bool = False
    subscription_required: bool = False
    maintenance: bool = False
    can_open_anatomy_tests: bool = False
    trial_available: bool = False
    trial_expires_at: str | None = None
    trial_duration_hours: int | None = None
    can_open_subject: bool
    can_download: bool
    can_use_ai: bool
    ai_requests_left: int | None
    subscription_expires_at: str | None
    subscription_title: str | None
    locked_reason: str | None


class AiSolveRequest(BaseModel):
    """mode="text" -- заполнен text, mode="photo" -- заполнен image_base64 (сырой base64, без
    префикса "data:image/...;base64," -- клиент срезает его сам, см. apiClient.ts)."""
    subject_id: str | None = None
    mode: str
    text: str | None = Field(default=None, max_length=20000)
    image_base64: str | None = Field(default=None, max_length=8 * 1024 * 1024)


class AiSolveResponse(BaseModel):
    """answer_html -- уже прогнан через ai.service.format_answer_html и НЕ содержит
    confidence_note (та идёт отдельным полем -- см. web_api/routers/ai.py) -- клиент рендерит
    его через DOMPurify, как и обычный материал (см. Material.tsx)."""
    answer_html: str
    low_confidence: bool
    confidence_note: str | None
    requests_left: int | None
    session_active: bool
