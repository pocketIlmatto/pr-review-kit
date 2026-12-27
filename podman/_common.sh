#!/bin/bash
# Shared helpers for the rootless Podman scripts (sourced, not run directly).

IMAGE="${PRKIT_IMAGE:-localhost/pr-review-kit:latest}"
AGY_VOL="${PRKIT_AGY_VOLUME:-prkit-agy-home}"
DATA_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/pr-review-kit"
SYSTEMD_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
PODMAN="${PRKIT_PODMAN:-podman}"

PODMAN_HARDEN=(
  --cap-drop=ALL
  --security-opt=no-new-privileges:true
  --read-only
  --tmpfs /tmp:rw,nosuid,nodev
)

require_podman() {
  if ! command -v "$PODMAN" >/dev/null 2>&1; then
    echo "podman is not installed (or not on PATH)." >&2
    exit 1
  fi
}

selinux_ro() {
  if command -v getenforce >/dev/null 2>&1 && [ "$(getenforce 2>/dev/null || true)" = "Enforcing" ]; then
    echo "ro,Z"
  else
    echo "ro"
  fi
}

slug_for() { echo "${1/\//-}"; }
runner_vol() { echo "prkit-runner-$(slug_for "$1")"; }
container_name() { echo "prkit-runner-$(slug_for "$1")"; }
unit_name() { echo "prkit-runner-$(slug_for "$1").service"; }
state_dir() { echo "$DATA_DIR/runners/$(slug_for "$1")"; }

has_systemd_user() {
  command -v systemctl >/dev/null 2>&1 && systemctl --user show-environment >/dev/null 2>&1
}

write_systemd_unit() {
  local repo="$1"
  local sdir; sdir="$(state_dir "$repo")"
  local name; name="$(container_name "$repo")"
  local vol; vol="$(runner_vol "$repo")"
  local unit; unit="$(unit_name "$repo")"
  local ro; ro="$(selinux_ro)"
  local podman_bin; podman_bin="$(command -v "$PODMAN")"

  mkdir -p "$SYSTEMD_DIR"
  cat > "$SYSTEMD_DIR/$unit" <<EOF
[Unit]
Description=pr-review-kit Gemini PR reviewer for $repo
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
Restart=always
RestartSec=10
ExecStartPre=-$podman_bin rm -f $name
ExecStart=$podman_bin run --rm --name $name --cap-drop=ALL --security-opt=no-new-privileges:true --read-only --tmpfs /tmp:rw,nosuid,nodev --env-file "$sdir/runner.env" -v "$AGY_VOL:/home/reviewer" -v "$vol:/runner" -v "$sdir/hook.sh:/hooks/job-started.sh:$ro" "$IMAGE"
ExecStop=-$podman_bin stop -t 15 $name

[Install]
WantedBy=default.target
EOF
}

start_runner() {
  local repo="$1"
  local sdir; sdir="$(state_dir "$repo")"
  local name; name="$(container_name "$repo")"
  local vol; vol="$(runner_vol "$repo")"
  local unit; unit="$(unit_name "$repo")"
  local ro; ro="$(selinux_ro)"

  if has_systemd_user; then
    write_systemd_unit "$repo"
    systemctl --user daemon-reload
    systemctl --user enable "$unit" >/dev/null
    systemctl --user restart "$unit"
  else
    "$PODMAN" rm -f "$name" >/dev/null 2>&1 || true
    "$PODMAN" run -d --restart=unless-stopped --name "$name" \
      "${PODMAN_HARDEN[@]}" \
      --env-file "$sdir/runner.env" \
      -v "$AGY_VOL:/home/reviewer" \
      -v "$vol:/runner" \
      -v "$sdir/hook.sh:/hooks/job-started.sh:$ro" \
      "$IMAGE" >/dev/null
  fi
}

stop_runner() {
  local repo="$1"
  local name; name="$(container_name "$repo")"
  local unit; unit="$(unit_name "$repo")"

  if has_systemd_user && [ -f "$SYSTEMD_DIR/$unit" ]; then
    systemctl --user disable --now "$unit" >/dev/null 2>&1 || true
  fi
  "$PODMAN" stop -t 15 "$name" >/dev/null 2>&1 || true
  "$PODMAN" rm -f "$name" >/dev/null 2>&1 || true
}
