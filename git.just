mod just 'just.just'

source_file := source_file()

[default]
[doc("List all available recipes")]
list: (just::list source_file)

[doc("Show the remote name for the current branch")]
[no-cd]
remote-name:
    @git config --get branch.$(git branch --show-current).remote

[doc("Show the remote tracking branch")]
[no-cd]
remote-branch:
    @git rev-parse --abbrev-ref --symbolic-full-name @{u}

[doc("Show the remote URL for the current branch")]
[no-cd]
remote-url:
    @git remote get-url $(just --justfile {{ source_file }} remote-name)

[doc("Show remote branch and URL")]
[no-cd]
remote:
    @cd {{ invocation_directory() }}; echo {{ YELLOW }}$(just --justfile {{ module_file() }} remote-branch) {{ GREEN }}$(just --justfile {{ module_file() }} remote-url){{ NORMAL }}

[doc("Fetch all remotes and tags")]
[no-cd]
[positional-arguments]
fetch *args:
    git fetch --all --tags "$@"

[doc("Push with submodule check")]
[no-cd]
[positional-arguments]
push *args:
    git push --recurse-submodules=on-demand "$@"

[doc("Pull with submodule check")]
[no-cd]
[positional-arguments]
pull *args:
    git pull --all --jobs 2 --tags --ff-only "$@"

# Run from the main checkout. The worktree goes into the repository's lane
# directory, `../<repo>.lanes/<name>`: one directory beside the checkout, named
# after it, holding every worktree an agent works in, so a listing of the parent
# says which project a worktree belongs to and that it is a lane. A new worktree
# starts with every submodule empty, and whatever it builds or lints may need them.
# A worktree whose submodules cannot be initialised is removed again, with the
# branch the call created for it, so the same call can be retried.
#
# `WORKTREE_LANES=inside` puts the lane directory inside the checkout instead,
# at `.lanes/<name>`, for a tool that may only work within the checkout's
# folder. The first such lane writes `.lanes/.gitignore` holding `*`, so the
# directory ignores itself and the repository need not; the leading dot keeps
# test collectors and ignore-aware searches out of it. Unset or `beside` keeps
# the lane beside the checkout, and any other value is refused. It is an
# environment variable rather than a `just` one because a `--set` override
# stops at the first nested `just` call.

[doc("Add a git worktree for the given commit-ish at ../<repo>.lanes/<name>, or at .lanes/<name> with WORKTREE_LANES=inside, with its submodules initialised")]
[no-cd]
[positional-arguments]
worktree-add name commit-ish *options:
    #!/usr/bin/env bash
    set -euo pipefail
    name=$1; commit_ish=$2; shift 2
    top=$(git rev-parse --show-toplevel)
    case ${WORKTREE_LANES:-beside} in
        beside) lanes="$(dirname "$top")/$(basename "$top").lanes" ;;
        inside) lanes="$top/.lanes" ;;
        *)
            echo "worktree-add: WORKTREE_LANES is '$WORKTREE_LANES'; set it to inside or beside, or unset it" >&2
            exit 1
            ;;
    esac
    path="$lanes/$name"
    made_ignore=
    if [[ $lanes == "$top/.lanes" && ! -e $lanes/.gitignore ]]; then
        mkdir -p "$lanes"
        echo '*' >"$lanes/.gitignore"
        made_ignore=1
    fi
    branches=$(git for-each-ref --format='%(refname)' refs/heads)
    if ! git worktree add "$@" "$path" "$commit_ish"; then
        if [[ -n $made_ignore ]]; then
            rm "$lanes/.gitignore"
            rmdir "$lanes" 2>/dev/null || true
        fi
        exit 1
    fi
    if ! git -C "$path" submodule update --init --recursive; then
        branch=$(git -C "$path" symbolic-ref -q HEAD || true)
        git worktree remove --force "$path"
        if [[ -n $branch && $'\n'$branches$'\n' != *$'\n'$branch$'\n'* ]]; then
            git update-ref -d "$branch"
        fi
        if [[ -n $made_ignore ]]; then
            rm "$lanes/.gitignore"
        fi
        rmdir "$lanes" 2>/dev/null || true
        echo "worktree-add: submodule init failed; removed the worktree at $path" >&2
        exit 1
    fi

