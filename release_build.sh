#!/usr/bin/env bash
# ============================================================================
# release_build.sh — one-command Dazzle release build
#
# Usage:
#   ./release_build.sh                                    # bump patch on current tag (v1.0.1 -> v1.0.2)
#   ./release_build.sh v1.0.2-alpha                        # use this exact tag
#   ./release_build.sh -p pre -m 0 -a 1 -r 1              # v1.0.1-pre.0-alpha.1
#
# What it does:
#   1. Validates the version string (semver + optional prerelease).
#   2. Updates the dev-default APP_VERSION in dazzle/constants.py
#      (CI stamps dazzle/_version.py from the tag, so this is belt &
#      suspenders — matches what an untagged source checkout reports).
#   3. Commits the constants change (if any), creates an annotated
#      tag, and PUSHES the tag (triggers the Actions build+release).
#
# Flags:
#   --platforms "windows,macos"   Only run CI for these platforms
#                                 (comma-separated; default = all).
#   --force                       Replace an existing tag (delete remote
#                                 + local tag, recreate, push).
#   --dry-run                     Print what would happen; no changes,
#                                 no commits, no push.
#   --skip-commit                 Don't commit the constants.py change
#                                 (stage nothing; assumes you'll commit
#                                 it yourself later or it's already
#                                 committed).
#   --message "msg"               Custom tag annotation message
#                                 (default: "Dazzle <version>").
#
# Exit codes: 0 = success; 1 = validation/git failure; 2 = usage error.
# ============================================================================
set -euo pipefail

VERSION=""
PLATFORMS=""
FORCE=0
DRYRUN=0
SKIP_COMMIT=0
TAG_MSG=""

usage() {
    grep '^#' "$0" | sed 's/^# \{0,2\}//'
    exit 2
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        -h|--help) usage ;;
        --platforms) PLATFORMS="${2:?--platforms needs a value}"; shift 2 ;;
        --force) FORCE=1; shift ;;
        --dry-run) DRYRUN=1; shift ;;
        --skip-commit) SKIP_COMMIT=1; shift ;;
        --message|-m) TAG_MSG="${2:?--message needs a value}"; shift 2 ;;
        -*) echo "unknown flag: $1" >&2; exit 2 ;;
        *) VERSION="$1"; shift ;;
    esac
done

# --- 1. determine / validate the version -------------------------------
if [[ -z "$VERSION" ]]; then
    # bump patch digit on the most recent tag, keep any prerelease suffix
    LAST_TAG="$(git tag -l 'v*' | sort -V | tail -1)"
    if [[ -z "$LAST_TAG" ]]; then
        echo "ERROR: no existing tags; pass a version explicitly:" \
             "./release_build.sh v1.0.0" >&2
        exit 1
    fi
    BASE="${LAST_TAG#v}"
    # strip any -prerelease to get just major.minor.patch
    CORE="${BASE%%-*}"
    IFS='.' read -r MAJ MIN PAT <<<"$CORE"
    PAT=$((PAT + 1))
    # keep the previous prerelease suffix, if there was one
    SUFFIX=""
    if [[ "$BASE" == *"-"* ]]; then
        SUFFIX="-${BASE#*-}"
    fi
    VERSION="v${MAJ}.${MIN}.${PAT}${SUFFIX}"
fi

if [[ ! "$VERSION" =~ ^v?[0-9]+\.[0-9]+\.[0-9]+(-[0-9A-Za-z.-]+)?$ ]]; then
    echo "ERROR: '$VERSION' is not a valid semver tag (vX.Y.Z[-suffix])." >&2
    exit 1
fi
[[ "$VERSION" == v* ]] || VERSION="v${VERSION}"
TAG_MSG="${TAG_MSG:-Dazzle ${VERSION#v}}"
PLAT_ARG=""
if [[ -n "$PLATFORMS" ]]; then
    PLAT_ARG="--platforms ${PLATFORMS}"
fi

echo "==> target tag:     ${VERSION}"
echo "    tag message:    ${TAG_MSG}"
echo "    platforms:      ${PLATFORMS:-all}"
echo "    force replace:  ${FORCE}"
echo "    dry run:        ${DRYRUN}"

