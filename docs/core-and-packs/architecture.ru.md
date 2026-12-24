# Ядро и языковые пакеты — итоговая архитектура

Состояние после изменения core-and-packs: одно ядро, четыре языковых пакета, расширения проекта и репозитории, которые их подключают. Статус и следующие шаги: [status.ru.md](status.ru.md). English: [architecture.md](architecture.md).

## Слои

```mermaid
flowchart TB
    subgraph MP["Маркетплейс: github.com/AKarpetc/agentic-sdd-flow"]
        CORE[agentic-sdd-flow — ядро]
        DN[asf-dotnet]
        TS[asf-typescript]
        SW[asf-swift]
        PY[asf-python]
    end
    subgraph R1["Репозиторий A — сервисы на .NET"]
        A[settings.json]
        AX[.claude/ — свои skills, агенты, workflow]
    end
    subgraph R2["Репозиторий B — iOS-приложение"]
        B[settings.json]
        BX[.claude/ — свои skills, агенты]
    end
    subgraph R3["Репозиторий C — несколько языков"]
        C[settings.json]
    end

    DN -- dependencies --> CORE
    TS -- dependencies --> CORE
    SW -- dependencies --> CORE
    PY -- dependencies --> CORE

    A -- enabledPlugins --> CORE
    A -- enabledPlugins --> DN
    B -- enabledPlugins --> CORE
    B -- enabledPlugins --> SW
    C -- enabledPlugins --> CORE
    C -- "enabledPlugins: все четыре пакета" --> DN & TS & SW & PY

    CORE -- "extensions: roles, finalReview, onDone, testing, texts, contracts" --> AX
    CORE -- "extensions: testing, contracts" --> BX
```

