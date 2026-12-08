#!/usr/bin/env bash
# Stage a root-owned worker copy and a private tenant environment template.
# This script does not install, enable, or start a unit.
set -euo pipefail

if [[ $# -ne 2 || ! $1 =~ ^[0-9]{5,15}$ || ! $2 =~ ^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$ || $2 == _state ]]; then
    echo "usage: install-tenant-watcher.sh <tenant-id> <instance>" >&2
    exit 2
fi
if [[ $EUID -ne 0 ]]; then
    echo "Run this staging script as root during deployment." >&2
    exit 1
fi
tenant_id=$1
instance=$2
tenant_user="t${tenant_id}"
tenant_group=$(id -gn "$tenant_user")
tenant_home="/srv/ai-tenants/${tenant_id}"
source_dir=$(cd "$(dirname "$0")" && pwd)
core_source=$(cd "${source_dir}/../telegram-ai-core" && pwd)
destination=/opt/telegram-ai/codex-ask
env_file="${tenant_home}/.private/codex-ask.env"
codex_home="${tenant_home}/.codex-jarvis"

[[ -x /opt/telegram-ai/relay/.venv/bin/python ]] || { echo "Missing /opt/telegram-ai/relay/.venv" >&2; exit 1; }
[[ -x /opt/codex/bin/codex ]] || { echo "Missing tenant Codex CLI" >&2; exit 1; }
[[ -f "${core_source}/telegram_actions_mcp.py" ]] || { echo "Missing core MCP source" >&2; exit 1; }
[[ -f "${core_source}/tool_render.py" ]] || { echo "Missing core tool renderer" >&2; exit 1; }
[[ -f "${tenant_home}/.codex-bridge/auth.json" ]] || { echo "Missing tenant Codex bridge auth" >&2; exit 1; }
id "$tenant_user" >/dev/null
install -d -o root -g root -m 0755 "$destination" "$destination/personas"
install -o root -g root -m 0755 "${source_dir}/codex_ask_watcher.py" "$destination/codex_ask_watcher.py"
install -o root -g root -m 0644 "${source_dir}/app_server.py" "$destination/app_server.py"
install -o root -g root -m 0644 "${core_source}/telegram_actions_mcp.py" "$destination/telegram_actions_mcp.py"
install -o root -g root -m 0644 "${core_source}/tool_render.py" "$destination/tool_render.py"
for source_file in "${source_dir}"/personas/default*.md.example; do
    install -o root -g root -m 0644 "$source_file" "$destination/personas/$(basename "$source_file")"
done
install -d -o "$tenant_user" -g "$tenant_group" -m 0700 "$codex_home"
if [[ ! -e "${codex_home}/config.toml" ]]; then
    cat > "${codex_home}/config.toml" <<'TOML'
model = "gpt-6-luna"
model_reasoning_effort = "low"

[mcp_servers.telegram_actions]
command = "/opt/telegram-ai/relay/.venv/bin/python"
args = ["/opt/telegram-ai/codex-ask/telegram_actions_mcp.py"]
startup_timeout_sec = 20.0
tool_timeout_sec = 700.0
TOML
    chown "$tenant_user:$tenant_group" "${codex_home}/config.toml"
    chmod 0600 "${codex_home}/config.toml"
fi
if [[ ! -e "${codex_home}/auth.json" && ! -L "${codex_home}/auth.json" ]]; then
    ln -s ../.codex-bridge/auth.json "${codex_home}/auth.json"
    chown -h "$tenant_user:$tenant_group" "${codex_home}/auth.json"
elif [[ ! -L "${codex_home}/auth.json" || $(readlink "${codex_home}/auth.json") != ../.codex-bridge/auth.json ]]; then
    echo "Existing auth.json is not the tenant bridge login link" >&2
    exit 1
fi
if [[ ! -e $env_file ]]; then
    install -d -o "$tenant_user" -g "$tenant_group" -m 0700 "${tenant_home}/.private"
    sed -e "s/^JARVIS_WATCHER_INSTANCES=.*/JARVIS_WATCHER_INSTANCES=${instance}/" \
        -e "s@TENANT_ID@${tenant_id}@g" -e "s@TENANT_USER@${tenant_user}@g" \
        "${source_dir}/codex-ask.env.example" > "$env_file"
    chown "$tenant_user:$tenant_group" "$env_file"
    chmod 0600 "$env_file"
fi
echo "Staged worker in $destination and environment template in $env_file"
echo "Fill in the instance token and owner settings, then review the unit and role drop-in."
echo "Install the unit: install -o root -g root -m 0644 ${source_dir}/codex-jarvis@.service /etc/systemd/system/"
echo "Install the role drop-in under /etc/systemd/system/codex-jarvis@${tenant_id}.service.d/"
echo "No unit was enabled or started."
