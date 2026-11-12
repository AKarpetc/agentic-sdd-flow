---
name: mr-size
description: Use when an MR or PR description on a .NET branch needs its size line, or when asked how big a branch is without its tests — "размер MR", "сколько строк без тестов", "add the size line", "how big is this MR". Prints the branch diff without tests, split into logic, models and contracts, EF migrations and other files, plus the tests on their own.
---

# MR size

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/skills/mr-size/scripts/mr_size.py" <repo> "$(git -C <repo> merge-base origin/master HEAD)"
```

Prints one line to close the MR description with:

```
Without tests: 7 files, +210/−35 (logic 3 files +150/−30, models and contracts 3 files +40/−5, EF migrations 1 file +20/−0). Tests: 2 files, +180/−0.
```

Use the repository's default branch in `merge-base` (`origin/main`, `origin/master`). Add `-v` to list every file with the kind it was counted as.

## How a file is classified

| Kind | Rule |
|---|---|
| tests | under a folder whose name contains `Test`, or a file ending in `Test.cs` / `Tests.cs` |
| EF migrations | under a `Migrations/` folder |
| logic | a `.cs` file that declares a method with a modifier (`public`, `private`, `static`, `async`, …) |
| models and contracts | any other `.cs` file — records, DTOs, enums, interfaces |
| other | everything else: `.csproj`, config, SQL, YAML |

The kind of a `.cs` file is read from its version at `HEAD`, so a deleted file counts as logic.