# Run from inside the worktree, whoever made it. A fresh worktree may lack the
# file that loads this module, so the first run names a justfile that loads it,
# such as the main checkout's: `just --justfile <main checkout>/justfile
# git::worktree-prepare .env`. The rationale is the script's.

[doc("Link a worktree's uv workspace siblings, and the paths named, to its main checkout's")]
[no-cd]
[positional-arguments]
worktree-prepare *paths:
    python3 {{ quote(source_directory() / "scripts" / "worktree_prepare.py") }} "$@"

# Run from the main checkout. A rebase then a fast-forward, never a merge commit
# or a squash, so each commit of the branch survives and they stay contiguous.
# The rebase rewrites their SHAs, hence the list printed at the end.
#
# A rebase conflict is a judgment call: the recipe stops there, with the worktree
# mid-rebase and the default branch unmoved. Resolve it in the worktree, finish
# the rebase, and run the recipe again.
#
# A rebase can break what passed before it, so the caller may name a check in
# `WORKTREE_LAND_CHECK`: after every rebase, even one over nothing, the recipe
# runs it in the worktree by `bash -c`, before the fast-forward. It runs in the
# worktree's own environment, not the main checkout's: `VIRTUAL_ENV` is unset and
# every `PATH` entry under the main checkout is dropped. A check that fails, or
# leaves what the removal would discard, stops the recipe with the default branch
# unmoved and the worktree rebased and kept; fix it there and run the recipe
# again. Unset or empty, nothing runs between the rebase and the fast-forward.
#
# `git worktree remove` refuses a worktree with initialised submodules, and the
# `--force` that gets past it also discards what only that worktree holds. So
# the recipe first refuses uncommitted work and submodule commits no remote has;
# ignored files count as disposable.
#
# The main checkout is the one whose git directory is the common one. Its path
# is not `git worktree list`'s first entry: in a submodule that entry is the
# git directory under the superproject's `.git/modules`, and the work tree is
# what its `core.worktree` names.
#
# The default branch is what the remotes' HEADs name, whatever the remotes are
# called; a repository with no remote HEAD takes the main checkout's branch.
# Remote HEADs are recorded at clone time and drift apart: when they disagree,
# the main checkout's branch decides if it is one of them, and otherwise the
# recipe refuses, naming each remote's HEAD.
#
# The worktree's parent, the lane directory `worktree-add` made, goes with the
# last worktree in it. A preparation may have linked siblings of the main
# checkout beside the lanes, which every lane reads while one remains; a
# worktree is a directory, so once nothing but symbolic links is left no lane
# reads them, and they go too, their targets untouched. A lane directory
# holding anything else keeps everything. Inside the checkout that directory,
# `.lanes/`, also holds the `.gitignore` it ignores itself with, which goes
# with it.

