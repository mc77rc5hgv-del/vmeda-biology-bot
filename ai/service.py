"""Оркестрация одного AI-запроса: собирает сообщение (текст + сжатая история + RAG-контекст —
НИКОГДА фото, см. ai/vision_parser.py), выбирает провайдера через ai.router и возвращает готовый,
очищенный ответ."""
import re
from functools import lru_cache

from ai import prompts, router

ANSWER_CHUNK_CHARS = 3500  # с запасом от лимита Telegram в 4096 символов на сообщение — размер
# ОДНОГО куска при разбиении длинного ответа на несколько сообщений (см. split_answer_into_chunks
# ниже и telegram_bot.get_ai_result_chunks), а не потолок физической обрезки — раньше ответ
# длиннее этого резался с потерей конца решения, теперь просто уходит вторым/третьим сообщением
QUICK_MAX_TOKENS = 1800  # первый ответ: полноценная теория/список; тесты и расчёты остаются компактными
# Лимит не заставляет модель расходовать все токены, но не обрывает содержательный ответ по теме.
# Длинный результат безопасно разбивается на несколько Telegram-сообщений ниже.
DETAILED_MAX_TOKENS = 3200
HISTORY_MAX_MESSAGES = 6  # сколько последних сообщений истории берём как основу перед сжатием
# (см. _compact_history) — без этого потолка стоимость каждого следующего сообщения в долгой
# сессии растёт почти квадратично
HISTORY_SUMMARY_CHARS = 220  # до скольки символов ужимаем СТАРЫЕ ответы ассистента в истории —
# самый свежий ответ всегда остаётся полным (модели он ещё может понадобиться целиком для
# уточняющего вопроса), а более ранние в диалоге почти всегда нужны только как факт "это уже
# решено и таким был ответ", не дословно


def _compact_history(history: list) -> list:
    """Ужимает историю перед пересылкой модели, поверх среза по HISTORY_MAX_MESSAGES: у всех
    ответов ассистента, кроме самого последнего, обрезаем текст до HISTORY_SUMMARY_CHARS. Модели
    для продолжения диалога почти всегда достаточно краткой памяти "что уже спросили и что уже
    ответили", а не полного текста каждого раунда заново.

    В отличие от прежней версии, здесь больше нет отдельной логики про фото в user-turn'ах —
    начиная с этого рефакторинга фото вообще никогда не попадает в history (см. ai/vision_parser.py:
    оно распознаётся ОДИН раз, дальше по конвейеру передаётся только текст TaskRepresentation),
    так что все user-turn'ы здесь всегда простые строки, ужимать в них нечего."""
    trimmed = (history or [])[-HISTORY_MAX_MESSAGES:]
    last_assistant_idx = max(
        (i for i, m in enumerate(trimmed) if m.get("role") == "assistant"), default=-1
    )
    compact = []
    for i, msg in enumerate(trimmed):
        role = msg.get("role")
        content = msg.get("content")
        if role == "assistant" and isinstance(content, str) and i != last_assistant_idx:
            short = content if len(content) <= HISTORY_SUMMARY_CHARS else content[:HISTORY_SUMMARY_CHARS] + "…"
            compact.append({"role": "assistant", "content": short})
        else:
            compact.append(msg)
    return compact


# Страховка поверх системного промпта — модель иногда всё равно проскальзывает в LaTeX
# (особенно на формулах/расчётах). Чисто текстовая пост-обработка, без обращения к API,
# то есть не расходует ни единого токена.
_LATEX_CLEANUP_PATTERNS = [
    (r"\\text\{([^{}]*)\}", r"\1"),
    (r"_\{([^{}]*)\}", r"\1"),      # подстрочный индекс: K_{b} -> Kb
    (r"\^\{([^{}]*)\}", r"(\1)"),   # надстрочный индекс: SO4^{2-} -> SO4(2-)
    (r"\\frac\{([^{}]*)\}\{([^{}]*)\}", r"\1/\2"),
    (r"\\sqrt\{([^{}]*)\}", r"√(\1)"),
    (r"\\cdot", "×"),
    (r"\\times", "×"),
    (r"\\approx", "≈"),
    (r"\\neq", "≠"),
    (r"\\geq|\\ge\b", "≥"),
    (r"\\leq|\\le\b", "≤"),
    (r"\\pm", "±"),
    (r"\\Delta", "Δ"),
    (r"\\delta", "δ"),
    (r"\\alpha", "α"),
    (r"\\beta", "β"),
    (r"\\gamma", "γ"),
    (r"\\,", " "),
    (r"\\left|\\right", ""),
    (r"\\[()\[\]]", ""),   # \( \) \[ \]
    (r"\${1,2}", ""),      # стрей $ / $$ — математические разделители
    (r"\\[a-zA-Z]+", ""),  # любая оставшаяся неопознанная LaTeX-команда
]


