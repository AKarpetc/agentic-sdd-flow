# Ядро и языковые пакеты — план фаз 1 и 1b

> **Для агентов:** Выполнять по задачам через TDD. Коммит и push после каждой задачи. English: [plan-phase-1.md](plan-phase-1.md).

**Цель:** Разделить `agentic-sdd-flow` на ядро (`agentic-sdd-flow`) и языковой пакет `.NET` (`asf-dotnet`), добавить точки расширения проекта и экспорт переносимых skills, сохранив поведение 0.2.12.

**Архитектура:** Сначала собираем всю аддитивную инфраструктуру ядра (`check-private-terms.py`, схему и `extensions`, `resolve.py`, `sync-shared.py`, `connect-extension`, `html-docs`, `export-skills.py`) с unit-тестами, затем выполняем физическое разделение на `plugins/agentic-sdd-flow` и `plugins/asf-dotnet` в `.claude-plugin/marketplace.json`.

**Стек:** Python 3.9+ (только stdlib `unittest`), Node.js 22 (workflows и `html-docs`), Bash (`shellcheck`), манифесты плагинов Claude Code (`claude plugin validate`).

**Спецификация:** [architecture.ru.md](architecture.ru.md)

## Общие ограничения

- В скриптах и тестах плагина — только stdlib Python.
- Формат коммитов: `<Description> (<type>)` (без ключа Jira и без префиксов Conventional Commits).
- Публичные доки идут парами: `<name>.md` и `<name>.ru.md`.
- В репозитории нет приватных слов работодателя, клиента или закрытых проектов.
- Пакеты не импортируют код ядра во время работы; общие хелперы копируются через `scripts/sync-shared.py` с тестом на расхождение.
- После каждой задачи зелёные `python3 -m unittest discover -s tests` и `claude plugin validate`.

## Задачи

1. **Проверка приватных слов перед push:** `scripts/check-private-terms.py`, `scripts/install-git-hooks.sh`, `tests/test_check_private_terms.py`. Читает внешний denylist (`--denylist` / `ASF_DENYLIST` / `~/.config/agentic-sdd-flow/denylist.txt`), пропускает бинарники, поддерживает `--range` и `--allow-missing`.
2. **Схема и `extensions` в `asf_config.py`:** `schemas/agentic-sdd-flow.schema.json`, `extensions_config()` в `scripts/asf_config.py` (чтение `extensions`, предупреждение об устаревании `handoffs`), тесты в `tests/test_asf_config.py`.
3. **Резолвер пакетов, ролей и расширений (`bin/resolve.py`):** парсинг `<asf-pack>`, автоопределение пакета с приоритетом `dotnet > swift > python > typescript`, цепочка ролей `repo → pack → core`, `--check` с подсказкой ближайшего имени при опечатке, exit 2 при ошибке; тесты `tests/test_resolve.py`.
4. **Общий helper гейта и `scripts/sync-shared.py`:** `shared/gate_baseline.py` («блокировать только новые нарушения»), `scripts/sync-shared.py` (`--check` для CI), тесты `tests/test_sync_shared.py`.
5. **Скил `connect-extension`:** `skills/connect-extension/SKILL.md` — подбор точки расширения, запись в `.claude/agentic-sdd-flow.json`, запуск `resolve.py --check`.
6. **Перенос `html-docs` в ядро:** очистка от приватных упоминаний, перенос в `skills/html-docs/`, проверка тестами и `check-private-terms.py`.
7. **Экспорт переносимых skills (фаза 1b):** `distribution.json`, `scripts/export-skills.py` (валидатор Agent Skills, запрет связей с плагином и чужих skills из `THIRD_PARTY_NOTICES.md`, denylist, сборка `dist/skills/<name>.zip`), тесты `tests/test_export_skills.py`.
8. **Физическое разделение на `plugins/agentic-sdd-flow` и `plugins/asf-dotnet`:** перенос файлов, `pack.json`, SessionStart hook `<asf-pack>`, `dependencies`, разделение `CORE-CONTRACT.md` / `RULES-CONTRACT.md`, `hooks.json`, `.mcp.json`, обобщение `workflows/sdd.js` + алиасы `asf-dotnet`, обновление `marketplace.json`, тестов и CI.
