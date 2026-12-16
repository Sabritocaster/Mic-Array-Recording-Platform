#!/bin/bash
# Starts the Vehicle Sound Recorder. The first start installs the Python packages (needs internet).
cd "$(dirname "$0")" || exit 1
SUPPORT="$HOME/Library/Application Support/VehicleSoundRecorder"
VENV="$SUPPORT/venv"

stop() { echo; echo "$1"; echo; read -r -p "Press Enter to close."; exit 1; }

PY=""
for v in 3.13 3.12 3.11 3.14; do
  for p in "/Library/Frameworks/Python.framework/Versions/$v/bin/python3" "/opt/homebrew/bin/python$v" \
           "/usr/local/bin/python$v" "$(command -v "python$v")"; do
    if [ -n "$p" ] && [ -x "$p" ] && "$p" -c "import venv, ensurepip" 2>/dev/null; then PY="$p"; break 2; fi
  done
done

# Reinstall when the packages or the Python version change, or when the last install did not finish.
WANT="$(cat requirements.txt; echo "$PY")"
if [ ! -x "$VENV/bin/python" ] || [ "$(cat "$VENV/installed.txt" 2>/dev/null)" != "$WANT" ]; then
  [ -n "$PY" ] || stop "Python 3.11 to 3.14 is needed. Install it from https://www.python.org/downloads/macos/ and start again."
  echo "Installing packages (first start only, about 250 MB) ..."
  mkdir -p "$SUPPORT"
  "$PY" -m venv --clear "$VENV" || stop "The Python environment could not be created."
  "$VENV/bin/python" -m pip install --disable-pip-version-check --only-binary :all: -r requirements.txt \
    || stop "Installation failed. Check the internet connection and start again."
  printf '%s\n' "$WANT" > "$VENV/installed.txt"
fi

caffeinate -dim -w $$ &          # no sleep while the program is open
exec "$VENV/bin/python" -m recorder_app "$@"