def clean_answer(answer: str) -> str:
    for pattern, repl in _LATEX_CLEANUP_PATTERNS:
        answer = re.sub(pattern, repl, answer)
    return re.sub(r" {2,}", " ", answer)


_INTERNAL_PROMPT_WINDOW = 20
_SAFE_PROMPT_RESPONSE = "Я могу помочь с учебным заданием. Пришли вопрос или фотографию."


def _word_windows(text: str):
    words = re.findall(r'[^\W_]+', text.casefold())
    for index in range(len(words) - _INTERNAL_PROMPT_WINDOW + 1):
        yield tuple(words[index:index + _INTERNAL_PROMPT_WINDOW])


@lru_cache(maxsize=32)
def _prompt_windows(prompt: str):
    return frozenset(_word_windows(prompt))


def contains_internal_prompt(answer: str, subject: str | None = None) -> bool:
    protected = _prompt_windows(prompts.system_prompt_for(subject))
    return any(window in protected for window in _word_windows(answer))


async def solve(
    *, task=None, text: str = None, history: list = None, quick: bool = False,
    bucket: str = None, rag_context: str = None, subject: str = None,
) -> tuple:
    """task — TaskRepresentation (см. ai.task), передаётся ТОЛЬКО на первом ходу новой сессии
    (сразу после ai.vision_parser.parse_task) — его text-представление (to_prompt_text()) и
    становится содержимым запроса; фото в этот момент уже никак не участвует, оно было
    использовано один-единственный раз внутри parse_task. Для всех последующих ходов сессии
    (кнопка «Показать решение», уточняющие вопросы) передавай text — task не нужен, он уже есть в
    history первым сообщением.

    quick=True — формирует первый самодостаточный ответ: тесты/расчёты остаются компактными, а
    теория и списки раскрываются полноценно (используется для первого сообщения новой сессии).
    rag_context подмешивается ВСЕГДА, когда передан — и
    на quick, и на detailed (архитектурное отличие от старой версии, где RAG участвовал только в
    подробном разборе — первый ответ пользователя должен быть сверен с базой ВМедА сразу, а не
    только после того, как он попросит подробностей).

    bucket — "problem"/"theory_simple"/"theory_complex" (см. ai.router.route_bucket(task)),
    определяет, какой провайдер обрабатывает ПОДРОБНЫЙ разбор (quick=False); на quick=True не
    влияет, первый ответ всегда идёт на OpenAI.

    rag_context подмешивается ТОЛЬКО в то, что реально уходит модели — НИКОГДА в user_turn,
    который возвращается вызывающему и оседает в истории сессии: история не сжимает user-ходы
    (см. _compact_history — сжимаются только старые ответы ассистента), так что если бы
    rag_context попал в user_turn, он пересылался бы (и переоплачивался) заново на КАЖДОМ
    следующем ходу того же диалога — тот же класс бага, что уже был исправлен для фото (см.
    docstring модуля).

    Возвращает (ответ, user_turn, usage, attempts_log) — user_turn нужен вызывающему коду, чтобы
    дописать этот ход в историю сессии вместе с ответом ассистента; usage — {"input_tokens",
    "output_tokens", "provider"} успешной попытки; attempts_log — список ВСЕХ попыток (см.
    ai.router.try_providers), включая неудачные, для полного учёта себестоимости."""
    text_part = task.to_prompt_text() if task is not None else (text or "")
    if quick:
        text_part = (text_part + prompts.QUICK_SUFFIX) if text_part else prompts.QUICK_SUFFIX.strip()
    if not text_part:
        raise ValueError("Нет ни текста, ни разобранного задания для решения")

    user_turn = {"role": "user", "content": text_part}  # то, что вернётся вызывающему и уйдёт в историю
    sent_content = f"{rag_context}\n\n{text_part}" if rag_context else text_part

    trimmed_history = _compact_history(history)
    messages = [
        {"role": "system", "content": prompts.system_prompt_for(getattr(task, "subject", None) or subject)},
        *trimmed_history,
        {"role": "user", "content": sent_content},
    ]
    max_tokens = QUICK_MAX_TOKENS if quick else DETAILED_MAX_TOKENS

    primary = router.pick_provider(quick, bucket)
    attempts = router.build_attempts(primary)
    provider, answer_raw, usage, attempts_log = await router.try_providers(attempts, messages, max_tokens)

    answer = clean_answer(answer_raw)
    if contains_internal_prompt(answer, getattr(task, "subject", None) or subject):
        answer = _SAFE_PROMPT_RESPONSE
    usage["provider"] = provider
    return answer, user_turn, usage, attempts_log


