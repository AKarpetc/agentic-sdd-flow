# Расширения проекта

Репозиторий подключает к потоку свои скилы, агентов и workflow через `extensions` в
`.claude/agentic-sdd-flow.json`. Ядро и пакеты при этом не меняются. English: [extensions.md](extensions.md).

## Точки расширения

| Точка | Значение | Когда срабатывает |
|---|---|---|
| `roles.<role>` | одно имя на роль (`implementer`, `reviewer`, `tests`, `gapTests`, `verifier`, `debugger`, `planReviewer`, `reconciler`, `security`) | заменяет агента пакета или ядра в этой роли |
| `extraReviewers` | список агентов | ревьюят рядом с ревьюером пакета в каждой фазе ревью; их находки получают префикс `X<n>-`, дубли (тот же файл, строка и суть) объединяются, все проходят `findings-verifier` |
| `finalReview` | один скил или workflow | предлагается в отчёте вместо итогового ревью пакета, когда пользователь просит итоговое ревью |
| `onDone` | список скилов или workflow | предлагаются в отчёте после `done` (открыть merge request, развернуть превью, …) |
| `testing` | один скил или workflow | предлагается в отчёте: проверить изменение на тестовом окружении или устройстве |
| `texts` | один скил | пишет все тексты, которые читают люди: описания merge request и тикетов, комментарии, сообщения |
| `contracts` | список путей к файлам или объектов `{ "path": ..., "paths": [globs] }` | файлы правил, которые добавляются рядом с overlay в каждую сессию, субагента и промпт плана |
| `handoffs.<key>` | одно имя на ключ | берёт задачу, которую специалист называет в разделе **Hand-offs** (`review-environment`, `alerts`, `dashboards`, `service-tests`, …) |

Ядро перечисляет настроенные точки в блоке `<project-extensions>` в начале сессии, поэтому входной скил
находит их без чтения конфига. `extraReviewers` попадает в workflow как `args.extensions.extraReviewers`.

## Ссылки

- `name` — объект в `.claude/` репозитория: `skills/<name>/SKILL.md`, `agents/<name>.md` или
  `workflows/<name>.js`.
- `<plugin>:<name>` — объект включённого плагина, например `asf-swift:ios-e2e`.
- `contracts` принимает пути от корня репозитория. Запись `{ "path": ..., "paths": [globs] }` вставляется,
  только когда файл текущей задачи подходит под один из шаблонов (`*` — внутри каталога, `**/` — через
  каталоги); если файлы задачи не записаны, она вставляется всегда.

## Пример

```json
{
  "$schema": "https://raw.githubusercontent.com/AKarpetc/agentic-sdd-flow/main/plugins/agentic-sdd-flow/schemas/agentic-sdd-flow.schema.json",
  "extensions": {
    "extraReviewers": ["team-reviewer"],
    "finalReview": "release-review",
    "onDone": ["open-mr", "deploy-preview"],
    "testing": "env-testing",
    "texts": "team-voice",
    "contracts": [".claude/rules/OVERLAY-CONTRACT.md", { "path": "docs/SQL-RULES.md", "paths": ["**/*.sql"] }],
    "handoffs": { "review-environment": "deploy-preview", "alerts": "alert-rules" }
  }
}
```

## Проверка конфига

```
python3 <корень плагина agentic-sdd-flow>/bin/resolve.py --project-dir <repo> --check
```

Каждая ссылка должна существовать. Ошибка называет ключ и ближайшее найденное имя, а поток не стартует, пока
проверка не пройдёт. Старый `handoffs` верхнего уровня всё ещё читается: он переносится в
`extensions.handoffs` с предупреждением.

## Подключить расширение

Попросите агента «подключи `<name>` к тестированию» (или к другой точке). Скил
`agentic-sdd-flow:connect-extension` находит объект, выбирает точку, записывает ссылку, запускает проверку и
показывает изменённый фрагмент конфига.
