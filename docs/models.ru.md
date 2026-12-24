# Модели по этапам

Сильные модели планируют и ревьюят, дешёвая пишет код, а когда квота одной подписки кончилась, работает другая. Кто что
делает, говорит блок `models` в `.claude/agentic-sdd-flow.json` проекта. Без него всё работает как раньше.
English: [models.md](models.md).

```json
"models": {
  "context":     { "models": ["claude:sonnet"] },
  "plan":        { "models": ["claude:opus"] },
  "planReview":  { "operator": "and", "models": ["agy:gemini-4-neon-high", "claude:opus"] },
  "code":        { "operator": "or", "models": ["claude:sonnet", "claude:opus"], "escalateAfter": 2, "risky": "claude:opus" },
  "review":      { "operator": "and", "models": ["agy:gemini-4-neon-high", "claude:opus"] },
  "finalReview": { "operator": "and", "models": ["agy:gemini-4-neon-high", "claude:opus"], "reviewers": ["team-reviewer"] }
}
```

| Поле | Что значит |
|---|---|
| `operator` | `and`: работают все, кто доступен. `or`, по умолчанию: первый доступный, порядок — приоритет |
| `models` | `claude:opus`, `sonnet`, `haiku` или `fable`; `agy:<имя>` из `agy models` |
| `escalateAfter` | `code`: после стольких неудач задачу берёт следующая модель. Считаются красные тесты и настоящая находка ревью, недоступность модели — нет |
| `risky` | `code`: модель для задач на рисковых путях пакета, например миграций |
| `reviewers` | `review`, `finalReview`: агенты проекта, которые ревьюят вместе с моделями, каждый на своей модели |

| Этап | Когда | `claude:` | `agy:` |
|---|---|---|---|
| `context` | агенты, которые только ищут | агент на этой модели | пока не используется |
| `plan` | брейншторм и план | сама сессия; если её модель другая, она скажет | нет |
| `planReview` | на маршрутах `standard` и `deep` | агент в чистом контексте | только чтение |
| `code` | правка больше одного файла | агент, по одной задаче плана | воркер в своей папке, см. [orchestrate.ru.md](orchestrate.ru.md) |
| `review` | после задачи на маршрутах, где задачи ревьюят | агент | только чтение |
| `finalReview` | один раз, когда ветка готова; без записи идёт как `review` | агент | только чтение |

## На один тикет или навсегда

Ваши слова в разговоре главнее конфига и действуют на этот тикет: «в этот раз код пишет Antigravity», «план проверь
только Опусом», «всё на Opus». «Всегда …» меняет конфиг, как и команда:

```
python3 <ядро>/bin/models.py show
python3 <ядро>/bin/models.py set code --models claude:sonnet,claude:opus --escalate-after 2 --risky claude:opus
python3 <ядро>/bin/models.py unset review
```

## Когда модель недоступна

Модель недоступна, если кончилась квота, нет программы или нет входа. Antigravity сообщает, когда квота вернётся; до
этого времени модель не вызывают (`~/.agentic-sdd-flow/state/models.json`). Отчёт называет всех, кто не участвовал, и
причину. Если на этапе не осталось никого, работа останавливается и спрашивает вас.

Antigravity ревьюит в режиме плана и песочнице, в отдельном рабочем дереве. Его находки проходят ту же проверку, что и
находки остальных.
