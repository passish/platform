# shellcheck shell=bash
# Path guards shared by build.sh, verify.sh and smoke.sh. Sourced, not executed.
# The scripts never reset, clean, overwrite or delete a path they did not create:
# every path they write must be new, and every directory they read must carry the
# ownership marker that build.sh writes when it creates WORKDIR.

OWNER_MARKER=.v002-build-owned

# new_dir PATH: create PATH; refuse if it exists in any form, including a symlink
# (dangling or not). The parent must already exist and must not be a symlink.
new_dir() {
  local path=$1 parent
  if [[ -e "$path" || -L "$path" ]]; then
    echo "refuse: $path already exists; pass a new path" >&2
    exit 2
  fi
  parent=$(dirname "$path")
  if [[ ! -d "$parent" || -L "$parent" ]]; then
    echo "refuse: parent $parent must be an existing real directory" >&2
    exit 2
  fi
  mkdir "$path" # no -p: fails rather than reuse
}

# owned_work PATH: accept only a real directory that build.sh created.
owned_work() {
  local path=$1
  if [[ -L "$path" || ! -d "$path" || ! -f "$path/$OWNER_MARKER" || -L "$path/$OWNER_MARKER" ]]; then
    echo "refuse: $path is not a work directory created by build.sh" >&2
    exit 2
  fi
}
