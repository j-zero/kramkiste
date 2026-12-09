#!/usr/bin/env bash
# Test, push and deploy in one go. Nothing is pushed or deployed when a test fails.
# Settings come from .deploy.env (not in git):
#   DEPLOY_HOST=user@server            ssh target
#   DEPLOY_DIR=docker/kramkiste        folder on the server (contains src/ and data/)
#   DEPLOY_URL=http://127.0.0.1:8200   where the server answers /health
#   PUBLIC_REPO=public-repo            optional: folder with the public mirror
set -euo pipefail
cd "$(dirname "$0")/.."
[ -f .deploy.env ] && . ./.deploy.env
: "${DEPLOY_HOST:?set DEPLOY_HOST in .deploy.env}" "${DEPLOY_DIR:=docker/kramkiste}" "${DEPLOY_URL:=http://127.0.0.1:8200}"
PYTHON="${PYTHON:-python3}"

[ -z "$(git status --porcelain)" ] || { echo "Uncommitted changes, commit first." >&2; exit 1; }
"$PYTHON" tools/check_locales.py
"$PYTHON" -m pytest -q
git push -q origin HEAD
VERSION=$(git rev-parse --short HEAD)

if [ -n "${PUBLIC_REPO:-}" ] && [ -d "$PUBLIC_REPO/.git" ]; then
  git archive --format=tar HEAD | tar -x --exclude=.gitignore --exclude=pytest.ini -C "$PUBLIC_REPO"
  ( cd "$PUBLIC_REPO" && git add -A && { git diff --cached --quiet || git commit -q -m "$(git -C .. log -1 --format=%s)"; } && git push -q origin HEAD )
fi

git archive --format=tar HEAD | ssh -o BatchMode=yes "$DEPLOY_HOST" "set -e; cd $DEPLOY_DIR/src; tar -x; echo $VERSION > app/VERSION
  podman build -q -t localhost/kramkiste:latest -f Containerfile . >/dev/null
  systemctl --user restart kramkiste.service
  for i in 1 2 3 4 5 6 7 8 9 10; do sleep 1; curl -fs $DEPLOY_URL/health >/dev/null && break; done
  curl -fs $DEPLOY_URL/health; echo; curl -fs $DEPLOY_URL/instance.json; echo"
echo "deployed $VERSION"
