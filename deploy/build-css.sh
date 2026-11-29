#!/bin/zsh
# Rebuild watson/web/static/app.css from watson/web/tailwind.css.
# Needs the Tailwind standalone CLI (`brew install tailwindcss`); no Node.
# Run after changing templates or tailwind.css, then bump ?v= in base.html.
set -euo pipefail
WEB=${0:A:h:h}/watson/web
tailwindcss -i "$WEB/tailwind.css" -o "$WEB/static/app.css" --minify
