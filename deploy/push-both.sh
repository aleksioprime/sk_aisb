#!/usr/bin/env bash
# Обновить общий код из локальной main. Закрытая история не попадает в публичную.
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
[[ $(git branch --show-current) == main && -z $(git status --porcelain) ]] || {
    echo 'Нужна чистая рабочая ветка main.' >&2
    exit 1
}
git fetch origin main
git fetch nartem main
git merge-base --is-ancestor origin/main HEAD || {
    echo 'Сначала объедините изменения из origin/main.' >&2
    exit 1
}
if [[ -n $(git rev-list --max-parents=0 HEAD --not origin/main) ]]; then
    echo 'В локальной ветке есть закрытая история. Отправка остановлена.' >&2
    exit 1
fi
if git ls-files .github/workflows | grep -q .; then
    echo 'Публикация Actions в открытой ветке запрещена.' >&2
    exit 1
fi
target=$(git rev-parse HEAD)
work=$(mktemp -d)
git worktree add --detach "$work" nartem/main
trap 'git worktree remove --force "$work"' EXIT
message='Обновлён общий код УМКИ из публичной ветки'
git -C "$work" merge --no-edit -m "$message" "$target"
git -C "$work" push nartem HEAD:main
git push origin "$target":main
