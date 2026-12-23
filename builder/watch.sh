#!/bin/bash
# Daily job: look for new official files and put them in a pull request.
# Runs in .github/workflows/watch.yml; needs git, gh and python3.
set -euo pipefail

base=main
branch=update-masters
work="${RUNNER_TEMP:-$(mktemp -d)}/watch"
alert_title='Master watcher: a page needs attention'
manual_title='New master files are ready for review'

cd "$(git rev-parse --show-toplevel)"
rm -rf "$work"
mkdir -p "$work/before"

# Continue an open pull request, so that changes made in it by hand survive.
git fetch -q origin
pr=$(gh pr list --head "$branch" --base "$base" --state open --json number --jq '.[0].number // empty')
if [ -n "$pr" ]; then
  git checkout -q -B "$branch" "origin/$branch"
  git merge -q --no-edit "origin/$base"
else
  git checkout -q -B "$branch" "origin/$base"
fi
git archive "origin/$base" DATA | tar -x -C "$work/before"

(cd builder && python3 -m ssk.watch --alerts "$work/alerts.md")

# Create an issue, or update the open one with the same title.
issue() {
  local number
  number=$(gh issue list --state open --json number,title --jq "[.[] | select(.title == \"$1\")][0].number // empty")
  if [ -n "$number" ]; then
    gh issue edit "$number" --body-file "$2"
  else
    gh issue create --title "$1" --body-file "$2"
  fi
}

if [ -s "$work/alerts.md" ]; then
  issue "$alert_title" "$work/alerts.md"
fi

git add DATA package.json
if git diff --cached --quiet; then
  echo 'No new files.'
  exit 0
fi

title="Update masters ($(TZ=Asia/Tokyo date +%Y-%m-%d))"
failed=
(cd builder && python3 -m ssk.report "$work/before/DATA" ../DATA --out "$work/report.md" --full "$work/full.md") || failed=1
if [ ! -s "$work/report.md" ]; then
  echo 'The report could not be written.' >&2
  exit 1
fi
if [ -n "$failed" ]; then
  title="$title: checks failed"
fi

git add builder/counts.json
git commit -q -m "$title"
if [ -n "$pr" ]; then
  git push -q origin "$branch"
  gh pr edit "$pr" --title "$title" --body-file "$work/report.md"
else
  git push -q --force origin "$branch"  # left over from an earlier, closed pull request
  if ! gh pr create --base "$base" --head "$branch" --title "$title" --body-file "$work/report.md"; then
    # The repository setting "Allow GitHub Actions to create and approve pull requests" is off.
    { echo "Open the pull request here: $(gh repo view --json url --jq .url)/compare/$base...$branch?expand=1"
      echo; cat "$work/report.md"; } > "$work/issue.md"
    issue "$manual_title" "$work/issue.md"
  fi
fi

# A push by GitHub Actions does not start other workflows by itself.
gh workflow run check.yml --ref "$branch"