def split_answer_into_chunks(answer: str, max_chars: int = ANSWER_CHUNK_CHARS) -> list:
    """Делит длинный ответ на несколько кусков вместо физической обрезки — раньше ответ длиннее
    ANSWER_CHUNK_CHARS резался с потерей конца решения (см. CLAUDE.md/архитектурный разбор
    AI-режима, пункт "message splitting"). Режет ТОЛЬКО по границам абзацев ("\\n\\n"), затем
    строк, затем слов — практически никогда не разрывает слово или короткий **жирный**/_курсивный_
    маркдаун-спан посередине, потому что работает на СЫРОМ тексте ДО format_answer_html: если бы
    резали уже готовый HTML, разбиение могло бы располовинить тег (`<b>...` без закрывающего
    `</b>` в следующем куске) — Telegram целиком отклоняет сообщение с несбалансированной
    разметкой. Каждый кусок форматируется в HTML ОТДЕЛЬНО, уже после разбиения (см.
    telegram_bot.get_ai_result_chunks) — тогда результат каждого куска гарантированно
    сбалансирован сам по себе."""
    if not answer:
        return [""]
    if len(answer) <= max_chars:
        return [answer]

    chunks = []
    current = ""

    def flush():
        nonlocal current
        if current:
            chunks.append(current)
            current = ""

    for paragraph in answer.split("\n\n"):
        candidate = f"{current}\n\n{paragraph}" if current else paragraph
        if len(candidate) <= max_chars:
            current = candidate
            continue
        flush()
        if len(paragraph) <= max_chars:
            current = paragraph
            continue
        for line in paragraph.split("\n"):
            candidate_line = f"{current}\n{line}" if current else line
            if len(candidate_line) <= max_chars:
                current = candidate_line
                continue
            flush()
            if len(line) <= max_chars:
                current = line
                continue
            for word in line.split(" "):
                if not word:
                    continue  # двойной/хвостовой пробел -> пустой токен, не тащим лишний пробел
                candidate_word = f"{current} {word}" if current else word
                if len(candidate_word) <= max_chars:
                    current = candidate_word
                    continue
                flush()
                # единственное место реальной физической обрезки — одно "слово" длиннее целого
                # сообщения целиком (в естественном тексте не встречается, чистая защита от краша)
                # — режем на куски по max_chars и добавляем ВСЕ, не теряя хвост
                if len(word) <= max_chars:
                    current = word
                else:
                    for i in range(0, len(word), max_chars):
                        chunks.append(word[i:i + max_chars])
    flush()
    return chunks


def format_answer_html(answer: str) -> str:
    """Лёгкий markdown от модели (**жирный**, "- " списки, "### заголовки") -> реальные
    HTML-теги Telegram. Сначала экранируем ВЕСЬ текст (защита от случайного/сломанного HTML в
    ответе модели — иначе модель могла бы случайно прислать что-то вроде "<3 ммоль" и сломать
    разметку сообщения), и только потом расставляем свои теги поверх уже экранированного текста —
    значит, наши теги не попадают под повторное экранирование."""
    import html
    escaped = html.escape(answer)
    escaped = re.sub(r"(?m)^#{1,6}\s*(.+)$", r"<b>\1</b>", escaped)  # заголовки ("### X") — модели
    # (особенно Gemini) иногда используют их вопреки системному промпту, где явно просят не надо
    escaped = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", escaped, flags=re.S)
    escaped = re.sub(r"(?<!_)_(?!_)(.+?)(?<!_)_(?!_)", r"<i>\1</i>", escaped, flags=re.S)
    escaped = re.sub(r"^[-*]\s+", "• ", escaped, flags=re.M)
    return escaped