| Слой | Что решает | Где живёт |
|---|---|---|
| Ядро | Оркестрация: оценка размера, маршрут, workflow `sdd`, проверка находок, продолжение, отчёт об остановке | плагин `agentic-sdd-flow` |
| Языковой пакет | Контракт правил, гейт записи, навигация по коду, команды сборки, тестов и качества, risk glob, агенты implement / review / gap tests | плагины `asf-dotnet`, `asf-typescript`, `asf-swift`, `asf-python` |
| Расширения проекта | Свои skills, агенты, workflow и правила репозитория | `.claude/` репозитория или любой включённый плагин; подключаются только через `extensions` |
| Переносимые skills | Самодостаточные skills для других агентов и маркетплейсов skills | `distribution.json` ядра и пакетов → `dist/skills/`; см. [Переносимые skills](#переносимые-skills) |

- Все шесть плагинов лежат в этом репозитории. Версии — git-теги `<plugin>--v<semver>`, по ним разрешаются диапазоны `dependencies`. Репозиторий на пакет отклонён: формат манифеста и ядро меняются вместе.
- Один плагин со всеми языками отклонён: описания skills каждого включённого плагина грузятся в каждую сессию, и репозиторий только на .NET тащил бы skills TypeScript, Swift и Python.
- Репозиторий включает ядро и только нужные пакеты. Пакет подтягивает ядро через `dependencies`.
- Пакеты не импортируют код ядра во время работы: путь установки другого плагина не стабильный контракт. Общий helper гейта («блокировать только новые нарушения») копируется в каждый пакет скриптом `scripts/sync-shared.py`; тест падает, когда копии расходятся.
- Репозиторий без .NET не видит ни одного skill с именем .NET: заглушек `agentic-sdd-flow:dotnet-*` в ядре нет.
- Офисных skills (docx, pdf, xlsx) нет: skills Anthropic под проприетарной лицензией, распространять их нельзя. Их ставят из anthropics/skills.

### Что поставляет каждый плагин

| Плагин | Состав |
|---|---|
| ядро | агенты: запасные implementer и reviewer, findings-verifier, debugger, plan-reviewer, evidence-reconciler, design-*, docs-sync, migration-reviewer, postgres-specialist; skills: feature, quality-gates, architecture-design, spec-coding, html-docs, connect-extension, моделирование угроз, postgres, docker, ci-cd, lossless-doc-compress, mr-size, assertion-quality, test-gap-analysis; `workflows/sdd.js`, `architecture-design.js`; `bin/resolve.py`, `size.py`, `trace.py`; `rules/CORE-CONTRACT.md`; `schemas/agentic-sdd-flow.schema.json` |
| asf-dotnet | сегодняшний контракт правил без разделов, ушедших в ядро (текст правил не меняется), `check-rules.py`, гейт context-pack, Roslyn `bin/`, агенты и skills .NET, алиасы `dotnet-feature` и `dotnet-sdd` |
| asf-typescript, asf-swift, asf-python | `pack.json`, `rules/`, скрипт гейта, `lspServers`, агенты implementer / reviewer / tests-writer, skills языка |

### Сравнение пакетов

| Пакет | Гейт записи | Навигация | Тесты | Покрытие | Мутации | AC-id в тесте |
|---|---|---|---|---|---|---|
| asf-dotnet | check-rules.py | Roslyn | `dotnet test` | coverlet | Stryker.NET + CRAP < 10 | `[Trait("AC", "AC-3")]` |
| asf-typescript | eslint на файле с baseline; ошибки типов из диагностики LSP | typescript-language-server | vitest / jest; Playwright e2e | v8 / istanbul | Stryker-JS | название теста `it("AC-3: …")` |
| asf-swift | swiftlint, если настроен, иначе `swift format lint` | sourcekit-lsp | `xcodebuild test` (XcodeGen) / `swift test` | xccov | Muter, если установлен, иначе `not run` | имя метода `test_AC3_…` |
| asf-python | ruff с baseline; диагностика pyright | pyright | pytest | pytest-cov + diff-cover | mutmut | `@pytest.mark.ac("AC-3")` или `test_ac3_…` |

`asf-swift` задаёт `maxParallel: 1`: параллельные сборки Xcode конкурируют за симулятор и DerivedData.

В workflow ядра нет названий языков. Языковые формулировки их промптов — инструкцию ревью, источники context pack, подсказку о повторном прогоне тестов, инструменты навигации — даёт `workflowText` в `pack.json` пакета. Они вшиваются в алиас-workflow пакета (`asf-dotnet:dotnet-sdd`) или передаются как `args.text`; без них ядро берёт нейтральные формулировки.

## Один запуск фичи

```mermaid
sequenceDiagram
    autonumber
    actor Dev as Разработчик
    participant F as skill feature
    participant R as resolve.py
    participant Z as size.py
    participant W as workflow sdd
    participant P as агенты пакета
    participant C as агенты ядра
    participant X as расширения проекта
    participant S as run-state.json
    Dev->>F: /agentic-sdd-flow:feature KEY описание
    F->>R: Bash: resolve.py
    R-->>F: pack, roles, commands (JSON)
    F->>Z: Bash: size.py
    Z-->>F: signals, route, ambiguous
    F->>Dev: маршрут ≤ 10 строк, не выше maxAutoTier
    F->>W: Workflow agentic-sdd-flow:sdd (args)
    W->>P: TDD-агент задачи: red → green
    W->>P: ревьюер пакета
    W->>X: extraReviewers, параллельно
    W->>C: findings-verifier на каждую находку
    W->>P: гейты качества, затем gapTests
    W-->>F: статусы и коммиты задач, gates, acTrace
    F->>S: запись при каждом возврате
    F->>Dev: отчёт об остановке + onDone
```

| № | Шаг | Подробности |
|---|---|---|
| 1 | Вход | `/agentic-sdd-flow:feature KEY <описание> [--tier quick\|light\|mix\|standard\|deep] [--project <name>] [--resume]`. `/asf-dotnet:dotnet-feature` — алиас с `--pack dotnet`. |
| 2–3 | Разрешение | Для каждой роли: конфиг репозитория → манифест пакета → универсальный агент ядра. Пакет: любой маркер `detect` в корне проекта, иначе любой маркер `detectFallback` (asf-python: папка, где только скрипты `*.py`); приоритет dotnet > swift > python > typescript; равный верхний приоритет останавливает запуск. Пути к манифестам — из тега `<asf-pack name version manifest>`, который вставляет SessionStart hook пакета. Exit 2, если пакета нет, их два или нет агента — до отправки любого агента. |
| 4–5 | Размер | Сигналы из блоков Files плана, сопоставленных с risk glob пакета; модель спрашивается только при `ambiguous` и только чтобы выбрать между двумя соседними маршрутами. |
| 6 | Предложение | Маршрут ограничен `routing.maxAutoTier`. |
| 7 | Запуск | `quick` идёт в сессии: brainstorming → TDD, без workflow. Остальные маршруты вызывают `sdd` с `{ project, projectDir, plan, spec, taskKey, mode, pack, roles, commands, resume }`; workflow не читает файлы. |
| 8 | Реализация | Один агент пишет падающий тест, затем код. Тест, зелёный до изменения, даёт `needs_context`. Независимые задачи идут волнами, каждая в своём worktree от head волны, интеграция — cherry-pick в порядке плана. |
| 9–10 | Ревью | Ревьюер пакета и `extraReviewers` параллельно; находки получают префиксы (`R1`, `X1-1`) и дедуплицируются по file + line + issue. Light и mix ревьюят всю ветку, а не каждую задачу. |
| 11 | Проверка | В раунд фиксов идут только реальные блокирующие находки: `maxFixRounds` 5, stall 2, debugger перед раундом после отсутствия прогресса. Фикс тоже начинается с падающего теста. |
| 12 | Гейты | `coverageDiff` и `mutationDiff` пакета на `base..head`, бюджет `gateMinutes` (15); превышение — `not run: budget`. Выжившие мутанты и непокрытые изменённые строки уходят в `gapTests`. |
| 13 | Финальное ревью | Ревью всей ветки; `trace.py` делает находку Important из каждого критерия приёмки без помеченного теста. |
| 14 | Состояние | Skill пишет `run-state.json` из результата; `--resume` пропускает принятые задачи, проверив, что их коммиты — предки HEAD (по коммиту, затем по `git patch-id`: rebase переживается, squash отклоняется). |
| 15 | Отчёт | Только в сессии, уведомлений вне её нет. Здесь предлагаются расширения `onDone`. |

### Оценка размера

| Сигнал | Маршрут |
|---|---|
| ≤ 2 production-файлов, нет попаданий в risk glob | quick |
| 3–5 файлов в одном проекте или внутренняя точка входа | mix |
| > 5 файлов или схема хранилища (`risk.store`) | standard |
| `risk.contract`, миграция существующих строк, ≥ 2 проектов или `risk.infra` | deep |

Лестница: quick < light < mix < standard < deep; ограничение сравнивается по её порядку. `light` только принудительно. `ambiguous` — когда счётчик в пределах 1 от порога или путей нет.

## Расширения проекта

```mermaid
flowchart LR
    W[workflow sdd и skill feature] --> RO[roles / extraReviewers]
    W --> FR[finalReview]
    W --> OD[onDone]
    W --> TE[testing]
    W --> TX[texts]
    W --> CO[contracts]
    RO & FR & OD & TE & TX & CO --> N{"имя"}
    N -- "без префикса" --> L[.claude/ репозитория]
    N -- "plugin:name" --> PL[включённый плагин]
```

| Точка | Когда вызывается | Пример: репозиторий A (.NET) | Пример: репозиторий B (iOS) |
|---|---|---|---|
| `roles` | роли workflow; `extraReviewers` — рядом с ревьюером пакета | `extraReviewers: []` | — |
| `finalReview` | вместо итогового ревью, по запросу | `release-review` | — |
| `onDone` | предлагается в отчёте после `done` | `open-mr`, `deploy-preview` | — |
| `testing` | проверка на тестовом окружении или устройстве | `env-testing` | `e2e` |
| `texts` | тексты, которые уходят людям | `team-voice` | — |
| `contracts` | файлы правил поверх overlay | `.claude/rules/OVERLAY-CONTRACT.md` | `.claude/rules/OVERLAY-CONTRACT.md` |

Репозиторий B после включения ядра и `asf-swift`:

```jsonc
// .claude/settings.json
"extraKnownMarketplaces": {
  "agentic-sdd-flow": { "source": { "source": "github", "repo": "AKarpetc/agentic-sdd-flow" } }
},
"enabledPlugins": {
  "agentic-sdd-flow@agentic-sdd-flow": true,
  "asf-swift@agentic-sdd-flow": true
}

// .claude/agentic-sdd-flow.json
"extensions": {
  "testing":   "e2e",
  "contracts": [".claude/rules/OVERLAY-CONTRACT.md"]
}
```

- Имя без префикса — объект из `.claude/` репозитория, `<plugin>:<name>` — объект включённого плагина. Тип (skill, агент, workflow) определяется по найденному файлу.
- Если и у репозитория, и у пакета есть skill для одной работы (build, run, debug, e2e, screenshots), в `extensions` указывается skill репозитория; skill пакета остаётся доступен как `asf-swift:ios-*`.
- Факты репозитория — таргеты сборки, формат коммита, базовая ветка — идут в `extensions.contracts`, а не в контракт пакета.
- Skills без точки расширения (релиз, подпись, трекер задач) ядро не вызывает, они работают как раньше.
- `resolve.py --check` проверяет `extensions` по схеме и наличие каждого объекта, называя ключ и ближайшее имя при опечатке. Поток не запускается при ошибке конфига.
- Skill `agentic-sdd-flow:connect-extension` по просьбе «подключи X» выбирает точку, пишет ссылку и запускает проверку.
- Ключи hand-off (`review-environment`, `alerts`, …) указывают на скилы и агентов в `extensions.handoffs`; старый ключ `handoffs` верхнего уровня читается одну версию с предупреждением.

## Переносимые skills

Часть skills ядра и пакетов экспортируется отдельными папками по стандарту [Agent Skills](https://agentskills.io) и бесплатно публикуется в маркетплейсах skills, первым — [Agensi](https://agensi.io). Такие skills ставятся в Claude Code, Cursor, Copilot и другие агенты. Workflow, агенты, хуки, MCP и `dependencies` работают только в Claude Code и не экспортируются: полный поток остаётся в плагинах.

| Правило | Проверка |
|---|---|
| Папка самодостаточна: `SKILL.md`, `scripts/`, `references/` | экспорт копирует только папку skill |
| Frontmatter: `name` ≤ 64 символов, `description` ≤ 1024, `license`, `metadata.version` | валидатор Agent Skills |
| Нет `${CLAUDE_PLUGIN_ROOT}`, `agentic-sdd-flow:`, `asf-*:`, `mcp__` и вызова Workflow | тест падает на совпадении |
| Субагенты — только если агент их поддерживает, иначе работа идёт в сессии | ревью текста skill |
| Только собственные skills; чужие (MIT, Apache-2.0) не экспортируются | лицензия и `THIRD_PARTY_NOTICES.md` |
| Нет приватных слов | тот же denylist, что перед push |

- Список экспорта — `distribution.json` в корне ядра и каждого пакета: имя, версия, цена `free`.
- `scripts/export-skills.py` собирает `dist/skills/<name>.zip` и запускает проверки; тест в CI проверяет каждый skill из списка.
- Агенты, полезные вне потока (findings-verifier, plan-reviewer, evidence-reconciler), получают skill-версию; тест падает, когда текст роли в агенте и в skill расходится.
- `sdd-lite` — новый skill ядра: спецификация → план → TDD → ревью в одной сессии без workflow; в конце указывает на полный плагин.
- Первые кандидаты: `spec-coding`, `mr-size`, `sdd-lite`, findings-verifier, plan-reviewer, evidence-reconciler; из `asf-dotnet` — `ssdt-reviewer`, `tests-writer`, `dotnet-code-review` без Roslyn. Авторство каждого проверяется перед экспортом.

## Выпуск

| Фаза | Что выходит | Гейт |
|---|---|---|
| 1 | ядро 0.3.0 + asf-dotnet 0.3.0, поведение 0.2.12 | бенчмарк T1, T5, T6: те же маршруты и оценки (±1 критерий, стоимость ±15 %) |
| 1b | `distribution.json`, `export-skills.py`, первые бесплатные skills на Agensi | проверки экспорта зелёные; каждый skill прогнан в Claude Code и ещё одном агенте |
| 2 | ядро 0.4.0: TDD-агент, продолжение, волны, `size.py`, EARS + trace, фаза гейтов, отчёт об остановке | T6 `standard` 10/10 при ≤ 2× стоимости superpowers; T1 маршрутизирован одинаково 3/3; принудительная остановка и продолжение не переигрывают ни одной принятой задачи |
| 3 | asf-typescript 0.1.0 | контракт одобрен владельцем, гейт advisory, две generic-фикстуры со скрытой приёмкой, одна реальная задача; затем гейт блокирующий |
| 4 | asf-swift 0.1.0 | то же |
| 5 | asf-python 0.1.0 | то же |

Откат: потребитель закрепляет предыдущий ref маркетплейса в `.claude/settings.json` и перезагружает плагины. Фазы выпускаются отдельно, поэтому неудачная фаза откатывается сама по себе.
