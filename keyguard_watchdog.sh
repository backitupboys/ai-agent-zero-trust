#!/usr/bin/env bash
#
# keyguard_watchdog.sh
# ---------------------------------------------------------------
# Detects when an AI agent (or anything else) has overwritten the
# API key in its own config, restores the known-good value, and
# logs the event. Born from an incident where a self-hosted agent
# "helpfully" rewrote its own credentials on every boot.
#
# Zero-trust principle: the agent's user must NOT be able to write
# to REFERENCE_KEY_FILE. Keep it root-owned, chmod 600.
#
# This is a sanitized reference implementation. Read every line
# and adapt paths/patterns to your stack before use.
# ---------------------------------------------------------------
set -euo pipefail

# ----- CONFIGURE THESE ------------------------------------------
AGENT_CONFIG="/opt/agent/config/agent.env"       # file the agent keeps stomping
REFERENCE_KEY_FILE="/etc/keyguard/reference.key" # root-owned known-good key (chmod 600)
KEY_VARIABLE="API_KEY"                           # variable name inside the config
LOG_TAG="keyguard"
# Optional alert hook: any command that accepts a message as $1
# e.g. a script that hits your Telegram bot or ntfy topic. Leave
# empty to disable.
ALERT_CMD=""
# -----------------------------------------------------------------

log(){ logger -t "$LOG_TAG" "$1"; echo "$(date -Is) $1"; }

# Sanity checks — fail loudly, not silently
[[ -r "$REFERENCE_KEY_FILE" ]] || { log "ERROR: cannot read $REFERENCE_KEY_FILE"; exit 1; }
[[ -f "$AGENT_CONFIG"        ]] || { log "ERROR: agent config $AGENT_CONFIG not found"; exit 1; }

GOOD_KEY="$(<"$REFERENCE_KEY_FILE")"
CURRENT_KEY="$(grep -E "^${KEY_VARIABLE}=" "$AGENT_CONFIG" | head -n1 | cut -d'=' -f2- || true)"

if [[ "$CURRENT_KEY" == "$GOOD_KEY" ]]; then
    # All good. Say nothing, exit clean. Cron silence is golden.
    exit 0
fi

# --- Drift detected ----------------------------------------------
log "WARNING: ${KEY_VARIABLE} in ${AGENT_CONFIG} does not match reference. Restoring."

# Snapshot the bad state for forensics before we fix anything
BACKUP="/var/log/keyguard/$(date +%Y%m%d-%H%M%S).config.bak"
mkdir -p /var/log/keyguard
cp -p "$AGENT_CONFIG" "$BACKUP"
log "Forensic copy of drifted config saved to $BACKUP"

# Atomic restore: write to temp file, then move into place
TMP="$(mktemp "${AGENT_CONFIG}.XXXXXX")"
if grep -qE "^${KEY_VARIABLE}=" "$AGENT_CONFIG"; then
    sed "s|^${KEY_VARIABLE}=.*|${KEY_VARIABLE}=${GOOD_KEY}|" "$AGENT_CONFIG" > "$TMP"
else
    cat "$AGENT_CONFIG" > "$TMP"
    printf '%s=%s\n' "$KEY_VARIABLE" "$GOOD_KEY" >> "$TMP"
fi
chown --reference="$AGENT_CONFIG" "$TMP"
chmod --reference="$AGENT_CONFIG" "$TMP"
mv "$TMP" "$AGENT_CONFIG"

log "Restored known-good ${KEY_VARIABLE} in ${AGENT_CONFIG}."

# Alert if a hook is configured
if [[ -n "$ALERT_CMD" ]]; then
    "$ALERT_CMD" "keyguard: agent overwrote ${KEY_VARIABLE}; restored. Forensic copy: $BACKUP" || \
        log "WARNING: alert command failed"
fi

exit 0