# --- 2. update the dev-default APP_VERSION in constants.py --------------
CONST=dazzle/constants.py
if [[ ! -f "$CONST" ]]; then
    echo "ERROR: $CONST not found — run from the repo root." >&2
    exit 1
fi
NEW_LINE="    APP_VERSION = \"${VERSION#v}\"         # dev default: untagged source checkouts"
# replace the assignment inside the except ImportError: block only
if grep -q 'except ImportError:' "$CONST"; then
    if [[ $DRYRUN -eq 0 ]]; then
        python3 - "$CONST" "${VERSION#v}" <<'PYEOF'
import re, sys
path, ver = sys.argv[1], sys.argv[2]
src = open(path).read()
new, n = re.subn(
    r'(except ImportError:\n    APP_VERSION = ")[^"]*(")',
    r'\g<1>' + ver + r'\g<2>',
    src, count=1)
assert n == 1, "constants.py APP_VERSION fallback not found"
open(path, "w").write(new)
print(f"    constants.py APP_VERSION -> {ver}")
PYEOF
    else
        echo "    (dry-run: would update constants.py APP_VERSION -> ${VERSION#v})"
    fi
else
    echo "    WARNING: constants.py fallback structure not recognised;" \
         "skipping APP_VERSION update." >&2
fi

# --- 3. commit + tag + push ---------------------------------------------
if [[ $DRYRUN -eq 1 ]]; then
    echo "==> DRY RUN — would now:"
    [[ -n "$(git status --porcelain -- "$CONST" 2>/dev/null)" ]] && \
        echo "    git add dazzle/constants.py && git commit -m 'Bump dev version to ${VERSION}'"
    echo "    git tag -a ${VERSION} -m '${TAG_MSG}'"
    [[ $FORCE -eq 1 ]] && \
        echo "    (force: delete existing ${VERSION} remote+local first)"
    echo "    git push origin ${VERSION}"
    echo "    gh workflow run build-windows.yml --ref ${VERSION} ${PLAT_ARG} (platform filter)"
    exit 0
fi

if [[ -n "$(git status --porcelain -- "$CONST" 2>/dev/null)" ]]; then
    if [[ $SKIP_COMMIT -eq 1 ]]; then
        echo "    NOTE: constants.py modified but --skip-commit set; not committing."
    else
        git add "$CONST"
        git commit -m "Bump dev version to ${VERSION#v}"
        echo "    committed constants.py bump"
    fi
fi

# tag push triggers CI, so the tag itself must exist first
if [[ $FORCE -eq 1 ]]; then
    git tag -d "$VERSION" 2>/dev/null || true
    git push --delete origin "$VERSION" 2>/dev/null || true
    echo "    (force) any previous ${VERSION} tag removed"
fi
if git rev-parse -q --verify "refs/tags/$VERSION" >/dev/null 2>&1; then
    echo "ERROR: tag ${VERSION} already exists (use --force to replace)." >&2
    exit 1
fi
git tag -a "$VERSION" -m "$TAG_MSG"

# push the tag only (never the branch — the release script deliberately
# never pushes commits; push the branch yourself if CI needs it)
git push origin "$VERSION"
echo "==> tag ${VERSION} pushed — Actions 'build-all-platforms' is now building."

# --- 4. optional: watch / re-run with a platform filter -----------------
# The tag push already triggers the full matrix. To re-run selected
# platforms afterwards (manual dispatch), uncomment:
#   gh workflow run build-windows.yml --ref "$VERSION" $PLAT_ARG
# or watch the run live:
#   gh run watch "$(gh run list --workflow=build-windows.yml --limit 1 --json databaseId -q '.[0].databaseId')"
if command -v gh >/dev/null 2>&1 && [[ -n "$PLATFORMS" ]]; then
    echo "    NOTE: platform filtering (--platforms) applies to manual"
    echo "    dispatch runs. The tag push above builds ALL platforms."
    echo "    To build only [${PLATFORMS}] instead, cancel the triggered"
    echo "    run in the Actions tab and run:"
    echo "      gh workflow run build-windows.yml --ref ${VERSION} -f platforms='${PLATFORMS}' -f make_release=true"
fi
echo "==> done. Watch progress at: Actions -> build-all-platforms"
