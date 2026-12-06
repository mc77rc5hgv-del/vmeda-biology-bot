# Как устроен VMEDA

## Где вносить изменения

| Задача | Первый файл или каталог |
|---|---|
| Команды бота, старт, глобальные меню и порядок регистрации | [`telegram_bot.py`](../telegram_bot.py) |
| Сценарии предметов и админ-панели в Telegram | [`handlers/`](../handlers/) |
| Каталог тарифов, цены и расчёт доступа | [`services/access.py`](../services/access.py), [`services/content_access.py`](../services/content_access.py) |
| Проверка доступности покупки и сохранение действующих прав при выдаче подписки | [`services/payments/subscriptions.py`](../services/payments/subscriptions.py) |
| Счета и подтверждения Telegram Stars | [`services/payments/stars.py`](../services/payments/stars.py) |
| СБП в боте и обработка платежа | [`handlers/subscription_sbp.py`](../handlers/subscription_sbp.py), [`services/payments/runtime.py`](../services/payments/runtime.py) |
| Каталог подписок для Mini App и веб-витрины | [`web_api/subscription_catalog.py`](../web_api/subscription_catalog.py) |
| Состояние доступа к предмету и список предметов в ответах API | [`web_api/access_status.py`](../web_api/access_status.py), [`web_api/subject_catalog.py`](../web_api/subject_catalog.py) |
| Вход, API-маршруты, ограничения запросов | [`web_api/main.py`](../web_api/main.py), [`web_api/routers/`](../web_api/routers/), [`web_api/deps.py`](../web_api/deps.py) |
| Учебные материалы и загрузка банков | [`repositories/knowledge.py`](../repositories/knowledge.py), [`web_api/content.py`](../web_api/content.py), предметные JSON в корне |
| Прогресс, избранное и журнал попыток | [`web_api/learning.py`](../web_api/learning.py), [`web_api/exam_journal.py`](../web_api/exam_journal.py) |
| Промпты, разбор заданий и AI-провайдеры | [`ai/`](../ai/) и [`web_api/routers/ai.py`](../web_api/routers/ai.py) |
| Экраны и навигация мини-приложения | `miniapp/src/` в ветке `feature/vmeda-mini-app`. Инструкция в `miniapp/README.md` той же ветки |

## Процессы и данные

| Процесс | Запуск | За что отвечает |
|---|---|---|
| Бот и внутренний API владельца | `python telegram_bot.py`, режим `owner` | Telegram updates, запись `stats.json` и платёжного журнала `billing.sqlite3`, внутренние обработчики публичного API |
| Публичный API | `python -m web_api.run`, режим `gateway` | Принимает запросы Mini App и витрины, передаёт их владельцу, хранит SQLite-журнал обучения на собственном диске |
| Mini App | `npm run build`, затем `npm start` из `miniapp/` | Отдаёт клиентскую сборку и обращается к публичному API |

Бот и gateway развёртываются из `main`, фронтенд из `feature/vmeda-mini-app`. У бота и gateway отдельные диски. Бот обращается к журналу обучения через внутренний RPC. Путь запуска и переменные окружения см. в [инструкции развёртывания](../DEPLOY_SYNC_RU.md).

Для нового Telegram-сценария размещай обработчик в `handlers/` и подключай из точки входа. Для общей логики используй предметный модуль в `services/`. HTTP-маршруты собирают ответ и вызывают эти же сервисы. `web_api/subscriptions.py` сохраняет старые импорты для вспомогательных скриптов.

## Проверки перед объединением

Из корня backend-ветки с установленными зависимостями:

```bash
ruff check .
python tests/run_all.py
python -m pytest web_api/tests -q
python sync_tests/check_sync.py
python sync_tests/check_services.py
```

Для правок предмета в двух интерфейсах проверяй соответствующий тест в `tests/` и публичный API в `web_api/tests/`. Для изменения цены или способа оплаты проверяй создание счёта, повторную обработку подтверждения и сохранение уже оплаченного доступа.
