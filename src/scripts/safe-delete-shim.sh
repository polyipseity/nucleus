#!/bin/sh
# shellcheck shell=sh
# PATH wrapper for non-interactive shells, deployed in ~/.local/bin as rm, del,
# rd, rmdir, erase, ri, unlink, and shred, which precedes the system directories.
# It delegates to safe-rm (kaelzhang), which moves to the OS Trash instead of
# deleting permanently. Interactive shells block the same names with a function
# in init.zsh.
# WHY sh: the wrapper must run before any managed runtime is on PATH and must add
# no interpreter startup to every deletion. A missing safe-rm exits 127 rather
# than falling back to a permanent delete.
# check-suppress:embedded-content: trivial static wrapper under 10 lines
exec safe-rm "$@"
