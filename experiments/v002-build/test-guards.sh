#!/usr/bin/env bash
# Offline test: build.sh, verify.sh and smoke.sh must refuse pre-existing or
# symlinked work, result and checkout paths before touching anything, and must
# leave tracked and untracked sentinel files exactly as they were.
# Usage: test-guards.sh   (creates and removes its own temporary directory)
set -euo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
T=$(mktemp -d)
ERR=$(mktemp) # outside $T so the snapshot is not disturbed
trap 'rm -rf "$T" "$ERR"' EXIT
fail=0

# A user checkout at WORK/dapr with a tracked change and an untracked file.
user="$T/user-work"
mkdir -p "$user/dapr"
git -C "$user/dapr" init --quiet
echo original >"$user/dapr/tracked.txt"
git -C "$user/dapr" add tracked.txt
git -C "$user/dapr" -c user.name=t -c user.email=t@example.invalid commit --quiet -m sentinel
echo modified >"$user/dapr/tracked.txt"
echo untracked >"$user/dapr/untracked.txt"
echo out >"$user/sentinel.txt"

snapshot() { (cd "$T" && find . -path ./snap -prune -o -print0 | sort -z | xargs -0 ls -ld 2>/dev/null; \
  find . -type f -not -path './snap*' -print0 | sort -z | xargs -0 shasum) | sed 's/^[^ ]* *[0-9]* //'; }

expect_refusal() { # description command...
  local desc=$1 rc=0
  shift
  "$@" >/dev/null 2>"$ERR" || rc=$?
  if [[ $rc -eq 2 ]] && grep -q '^refuse:' "$ERR"; then
    echo "ok   $desc"
  else
    echo "FAIL $desc (exit $rc: $(head -1 "$ERR"))"
    fail=1
  fi
}

ln -s "$user" "$T/link-to-user"
ln -s "$T/missing" "$T/dangling"
mkdir "$T/real-parent"
ln -s "$T/real-parent" "$T/link-parent"
# A directory that looks owned, for the verify and smoke result checks.
owned="$T/owned"
mkdir "$owned"
: >"$owned/.v002-build-owned"
mkdir "$T/existing-results"
echo keep >"$T/existing-results/sentinel.txt"
ln -s "$T/existing-results" "$T/link-results"
mkdir "$T/fake-owned"
ln -s "$T/user-work/sentinel.txt" "$T/fake-owned/.v002-build-owned"

before=$(snapshot)

expect_refusal "build: existing work dir with checkout" "$HERE/build.sh" "$user"
expect_refusal "build: symlink to existing dir" "$HERE/build.sh" "$T/link-to-user"
expect_refusal "build: dangling symlink" "$HERE/build.sh" "$T/dangling"
expect_refusal "build: parent is a symlink" "$HERE/build.sh" "$T/link-parent/new"
expect_refusal "build: missing parent" "$HERE/build.sh" "$T/no-such-parent/new"
for script in verify smoke; do
  expect_refusal "$script: work dir not created by build.sh" "$HERE/$script.sh" "$user" "$T/new-$script"
  expect_refusal "$script: symlinked work dir" "$HERE/$script.sh" "$T/link-to-user" "$T/new-$script"
  expect_refusal "$script: symlinked ownership marker" "$HERE/$script.sh" "$T/fake-owned" "$T/new-$script"
  expect_refusal "$script: existing results dir" "$HERE/$script.sh" "$owned" "$T/existing-results"
  expect_refusal "$script: symlinked results dir" "$HERE/$script.sh" "$owned" "$T/link-results"
  expect_refusal "$script: dangling results symlink" "$HERE/$script.sh" "$owned" "$T/dangling"
  expect_refusal "$script: results is an existing file" "$HERE/$script.sh" "$owned" "$user/sentinel.txt"
done

after=$(snapshot)
if [[ "$before" == "$after" ]]; then
  echo "ok   all paths, tracked and untracked sentinels unchanged"
else
  echo "FAIL filesystem changed:"
  diff <(echo "$before") <(echo "$after") || true
  fail=1
fi
if [[ $(git -C "$user/dapr" status --porcelain) == $' M tracked.txt\n?? untracked.txt' ]]; then
  echo "ok   user checkout status unchanged"
else
  echo "FAIL user checkout status: $(git -C "$user/dapr" status --porcelain)"
  fail=1
fi
exit $fail
