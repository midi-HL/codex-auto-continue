#!/usr/bin/env bash
set -euo pipefail
umask 077

source_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
python="$(command -v python3 || true)"
if [[ -z "$python" ]]; then
  printf '%s\n' 'python3 is required.' >&2
  exit 1
fi
if ! "$python" -c 'import sys; raise SystemExit(sys.version_info < (3, 11))'; then
  printf '%s\n' 'Python 3.11 or newer is required.' >&2
  exit 1
fi

data_home="${XDG_DATA_HOME:-$HOME/.local/share}"
base="$data_home/codex-auto-continue"
versions="$base/versions"
bin_dir="$HOME/.local/bin"
launcher="$bin_dir/codex-auto"
digest="$(cat "$source_dir/guard.py" "$source_dir/history.py" "$source_dir/requirements.txt" | sha256sum | cut -c1-16)"
release="$versions/$digest"
mkdir -p "$versions" "$bin_dir"

if [[ -e "$release" ]]; then
  for name in guard.py history.py requirements.txt; do
    if ! cmp -s "$source_dir/$name" "$release/$name"; then
      printf 'Refusing to replace mismatched version directory %s\n' "$release" >&2
      exit 1
    fi
  done
  if [[ ! -x "$release/venv/bin/python" ]] || ! "$release/venv/bin/python" -c 'import websockets'; then
    printf 'Existing version directory is incomplete: %s\n' "$release" >&2
    exit 1
  fi
else
  temporary="$(mktemp -d "$base/.install-$digest.XXXXXXXX")"
  cleanup() { [[ -z "${temporary:-}" ]] || rm -rf -- "$temporary"; }
  trap cleanup EXIT
  cp "$source_dir/guard.py" "$source_dir/history.py" "$source_dir/requirements.txt" "$temporary/"
  "$python" -m venv "$temporary/venv"
  if ! "$temporary/venv/bin/python" -m pip install --disable-pip-version-check --retries 0 --timeout 8 --requirement "$temporary/requirements.txt"; then
    package="${CODEX_AUTO_WEBSOCKETS_SOURCE:-}"
    if [[ -z "$package" ]]; then
      version_file="$(find "$data_home/codex-auto" -type f -path '*/websockets/version.py' -print -quit 2>/dev/null || true)"
      [[ -z "$version_file" ]] || package="${version_file%/version.py}"
    fi
    if [[ -z "$package" || ! -f "$package/version.py" ]]; then
      printf '%s\n' 'Install websockets>=14,<17 or make a verified local copy available.' >&2
      exit 1
    fi
    version="$("$temporary/venv/bin/python" - "$package/version.py" <<'PYVERSION'
import re
import sys

text = open(sys.argv[1], encoding="utf-8").read()
for pattern in (
    r"^\s*tag\s*=\s*version\s*=\s*commit\s*=\s*[\"']([0-9][0-9.]*)[\"']",
    r"^\s*__version__\s*=\s*[\"']([0-9][0-9.]*)[\"']",
):
    match = re.search(pattern, text, re.MULTILINE)
    if match:
        print(match.group(1))
        break
PYVERSION
)"
    if [[ ! "$version" =~ ^(14|15|16)\.[0-9]+(\.[0-9]+)?$ ]]; then
      printf 'Unsupported local websockets version: %s\n' "${version:-unknown}" >&2
      exit 1
    fi
    site_packages="$("$temporary/venv/bin/python" -c 'import site; print(site.getsitepackages()[0])')"
    mkdir -p "$site_packages"
    cp -a -- "$package" "$site_packages/websockets"
    printf 'Reused local websockets %s\n' "$version"
  fi
  "$temporary/venv/bin/python" -c 'import websockets; v=tuple(int(x) for x in websockets.__version__.split(".")[:2]); assert (14, 0) <= v < (17, 0), websockets.__version__'
  mv -- "$temporary" "$release"
  temporary=""
  trap - EXIT
fi

temporary_launcher="$(mktemp "$bin_dir/.codex-auto.XXXXXXXX")"
cat >"$temporary_launcher" <<EOF
#!/usr/bin/env bash
set -euo pipefail
release="\${XDG_DATA_HOME:-\$HOME/.local/share}/codex-auto-continue/versions/$digest"
if [[ -z "\${CODEX_BIN:-}" ]]; then
  CODEX_BIN="\$(command -v codex || true)"
fi
if [[ -z "\$CODEX_BIN" || ! -x "\$CODEX_BIN" ]]; then
  printf '%s\\n' 'Set CODEX_BIN to an executable Codex CLI.' >&2
  exit 1
fi
CODEX_HOME="\${CODEX_HOME:-\$HOME/.codex-xingchi}"
if [[ ! -f "\$CODEX_HOME/config.toml" ]]; then
  printf '%s\\n' 'Set CODEX_HOME to an existing Codex home with config.toml.' >&2
  exit 1
fi
export CODEX_BIN CODEX_HOME
exec "\$release/venv/bin/python" -E -s "\$release/guard.py" "\$@"
EOF
chmod 755 "$temporary_launcher"

if [[ -L "$launcher" || ( -e "$launcher" && ! -f "$launcher" ) ]]; then
  printf 'Refusing to replace a non-regular launcher path: %s\n' "$launcher" >&2
  rm -f -- "$temporary_launcher"
  exit 1
fi
if [[ -f "$launcher" ]] && ! cmp -s "$temporary_launcher" "$launcher"; then
  backup="$base/backups/codex-auto.$(date -u +%Y%m%dT%H%M%S%N)"
  mkdir -p "$(dirname -- "$backup")"
  cp -p -- "$launcher" "$backup"
fi
mv -f -- "$temporary_launcher" "$launcher"
printf 'Installed code version %s\n' "$digest"
printf 'Launcher: %s\n' "$launcher"
