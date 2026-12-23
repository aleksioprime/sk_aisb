#!/usr/bin/env bash
# Общий код публикуется из main. История закрытой ветки остаётся в nartem.
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
fail() { echo "$*" >&2; exit 1; }
mode=${1:---push}
case "$mode" in
    --sync|--push) [[ $# -le 1 ]] || fail 'Лишние аргументы.' ;;
    --import) [[ $# -eq 2 ]] || fail 'Укажите проверенный полный SHA nartem/main.' ;;
    *) fail 'Использование: push-both.sh [--sync | --import SHA | --push]' ;;
esac
[[ $(git branch --show-current) == main && -z $(git status --porcelain) ]] ||
    fail 'Нужна чистая рабочая ветка main.'
git fetch origin refs/heads/main:refs/remotes/origin/main
git fetch nartem refs/heads/main:refs/remotes/nartem/main
public=$(git rev-parse origin/main)
private=$(git rev-parse nartem/main)
[[ -z $(git ls-tree --name-only "$public" -- AGENTS.md) ]] ||
    fail 'В origin/main появился AGENTS.md. Проверьте локальные инструкции перед обновлением.'
if git merge-base --is-ancestor HEAD "$public" && [[ $(git rev-parse HEAD) != "$public" ]]; then
    git merge --ff-only "$public"
fi
target=$(git rev-parse HEAD)
git merge-base --is-ancestor "$public" "$target" ||
    fail 'Локальная main разошлась с origin/main. Объедините изменения и повторите проверку.'
[[ -z $(git rev-list --max-parents=0 "$target" --not "$public") ]] ||
    fail 'В локальной ветке есть посторонняя история.'
[[ -z $(git ls-files .github/workflows MONITORING.md) &&
   -z $(git rev-list --full-history --max-count=1 "$target" --not "$public" -- .github/workflows MONITORING.md) ]] ||
    fail 'Закрытые файлы публикации попали в общую историю.'
[[ -z $(git rev-list --full-history --max-count=1 "$target" --not "$private" -- ':(icase)AGENTS.md') ]] ||
    fail 'Локальные инструкции попали в историю. Отправка остановлена.'

# Сравниваем с результатом пробного слияния, чтобы учесть и свои новые коммиты.
if ! merged=$(git merge-tree --write-tree "$private" "$target"); then
    echo "$merged" >&2
    fail 'Конфликт при пробном слиянии. Ничего не отправлено.'
fi
# В этих файлах у репозиториев намеренно разные конфигурация и документация.
common=(. ':(exclude).github' ':(exclude)MONITORING.md' ':(exclude)LICENSE'
        ':(exclude)README.md' ':(exclude)web/docker-compose.prod.yaml' ':(exclude,icase)AGENTS.md')
if [[ $mode == --import ]]; then
    [[ $2 == "$private" ]] || fail 'nartem/main изменилась. Проверьте разницу заново.'
    git diff --quiet "$target" "$merged" -- "${common[@]}" && fail 'Общий код уже синхронизирован.'
    git diff --binary --no-ext-diff --no-textconv --no-renames "$target" "$merged" -- "${common[@]}" |
        git apply --index
    echo 'Изменения подготовлены локально. Проверьте git diff --cached, выполните тесты и сделайте коммит.'
    exit 0
fi
if ! git diff --quiet "$target" "$merged" -- "${common[@]}"; then
    git diff --stat "$target" "$merged" -- "${common[@]}"
    echo "Проверьте изменения общего кода: git diff $target $merged" >&2
    fail "После проверки для локального переноса выполните $0 --import $private. Ничего не отправлено."
fi
echo "Общий код согласован. origin/main=$public nartem/main=$private"
[[ $mode == --push ]] || exit 0

work=$(mktemp -d)
git worktree add --detach "$work" "$private"
trap 'git worktree remove --force "$work"' EXIT
message='Обновлён общий код УМКИ из публичной ветки'
git -C "$work" merge --no-edit -m "$message" "$target"
[[ $(git -C "$work" rev-parse HEAD^{tree}) == "$merged" ]] || fail 'Результат слияния изменился.'
for remote in origin nartem; do
    expected=$public
    [[ $remote != nartem ]] || expected=$private
    [[ $(git ls-remote --exit-code "$remote" refs/heads/main | cut -f1) == "$expected" ]] ||
        fail "$remote/main изменилась. Повторите синхронизацию."
done
git -C "$work" push nartem HEAD:main
git push origin "$target":main ||
    fail 'Закрытая ветка обновлена. Проверьте origin/main и повторите отправку без force.'
