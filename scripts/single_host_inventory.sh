#!/bin/sh
# SynAI single-host inventory.
#
# Purpose: print a fixed, reviewable inventory of the single SynAI host
# (identity, kernel features, cgroup v2 delegation, memory and Ollama
# reserves, subordinate IDs, process visibility, Linux security modules,
# container runtime installation, storage and LXD presence) so that the exact
# command set is retained in the repository and can be hashed.
#
# Safety: read-only, unprivileged; no sudo, no podman, no lxc/lxd, no snap,
# no D-Bus-activated tools; the only D-Bus use is read-only "systemctl show";
# the script itself writes no files (output goes only to stdout/stderr); the
# local Ollama server may log the GET requests; getent may consult configured
# name services. Every probe tolerates a missing file or binary and the script
# exits 0 after printing the final "### INVENTORY COMPLETE" marker. The
# command set is checked by tests/test_single_host_inventory.py.
#
# Bounded probes: when timeout(1) is available every probe run through run or
# sh_run is limited to 10 seconds, then killed 2 seconds later if still alive
# (exit 124 or 137 means the limit expired); timeout only signals its own
# child and does not change the read-only property. "timeout -k" needs GNU or
# uutils coreutils or a BusyBox that supports -k.
# Without timeout(1) probes are unbounded and the output says so. A run whose
# output does not end with "### INVENTORY COMPLETE" is incomplete and must not
# be retained as evidence.
#
# Evidence retention (run by the operator on the host, not by this script),
# from the repository checkout:
#
#   umask 077
#   d="$HOME/synai-evidence/inventory-$(date -u +%Y%m%dT%H%M%SZ)"
#   mkdir -p "$d"
#   git -C <checkout> rev-parse HEAD > "$d/commit"
#   sha256sum scripts/single_host_inventory.sh > "$d/script.sha256"
#   sh scripts/single_host_inventory.sh > "$d/stdout.txt" 2> "$d/stderr.txt"
#   echo $? > "$d/exit-status"
#
# Keep the raw output private: it contains account names, subordinate ID
# ranges, mounts and package versions. Share only a reviewed, redacted
# summary.
#
# This output is NOT acceptance evidence by itself. It records host state at
# one point in time; acceptance requires the procedures and approvals in the
# project documentation.

set -u
LC_ALL=C
export LC_ALL

if command -v timeout >/dev/null 2>&1; then
    have_timeout=1
else
    have_timeout=0
fi

# finish_probe: print "### exit=<status>" for the last probe.
finish_probe() {
    if [ "$have_timeout" = 1 ] && { [ "$run_status" = 124 ] || [ "$run_status" = 137 ]; }; then
        printf '### note: exit %s from timeout; probe exceeded 10 s\n' "$run_status"
    fi
    printf '### exit=%s\n' "$run_status"
}

# run CMD [ARG...]: print "### CMD ARG...", run it (bounded to 10 s when
# timeout is available) with stderr merged into stdout, then print
# "### exit=<status>". A missing binary is reported, not fatal.
run() {
    printf '### %s\n' "$*"
    if ! command -v "$1" >/dev/null 2>&1; then
        printf 'not found: %s\n' "$1"
        run_status=127
    elif [ "$have_timeout" = 1 ]; then
        timeout -k 2 10 "$@" 2>&1
        run_status=$?
    else
        "$@" 2>&1
        run_status=$?
    fi
    finish_probe
}

# sh_run 'FIXED PIPELINE': same as run, for a fixed pipeline string literal
# written in this file. Never pass data derived from the host to sh_run.
sh_run() {
    printf '### %s\n' "$1"
    if [ "$have_timeout" = 1 ]; then
        timeout -k 2 10 sh -c "$1" 2>&1
        run_status=$?
    else
        sh -c "$1" 2>&1
        run_status=$?
    fi
    finish_probe
}

