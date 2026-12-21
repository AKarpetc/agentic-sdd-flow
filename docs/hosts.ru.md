# Antigravity из тех же исходников

`.claude/` остаётся единственным источником скилов, правил и субагентов проекта. `asf-hosts` строит из него то, что
читает Antigravity, а хук ядра PostToolUse пересобирает это после каждой правки в `.claude/{agents,skills,rules}/`
или в `.claude/agentic-sdd-flow.json`.

| Источник | Antigravity читает | Как |
|---|---|---|
| `.claude/skills/<имя>/SKILL.md` | `.agents/skills.json` | указатель на `.claude/skills` с `exclude`, без копий |
| `.claude/rules/*.md`, `overlayContract`, `extensions.contracts` | `.agents/rules/<имя>.md` | относительные симлинки |
| контракт ядра и правила пакетов из `packRules` | `.agents/rules/asf-*.md` | сгенерированные копии: контракт пакета всегда включён, полные тексты — `model_decision` |
| `.claude/agents/*.md` | `~/.gemini/config/plugins/<plugin>/agents/` | конвертация: инструменты Antigravity, `subagent: true`, `mainAgent: false`, без `model`, описание длиннее 400 символов обрезается до первых предложений — при нехватке бюджета Antigravity первыми выкидывает самые длинные |

## Настройка

```json
{
  "hosts": {
    "antigravity": {
      "skills": { "exclude": ["local-browser"] },
      "packRules": ["asf-dotnet"],
      "agents": { "plugin": "my-project-agents" }
    }
  }
}
```

| Ключ | По умолчанию | Смысл |
|---|---|---|
| `dir` | `.agents` | куда пишет asf-hosts; Antigravity читает и старую `.agent/` и объединяет обе |
| `skills.paths` | `[".claude/skills"]` | папки скилов в `skills.json` |
| `skills.exclude` | `[]` | скилы, которые Antigravity грузить не должен; скилы с битым frontmatter исключаются сверх этого |
| `packRules` | `[]` | пакеты, чьи правила копируются; вместе с ними — контракт ядра |
| `agents.plugin` | нет | имя сгенерированного плагина Antigravity; без него субагенты не конвертируются |
| `agents.source` | `.claude/agents` | где лежат субагенты |

Затем `asf-hosts sync` (`plugins/agentic-sdd-flow/bin/asf-hosts`). `asf-hosts check` ничего не пишет и выходит с 1
при расхождении или проблеме. `sync` не заменяет файл, который сгенерировал не он: называет его и останавливается.
Удаляет только свои прежние выходы, записанные в `.agents/.asf-hosts.json`.

## Правила: один файл для обоих

Antigravity грузит правило только с `trigger` во frontmatter и обрезает его на 24 000 байт. Claude Code читает из
frontmatter правила только `paths`, а `trigger` игнорирует, поэтому один файл годится обоим:

```markdown
---
trigger: always_on
---

# Overlay contract
```

`asf-hosts sync --fix` добавляет `trigger: always_on` каждому правилу без него. Правило больше 22 000 байт — ошибка:
разбейте его на части до 20 КБ. Правила `always_on` делят бюджет правил Antigravity в 20 000 токенов; сверх него
правило становится ссылкой, которую агент читает по требованию. Правило, нужное только для части работы, можно
сделать `trigger: model_decision` с `description`: Antigravity загрузит его, когда работа этого требует, а Claude
Code по-прежнему грузит его на старте.

## Скилы, которые работают в обоих

Antigravity пропускает скил, у которого в `SKILL.md` нет YAML frontmatter или `description` пустой; `sync` такой
скил исключает и называет. `name`, не совпадающий с именем папки, нарушает спецификацию Agent Skills и даёт
предупреждение; agy 1.6.1 такой скил всё равно грузит. Скил, который вызывает инструмент `Workflow`, инструмент
`mcp__` или `${CLAUDE_PLUGIN_ROOT}`, получает предупреждение, если в тексте не сказано, что делать в Antigravity —
например, раздел `## Antigravity`: `call_mcp_tool` с `ServerName` и `ToolName`, пути от папки скила.

## Свои скилы и субагенты плагина

`asf-hosts sync --global` показывает Antigravity скилы и субагенты плагина из списка
`~/.agentic-sdd-flow/antigravity.json` — для всех рабочих папок:

```json
{ "skills": ["postgres-best-practices", "docker"], "agents": ["docs-sync", "findings-verifier"],
  "userSkills": ["qr-code"] }
```

`userSkills` — скилы из `~/.claude/skills`. Каждое `~/.claude/rules/*.md` — личные правила, которые Claude Code
грузит во всех проектах, — симлинком попадает в `rules/` сгенерированного плагина, поэтому общее для обоих правило
живёт там одним файлом с `trigger` во frontmatter.

Скилы попадают в `~/.gemini/config/skills.json` с `include_only` и указывают на копию маркетплейса
(`~/.claude/plugins/marketplaces/agentic-sdd-flow/plugins/<plugin>/skills`): этот путь переживает обновления.
Субагенты конвертируются в `~/.gemini/config/plugins/agentic-sdd-flow/`. Скилы, субагенты, workflow и инструменты
MCP делят бюджет настроек Antigravity, и то, что в него не влезло, выпадает; перечисляйте только то, чем там
пользуются.
