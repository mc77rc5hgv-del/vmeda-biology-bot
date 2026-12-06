# VMEDA Mini App

Клиент на React, TypeScript и Vite. При запуске из Telegram точка входа обменивает `initData` на сессию VMEDA. В обычном браузере доступен демонстрационный режим. Авторизованные запросы идут через публичный FastAPI gateway.

## Где менять

| Задача | Файл или каталог |
|---|---|
| Запуск, вход через Telegram и обновление сессии | `src/main.tsx` |
| Оболочка приложения и список маршрутов | `src/App.tsx`, `src/app/AppRoutes.tsx` |
| Переход на подписку, область экзамена и запоминание страницы | `src/app/useAppNavigation.ts` |
| Экраны и элементы интерфейса | `src/pages/`, `src/components/`, `src/styles/` |
| Сеть, авторизация запросов и защищённые изображения | `src/lib/api/client.ts` |
| Сессия, профиль, доступ и пробный просмотр | `src/lib/api/account.ts` |
| Тарифы, Stars, СБП и история покупок | `src/lib/api/billing.ts`, `src/pages/Subscriptions.tsx` |
| Анатомия и гистология | `src/lib/api/anatomy.ts`, `src/lib/api/histology.ts` |
| Материалы, группы, поиск, прогресс и AI | `src/lib/api/content.ts`, `learning.ts`, `ai.ts` в той же папке |

`src/lib/api.ts` выбирает реальный API или демонстрационные данные там, где сценарий поддерживает оба режима. `src/lib/apiClient.ts` сохраняет общий набор импортов. Добавляй новые запросы в предметный файл в `src/lib/api/`. Для передачи токена и обработки ошибок используй существующий сетевой слой.

## Запуск и проверка

```bash
npm ci
npm run dev
npm run build
npm run lint
node tests/subscriptions.mjs
node tests/security-headers.mjs
```

Для локальной работы с отдельным API укажи `VITE_API_BASE_URL`. По умолчанию клиент обращается к `http://localhost:8000`. Для проверки авторизации используй запуск из Telegram через тестового бота. Production-сборку в `dist/` раздаёт `npm start`.

Фронтенд развёртывается из `feature/vmeda-mini-app`. Архитектура бота и API описана в [карте проекта в ветке main](https://github.com/mc77rc5hgv-del/vmeda-biology-bot/blob/main/docs/architecture.md).