[doc("Land a worktree's branch on the default branch by rebase and fast-forward, then delete the branch and worktree")]
[no-cd]
[positional-arguments]
worktree-land branch:
    #!/usr/bin/env bash
    set -euo pipefail
    branch=$1
    common=$(git rev-parse --path-format=absolute --git-common-dir)
    main=$(git -C "$common" rev-parse --show-toplevel 2>/dev/null || dirname "$common")
    heads=$(git for-each-ref --format='%(symref:lstrip=3)' 'refs/remotes/*/HEAD' | sort -u)
    current=$(git -C "$main" branch --show-current)
    if [[ -z $heads ]] || grep -qxF -- "$current" <<<"$heads"; then
        default=$current
    elif [[ $heads != *$'\n'* ]]; then
        default=$heads
    else
        printf 'worktree-land: the remotes disagree on the default branch and %s is on none of them:\n%s\nCheck out the default branch there, or align the remotes with `git remote set-head <remote> <branch>`\n' \
            "$main" "$(git for-each-ref --format='  %(refname:lstrip=2) -> %(symref:lstrip=3)' 'refs/remotes/*/HEAD')" >&2
        exit 1
    fi
    if [[ -z $default || $(git rev-parse --path-format=absolute --git-dir) != "$common" || $(git branch --show-current) != "$default" ]]; then
        echo "worktree-land: run from the main checkout, $main, on $default" >&2
        exit 1
    fi
    worktree=$(git worktree list --porcelain | awk -v ref="branch refs/heads/$branch" '/^worktree /{n++; path=substr($0,10)} n>1 && $0==ref{print path}')
    if [[ -z $worktree ]]; then
        echo "worktree-land: no linked worktree has $branch checked out; mid-rebase it shows as detached, so finish the rebase there first" >&2
        exit 1
    fi
    at_risk() {
        git -C "$worktree" status --porcelain --ignore-submodules=all
        git -C "$worktree" submodule foreach --quiet --recursive \
            'if [ -n "$(git status --porcelain; git rev-list --max-count=1 HEAD --branches --not --remotes)" ]; then echo "$displaypath"; fi'
    }
    risk=$(at_risk)
    if [[ -n $risk ]]; then
        printf 'worktree-land: %s holds uncommitted work or unpushed submodule commits:\n%s\n' "$worktree" "$risk" >&2
        exit 1
    fi
    if ! git -C "$worktree" rebase "$default"; then
        echo "worktree-land: the rebase stopped: $default has not moved and $worktree is left mid-rebase; resolve it there, then rerun" >&2
        exit 1
    fi
    check=${WORKTREE_LAND_CHECK:-}
    if [[ -n $check ]]; then
        IFS=: read -ra entries <<<"$PATH"
        kept=()
        for entry in "${entries[@]}"; do
            [[ $entry == "$main" || $entry == "$main"/* ]] || kept+=("$entry")
        done
        lane_path=$(IFS=:; echo "${kept[*]}")
        if ! (cd "$worktree" && env -u VIRTUAL_ENV PATH="$lane_path" bash -c "$check"); then
            printf 'worktree-land: the check failed: %s\n%s has not moved and %s is rebased onto it; fix it there, then rerun\n' "$check" "$default" "$worktree" >&2
            exit 1
        fi
        risk=$(at_risk)
        if [[ -n $risk ]]; then
            printf 'worktree-land: the check left uncommitted work or unpushed submodule commits: %s\n%s\n%s has not moved and %s is rebased onto it; commit or clean it there, then rerun\n' \
                "$check" "$risk" "$default" "$worktree" >&2
            exit 1
        fi
    fi
    landed=$(git log --reverse --format='%h %s' "$default..$branch")
    git merge --quiet --ff-only "$branch"
    printf 'Landed on %s:\n%s\n' "$default" "$landed"
    git worktree remove --force "$worktree"
    git branch --quiet --delete "$branch"
    parent=$(dirname "$worktree")
    if [[ $parent == "$main/.lanes" || $parent == "$(dirname "$main")/$(basename "$main").lanes" ]]; then
        shopt -s nullglob dotglob
        leftovers=()
        for entry in "$parent"/*; do
            if [[ -L $entry || ($entry == "$main/.lanes/.gitignore" && $(<"$entry") == '*') ]]; then
                leftovers+=("$entry")
            else
                leftovers=()
                break
            fi
        done
        if ((${#leftovers[@]})); then
            rm -f -- "${leftovers[@]}"
        fi
    fi
    rmdir "$parent" 2>/dev/null || true

[doc("List all git worktrees")]
[no-cd]
[positional-arguments]
worktree-list *args:
    git worktree list "$@"