# cat_file PATH: print PATH and its contents if readable; otherwise say so.
cat_file() {
    if [ -r "$1" ] && [ -f "$1" ]; then
        run cat "$1"
    else
        printf '### cat %s\nabsent or unreadable: %s\n' "$1" "$1"
    fi
}

# which_each NAME...: report "command -v" for each name without running it.
which_each() {
    for which_name in "$@"; do
        printf '### command -v %s\n' "$which_name"
        command -v "$which_name" 2>&1 || printf 'not found: %s\n' "$which_name"
    done
}

section() {
    printf '\n==== %s ====\n' "$1"
}

uid=$(id -u 2>/dev/null || printf 'unknown')
home_dir=${HOME:-}
runtime_dir=${XDG_RUNTIME_DIR:-/run/user/$uid}
user_slice=/sys/fs/cgroup/user.slice/user-$uid.slice
user_service=$user_slice/user@$uid.service

printf '### SynAI single-host inventory\n'
printf '### start_utc=%s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)"
if [ "$have_timeout" = 1 ]; then
    printf '### probe_timeout=10s\n'
else
    printf '### probe_timeout=none (timeout not found; probes are unbounded)\n'
fi

section '1 Host identity'
run date -u
run hostname
cat_file /proc/sys/kernel/random/boot_id
cat_file /etc/os-release
run uname -srvm
run id
cat_file /proc/self/cgroup
sh_run 'test -e /run/systemd/timesync/synchronized && echo synchronized || echo not-confirmed'

section '2 Kernel features'
kconfig=/boot/config-$(uname -r 2>/dev/null)
if [ -r "$kconfig" ]; then
    run grep -E '^CONFIG_(MEMCG|MEMCG_SWAP|SWAP|TMPFS|CGROUP_PIDS|CGROUP_FREEZER|USER_NS|SECCOMP|SECCOMP_FILTER|SECURITY_YAMA|SECURITY_APPARMOR|SECURITY_SELINUX|SECURITY_LANDLOCK)=' "$kconfig"
else
    printf '### grep CONFIG_ %s\nabsent or unreadable: %s\n' "$kconfig" "$kconfig"
fi
for f in /proc/sys/kernel/yama/ptrace_scope /proc/sys/user/max_user_namespaces /proc/sys/kernel/unprivileged_userns_clone /proc/sys/kernel/apparmor_restrict_unprivileged_userns /proc/sys/kernel/pid_max /proc/sys/vm/swappiness /proc/sys/vm/overcommit_memory; do
    cat_file "$f"
done

section '3 cgroup v2'
run stat -fc %T /sys/fs/cgroup
run findmnt -no OPTIONS /sys/fs/cgroup
for cg in /sys/fs/cgroup /sys/fs/cgroup/user.slice "$user_slice" "$user_service"; do
    cat_file "$cg/cgroup.controllers"
    cat_file "$cg/cgroup.subtree_control"
done
for f in memory.max memory.swap.max pids.max cpu.max; do
    cat_file "$user_service/$f"
done
sh_run 'systemctl --no-pager --version | head -n 2'
run ls -1 /var/lib/systemd/linger

section '4 Memory and reserves'
run head -n 20 /proc/meminfo
cat_file /proc/swaps
run systemctl --no-pager show ollama.service -p ActiveState -p MemoryCurrent -p MemoryPeak -p User
run ps -C ollama -o pid=,user=,rss=,vsz=,args=
if command -v curl >/dev/null 2>&1; then
    run curl -q -sS --noproxy '*' --proto =http --max-time 5 -w '\n' http://127.0.0.1:11434/api/version
    run curl -q -sS --noproxy '*' --proto =http --max-time 5 -w '\n' http://127.0.0.1:11434/api/tags
else
    printf '### curl\nnot found: curl; local Ollama API probes skipped\n'
fi

