#!/usr/bin/env bash
# build_docs.sh - bring every generated and built file of the documentation up to date.
#
# Usage:  tools/build_docs.sh [--all] [--check]
#
#   --all        render every diagram and build every PDF again
#   --check      change nothing: list what is outdated (exit code 1)
#   -h, --help   this text
#
# Steps:
#   1  tools/gen_docs.py writes docs/api.md and docs/img/uml_*.mmd from the
#      code, tools/gen_lanes.py writes docs/img/lanes_*.svg.
#   2  Every diagram source in docs/img (.mmd, .svg) that changed since its
#      PNG was rendered is rendered again; docs/img/sources.sha256 records
#      the SHA-256 of every rendered source.
#   3  Every PDF whose Markdown or images changed is built again; the
#      SHA-256 of its sources goes into the subject field of the PDF.
#   4  tools/docs_state.py lists what is still outdated or missing.
#
# What is current is not touched, so a second run changes no file.
# tests/test_docs_current.py (gate "tests") fails while a generated file,
# a PNG or a PDF does not belong to the committed sources, so outdated
# documentation cannot be released.
#
# Needs python3 with the package installed (the development venv), pandoc,
# xelatex, mmdc and rsvg-convert:
#   sudo apt install pandoc texlive-xetex texlive-latex-extra fonts-dejavu librsvg2-bin
#   sudo npm install -g @mermaid-js/mermaid-cli
# (sudo because apt and a global npm installation write to system directories).
# BUILD_DOCS_MMDC_ARGS holds further arguments for mmdc, e.g. "-p FILE" with
# a puppeteer configuration.
# Runs as a normal user; writes only below docs/.
# Exit code: 0 everything current, 1 something is still outdated, 2 wrong
# usage or missing tool.
set -euo pipefail
cd "$(dirname "$0")/.."
if [[ ! -f tools/output.sh ]]; then
    echo "build_docs.sh: tools/output.sh is missing - copy tools/output.sh of the dev-conventions bundle" >&2
    exit 2
fi
# shellcheck source=tools/output.sh disable=SC1091  # path chosen at run time
source tools/output.sh

ALL=false
CHECK=false
while (($#)); do
    case "$1" in
        --all) ALL=true ;;
        --check) CHECK=true ;;
        -h|--help) sed -n '2,/^set -euo/p' "$0" | sed '$d; s/^# \{0,1\}//'; exit 0 ;;
        *) echo "build_docs.sh: unknown argument $1" >&2; exit 2 ;;
    esac
    shift
done

if [[ -z "${VIRTUAL_ENV:-}" && -f .venv/bin/activate ]]; then
    # shellcheck disable=SC1091  # path chosen at run time
    source .venv/bin/activate
    detail "venv: .venv (activated for this build)"
fi
export PYTHONPATH="src:tools${PYTHONPATH:+:$PYTHONPATH}"
export PYTHONDONTWRITEBYTECODE=1

state() { python3 tools/docs_state.py "$@"; }

if $CHECK; then
    title "Documentation · check"
    if state check; then exit 0; fi
    exit 1
fi

for tool in pandoc xelatex mmdc rsvg-convert; do
    command -v "$tool" >/dev/null || {
        echo "build_docs.sh: missing $tool - see the header of this script for the apt and npm lines" >&2
        exit 2
    }
done
read -r -a MMDC_ARGS <<< "${BUILD_DOCS_MMDC_ARGS:-}"
STARTED=$SECONDS

title "Documentation · build"

stage "[1/4] generate" "tools/gen_docs.py, tools/gen_lanes.py"
python3 tools/gen_docs.py
python3 tools/gen_lanes.py
pass "API reference, class diagrams, lanes" "$((SECONDS - STARTED)) s"

stage "[2/4] images" "mmdc, rsvg-convert"
if $ALL; then
    mapfile -t sources < <(find docs/img -maxdepth 1 \( -name '*.mmd' -o -name '*.svg' \) | sort)
else
    mapfile -t sources < <(state stale)
fi
count=0
for source in "${sources[@]}"; do
    [[ -n "$source" ]] || continue
    count=$((count + 1))
    info "image $count/${#sources[@]}  $source"
    case "$source" in
        *.mmd) mmdc -q "${MMDC_ARGS[@]}" -i "$source" -o "${source%.mmd}.png" -s 2 -b white ;;
        *.svg) rsvg-convert -z 2 "$source" -o "${source%.svg}.png" ;;
    esac
done
state record
if ((count)); then pass "$count image(s) rendered" "docs/img/sources.sha256"; else skip "images" "all current"; fi

stage "[3/4] pdf" "pandoc, xelatex"
if $ALL; then documents=(handbook developer ci-guide eta); else mapfile -t documents < <(state stale-pdf); fi
count=0
for name in "${documents[@]}"; do
    [[ -n "$name" ]] || continue
    count=$((count + 1))
    began=$SECONDS
    info "document $count/${#documents[@]}  docs/$name.pdf"
    inputs=("$name.md")
    [[ "$name" == developer ]] && inputs+=(api.md)
    style=(--highlight-style=tango)
    [[ "$name" == ci-guide ]] && style=()          # built with pandoc's default colours since 1.14.0
    stamp="$(state stamp "$name")"
    (cd docs && pandoc "${inputs[@]}" -o "$name.pdf" --pdf-engine=xelatex "${style[@]}" \
        --resource-path=. -V subject="$stamp")
    detail "done: docs/$name.pdf, $((SECONDS - began)) s"
done
if ((count)); then pass "$count PDF(s) built" "source hash in the subject field"; else skip "pdf" "all current"; fi

stage "[4/4] check" "tools/docs_state.py"
code=0
state check || code=1

title "Result"
if ((code)); then
    printf '  %sFAILED%s  the lines above name what no document describes yet - add it, then run this script again\n' "$R$B" "$X"
    exit 1
fi
printf '  %sDONE%s  documentation is current, %s s - commit the changed files below docs/\n' "$G$B" "$X" "$((SECONDS - STARTED))"
