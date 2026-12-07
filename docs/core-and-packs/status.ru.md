# Ядро и языковые пакеты — статус

**2026-12-07: фаза 1 готова в коде (задачи 1–8): репозиторий — маркетплейс из ядра 0.3.0 и asf-dotnet 0.3.0; гейт бенчмарка ещё не прогнан.** English: [status.md](status.md). Итоговая архитектура: [architecture.ru.md](architecture.ru.md).

## Решено

- Три слоя:
  - **ядро** (`agentic-sdd-flow`): оркестрация, роли, продолжение после остановки, отчёт об остановке;
  - **языковые пакеты**: `asf-dotnet`, `asf-typescript`, `asf-swift`, `asf-python`;
  - **расширения проекта**: скилы, агенты и workflow из `.claude/` репозитория-потребителя или любого включённого плагина. Подключаются через `extensions` в `.claude/agentic-sdd-flow.json`.
- Один публичный репозиторий, один marketplace, несколько плагинов. Каждый пакет зависит от ядра.
- `asf-dotnet` сохраняет нынешний контракт правил без изменений.
- В этот репозиторий не попадает ничего, специфичного для работодателя, клиента или приватного проекта. Это обеспечивает проверка перед push по denylist, который хранится вне репозитория.
- Публичные доки идут парами: `<имя>.md` (английский) и `<имя>.ru.md` (русский).
- Изменения workflow:
  - TDD одним агентом на задачу;
  - продолжение из сохранённого состояния;
  - параллельные волны независимых задач в worktree;
  - детерминированная оценка размера;
  - критерии приёмки EARS с трассировкой к тестам;
  - фаза гейтов качества;
  - отчёт об остановке только в сессии.
- `html-docs` переезжает в ядро. Ядро также поставляет скил `connect-extension`.
- Переносимые skills: собственные самодостаточные skills экспортируются по стандарту Agent Skills и публикуются бесплатно, первым — на Agensi ([архитектура](architecture.ru.md#переносимые-skills)).
- 2026-12-05: skills docx, pdf и xlsx удалены — лицензия Anthropic запрещает их распространять.

## Сделано (2026-12-05)

- План фаз 1 и 1b: [plan-phase-1.ru.md](plan-phase-1.ru.md).
- Проверка приватных слов перед push: `scripts/check-private-terms.py`, `scripts/install-git-hooks.sh`, тесты.
- Схема конфига (`schemas/agentic-sdd-flow.schema.json`) и поддержка `extensions` в `scripts/asf_config.py` (с предупреждением об устаревании `handoffs`).
- Резолвер пакетов, ролей и расширений `bin/resolve.py` (`--check` с подсказкой ближайшего имени при опечатке, exit 2 при ошибке).
- Общий helper гейта `shared/gate_baseline.py` и `scripts/sync-shared.py` с проверкой расхождения.
- Скил `skills/connect-extension/SKILL.md`.
- Экспорт переносимых skills: `distribution.json` и `scripts/export-skills.py` (валидатор Agent Skills, запрет связей с плагином и чужих skills, сборка zip).

## Сделано (2026-12-07)

- `html-docs` в ядре (`skills/html-docs/`): без приватных упоминаний, корень доков — `HTML_DOCS_ROOT` или `docs` в текущей папке, скрипты запускаются из `${CLAUDE_PLUGIN_ROOT}`.
- Спайки на Claude Code 2.1.332, два одноразовых плагина:
  - workflow плагина A вызывает `B:<agent>` со схемой и получает результат;
  - хуки SessionStart и SubagentStart пакета внедряют `<asf-pack … manifest="${CLAUDE_PLUGIN_ROOT}/pack.json"/>` с подставленным путём; тег видят основная сессия, субагент `Agent` и агент workflow;
  - `"dependencies": ["<ядро>"]` в `plugin.json` пакета: установка пакета из маркетплейса ставит и ядро.
- Задача 8, физическое разделение: `plugins/agentic-sdd-flow` (ядро) и `plugins/asf-dotnet` (пакет, `dependencies` на ядро, `pack.json`); контракт 0.2.12 разделён на `CORE-CONTRACT.md` и `RULES-CONTRACT.md` пакета, тест следит, что каждая строка осталась ровно один раз; `sdd.js` принимает `args.roles`, `asf-dotnet:dotnet-sdd` генерируется из него `scripts/sync-shared.py`; скил ядра `feature` определяет пакет и передаёт работу `dotnet-feature`; Roslyn MCP в пакете, MCP баз данных в ядре.
- Спайк LSP: `lspServers` в плагине даёт модели тул `LSP` для TypeScript, Python и Swift. Ссылки между файлами из коробки не работают (TypeScript не находит `tsserver`, pyright возвращает только определение, sourcekit-lsp — ничего); сервер настраивает каждый пакет.

## Дальше

1. Гейт бенчмарка фазы 1 T1, T5, T6 (только по слову владельца), затем теги `agentic-sdd-flow--v0.3.0` и `asf-dotnet--v0.3.0` и мерж в main владельцем.
2. Место для ключевых hand-off (`review-environment`, `alerts`, …): в `extensions` его нет, поэтому `handoffs` всё ещё читается.
3. Публикация первых бесплатных skills на Agensi (фаза 1b).
4. Фаза 2 (улучшения workflow: в промптах workflow ещё .NET-формулировки), затем пакеты TypeScript, Swift и Python с настройкой LSP под язык.