section '5 Identities and subordinate IDs'
run getent passwd "$(id -un 2>/dev/null)"
sh_run 'getent passwd | awk -F: -v OFS=: "\$3 >= 1000 && \$3 < 65534 {print \$1, \$3, \$6, \$7}"'
cat_file /etc/subuid
cat_file /etc/subgid
run ls -l /usr/bin/newuidmap /usr/bin/newgidmap
if command -v getcap >/dev/null 2>&1; then
    run getcap /usr/bin/newuidmap /usr/bin/newgidmap
elif [ -x /usr/sbin/getcap ]; then
    run /usr/sbin/getcap /usr/bin/newuidmap /usr/bin/newgidmap
else
    printf '### getcap\nnot found: getcap\n'
fi

section '6 Process visibility'
run findmnt -no OPTIONS /proc

section '7 Linux security modules'
cat_file /sys/kernel/security/lsm
cat_file /sys/module/apparmor/parameters/enabled
if [ -e /sys/fs/selinux/enforce ]; then
    cat_file /sys/fs/selinux/enforce
else
    printf '### cat /sys/fs/selinux/enforce\nabsent: /sys/fs/selinux/enforce\n'
fi
sh_run 'ls -1 /etc/apparmor.d 2>/dev/null | grep -iE "podman|crun|runc|containers|lxc|lxd|unpriv|userns"'
if [ -e /usr/share/containers/seccomp.json ]; then
    run ls -l /usr/share/containers/seccomp.json
    run sha256sum /usr/share/containers/seccomp.json
else
    printf '### ls -l /usr/share/containers/seccomp.json\nabsent: /usr/share/containers/seccomp.json\n'
fi

section '8 Container runtime installation'
which_each podman crun runc conmon netavark aardvark-dns pasta slirp4netns fuse-overlayfs catatonit tini newuidmap
run crun --version
run runc --version
run conmon --version
run netavark --version
run pasta --version
run slirp4netns --version
run fuse-overlayfs --version
if command -v dpkg-query >/dev/null 2>&1; then
    run dpkg-query -W -f='${Package} ${Version} ${db:Status-Abbrev}\n' podman crun runc conmon netavark aardvark-dns passt slirp4netns fuse-overlayfs containers-common uidmap catatonit
elif command -v rpm >/dev/null 2>&1; then
    run rpm -q podman crun runc conmon netavark aardvark-dns passt slirp4netns fuse-overlayfs containers-common uidmap catatonit
else
    printf '### package query\nnot found: dpkg-query and rpm\n'
fi
for f in /etc/containers/containers.conf /etc/containers/storage.conf /etc/containers/registries.conf /etc/containers/policy.json "$home_dir/.config/containers/containers.conf" "$home_dir/.config/containers/storage.conf"; do
    if [ -r "$f" ] && [ -f "$f" ]; then
        run sha256sum "$f"
        run grep -v -E '^[[:space:]]*(#|$)' "$f"
    else
        printf '### %s\nabsent or unreadable: %s\n' "$f" "$f"
    fi
done
run ls -ld "$home_dir/.local/share/containers" "$home_dir/.local/share/containers/storage" "$runtime_dir/containers" "$runtime_dir/libpod"

section '9 Storage'
run df -hT
run df -iT
run findmnt -rno TARGET,SOURCE,FSTYPE,OPTIONS -t ext4,xfs,btrfs,zfs,tmpfs,overlay,fuse.fuse-overlayfs
run findmnt -T "$home_dir"
run findmnt -T /var/lib
run findmnt -T /tmp
run ls -ld /tmp /var/tmp "$home_dir"
run lsblk -o NAME,SIZE,TYPE,FSTYPE,MOUNTPOINTS
run df -h "$runtime_dir"
sh_run 'grep -h RuntimeDirectorySize /etc/systemd/logind.conf /etc/systemd/logind.conf.d/*.conf 2>/dev/null'

section '10 LXD presence (observe only)'
which_each lxc lxd
run ls -ld /snap/lxd/current
run readlink /snap/lxd/current

printf '\n### end_utc=%s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)"
printf '### INVENTORY COMPLETE\n'
exit 0
