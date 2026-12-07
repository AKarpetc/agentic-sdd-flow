# Ядро и языковые пакеты — статус

**2026-12-07: задачи 1–7 фазы 1 сделаны; дальше физическое разделение (задача 8).** English: [status.md](status.md). Итоговая архитектура: [architecture.ru.md](architecture.ru.md).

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

## Дальше

1. Физическое разделение на `plugins/agentic-sdd-flow` (ядро) и `plugins/asf-dotnet` (пакет): `marketplace.json`, правила, хуки, workflow, тесты.
2. Бенчмарк фазы 1 (запускается только по слову владельца).
3. Публикация первых бесплатных skills на Agensi (фаза 1b).
4. Фаза 2 (улучшения workflow) и пакеты TypeScript, Swift и Python.
5. Спайк LSP для пакетов TypeScript, Swift и Python: нужны `typescript-language-server` и `pyright` на этой машине; блокирует только фазу 3.
