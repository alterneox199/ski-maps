#!/usr/bin/env bash
# Commit and push the two status files if the update script changed them.
set -u
git add nakiska/status.json norquay/status.json
if git diff --cached --quiet; then
  echo "Nothing new."
  exit 0
fi
git -c user.name="ski-status-bot" -c user.email="41898282+github-actions[bot]@users.noreply.github.com" \
  commit -m "Update ski status"
for i in 1 2 3; do
  git push && exit 0
  git pull --rebase -X theirs origin main || git rebase --abort
done
exit 1
