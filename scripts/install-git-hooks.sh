#!/usr/bin/env bash
set -euo pipefail

repo_root="$(git rev-parse --show-toplevel)"
hook_path="${repo_root}/.git/hooks/pre-push"

cat > "${hook_path}" <<'HOOK'
#!/usr/bin/env bash
set -euo pipefail

repo_root="$(git rev-parse --show-toplevel)"
python3 "${repo_root}/scripts/check-private-terms.py" --pre-push
HOOK

chmod +x "${hook_path}"
echo "Installed pre-push hook at ${hook_path}"
