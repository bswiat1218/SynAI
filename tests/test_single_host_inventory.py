"""Static safety checks for scripts/single_host_inventory.sh.

The inventory script is executed only by an operator on the host; these
tests never run it. They check its syntax and refuse forbidden commands.

Two independent checks; both must report nothing.

Pinned list (``EXPECTED_COMMANDS``), primary: every simple command the
walker extracts, after stripping the ``run`` and ``timeout -k 2 10``
wrappers, must equal the fixed list below, in order. Any script change must
come with a visible change to that list.

Allowlist (``allowlist_problems``), second layer:

* Comments are removed and quoted strings become placeholders. Every simple
  command is collected: at line start and after ``;`` ``|`` ``&`` ``&&``
  ``||`` ``(`` ``)`` ``$(``, after leading keywords and variable assignments,
  inside ``$(...)`` within double quotes, and inside ``sh_run '...'`` bodies.
  ``for ...`` headers are not commands.
* A backtick anywhere outside comments (also inside strings), ``$((``,
  ``${VAR=...}``/``${VAR:=...}``, and a double quote inside or an unterminated
  ``$(...)`` are refused.
* Only ASSIGNABLE variables may be assigned and only LOOP_VARIABLES used in
  ``for``; prefix assignments on a command are refused; ``export`` is
  allowed only for ``LC_ALL``.
* The command run by ``run`` and by ``timeout -k 2 10`` is checked as well.
* Each command name must be in ALLOWED_COMMANDS (or VERSION_ONLY) and satisfy
  its argument rule in ``_check_command`` (curl, awk, rpm, dpkg-query,
  systemctl and getcap arguments are fixed). Functions other than
  OWN_FUNCTIONS may not be defined or called.
* ``"$@"`` may be a command only inside ``run()``; ``sh -c "$1"`` only inside
  ``sh_run()``; ``timeout -k 2 10`` only inside those two bodies. Any other
  command word from a variable or quoted string is refused.

Denylist (``scan``), kept as defence in depth:

1. Any word, quoted or not, equal to a GENERIC_FORBIDDEN name (or with it as
   a path basename) is refused.
2. POSITIONAL_FORBIDDEN names (podman, lxc, lxd, ...) are refused in command
   position and in ``$(``/backtick substitutions; they remain allowed as
   arguments, e.g. ``for b in ...`` and package-name lists.
3. ``>`` is refused unless it is ``>&<digit>`` or ``>/dev/null``; curl may
   not send data, change method or write files; systemctl may not change
   units.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import unittest
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = REPO_ROOT / "scripts" / "single_host_inventory.sh"

GENERIC_FORBIDDEN = frozenset(
    {
        "sudo", "su", "doas", "pkexec", "rm", "rmdir", "mv", "cp", "ln", "chmod", "chown", "chgrp",
        "mkdir", "touch", "tee", "dd", "truncate", "shred", "install", "mount", "umount", "sysctl",
        "loginctl", "timedatectl", "apt", "apt-get", "dnf", "yum", "zypper", "snap", "eval",
    }
)
POSITIONAL_FORBIDDEN = frozenset(
    {
        "podman", "lxc", "lxd", "newuidmap", "newgidmap", "unshare", "nsenter",
        "busctl", "dbus-send", "gdbus",
    }
)
PREFIX_WORDS = frozenset(
    {"then", "do", "else", "elif", "if", "while", "until", "!", "run", "exec", "env", "nohup",
     "xargs", "timeout", "nice", "time", "{"}
)
OPENERS = frozenset({";", "|", "&", "&&", "||", "(", "$(", "`"})
DISPATCH_POINTS = frozenset({"$@", "$1"})
SYSTEMCTL_MUTATING = frozenset(
    {"start", "stop", "restart", "reload", "try-restart", "reload-or-restart", "enable", "disable",
     "mask", "unmask", "kill", "set-property", "daemon-reload", "edit", "isolate", "reboot",
     "poweroff", "link", "revert", "preset", "--now"}
)
CURL_FORBIDDEN_LONG = ("--request", "--data", "--form", "--upload-file", "--output", "--config", "--remote-name")
CURL_FORBIDDEN_SHORT = frozenset("XdFTOoK")

TOKEN = re.compile(r"\d*(?:>>?|<)(?:&[0-9-]|[^\s;|&()`]*)|\$\(|&&|\|\||[;|&()`]|[^\s;|&()`]+")
PLACEHOLDER = re.compile(r"__Q(\d+)__")
WORD_SPLIT = re.compile(r"[\s;|&()`'\"=]+")
BAD_REDIRECT = re.compile(r">(?!&[0-9-]|/dev/null\b)")


def split_code(text: str) -> tuple[str, list[str], list[str]]:
    """Remove comments and replace quoted strings by ``__Q<n>__`` placeholders.

    Returns the code, the string contents and each string's quote character.
    """
    code: list[str] = []
    strings: list[str] = []
    quotes: list[str] = []
    i = 0
    while i < len(text):
        c = text[i]
        if c == "#" and (i == 0 or text[i - 1] in " \t\n;|&("):
            while i < len(text) and text[i] != "\n":
                i += 1
            continue
        if c == "\\":
            if text[i + 1 : i + 2] != "\n":
                code.append(text[i : i + 2])
            i += 2
            continue
        if c in "'\"":
            j = i + 1
            while j < len(text) and text[j] != c:
                j += 2 if c == '"' and text[j] == "\\" else 1
            strings.append(text[i + 1 : j])
            quotes.append(c)
            code.append(f"__Q{len(strings) - 1}__")
            i = j + 1
            continue
        code.append(c)
        i += 1
    return "".join(code), strings, quotes


def scan(text: str) -> list[str]:
    """Denylist: return policy violations found in shell source ``text``."""
    problems: list[str] = []
    code, strings, _ = split_code(text)

    def unquote(fragment: str) -> str:
        return PLACEHOLDER.sub(lambda m: strings[int(m.group(1))], fragment)

    for match in re.finditer(r"\b(?:sh_run|-c)\s+__Q(\d+)__", code):
        body = strings[int(match.group(1))]
        if body not in DISPATCH_POINTS:
            problems.extend(scan(body))

    for line in code.splitlines():
        flat = unquote(line)
        for word in WORD_SPLIT.split(flat):
            if word in GENERIC_FORBIDDEN or os.path.basename(word) in GENERIC_FORBIDDEN:
                problems.append(f"forbidden command {word!r}: {flat.strip()}")
        for sub in re.finditer(r"(?:\$\(|`)\s*([^\s;|&()`'\"]+)", flat):
            if os.path.basename(sub.group(1)) in POSITIONAL_FORBIDDEN:
                problems.append(f"forbidden substitution {sub.group(1)!r}: {flat.strip()}")
        if BAD_REDIRECT.search(line):
            problems.append(f"output redirection to a file: {flat.strip()}")

        tokens = TOKEN.findall(line)
        expect = True
        for index, token in enumerate(tokens):
            if expect and token not in OPENERS:
                name = os.path.basename(token)
                placeholder = PLACEHOLDER.fullmatch(token)
                if name in POSITIONAL_FORBIDDEN or name.startswith("lxc-"):
                    problems.append(f"forbidden command {token!r}: {flat.strip()}")
                elif placeholder and strings[int(placeholder.group(1))] not in DISPATCH_POINTS:
                    problems.append(f"dynamic command word: {flat.strip()}")
                elif token.startswith("$") and token not in DISPATCH_POINTS:
                    problems.append(f"dynamic command word: {flat.strip()}")
            if token in OPENERS or token in PREFIX_WORDS:
                expect = True
            elif token == "command":
                expect = tokens[index + 1 : index + 2] not in (["-v"], ["-V"])
            else:
                expect = False

        for segment in re.split(r"&&|\|\||[;|&]", line):
            words = [unquote(w) for w in segment.split()]
            if "curl" in words:
                for word in words:
                    short = word.startswith("-") and not word.startswith("--")
                    if word.startswith(CURL_FORBIDDEN_LONG) or word in ("POST", "PUT", "DELETE", "PATCH") or (
                        short and CURL_FORBIDDEN_SHORT & set(word[1:])
                    ):
                        problems.append(f"curl may only GET: {flat.strip()}")
            if "systemctl" in words and SYSTEMCTL_MUTATING & set(words):
                problems.append(f"mutating systemctl: {flat.strip()}")
    return problems


OWN_FUNCTIONS = frozenset({"run", "sh_run", "finish_probe", "cat_file", "which_each", "section"})
ALLOWED_COMMANDS = OWN_FUNCTIONS | frozenset(
    {
        "date", "hostname", "cat", "uname", "id", "grep", "stat", "findmnt", "systemctl", "head", "ls",
        "ps", "curl", "getent", "awk", "getcap", "/usr/sbin/getcap", "dpkg-query", "rpm", "sha256sum",
        "df", "lsblk", "readlink", "test", "printf", "sh", "command", "timeout",
        "[", "echo", "export", "set", "exit",
    }
)
VERSION_ONLY = frozenset({"crun", "runc", "conmon", "netavark", "pasta", "slirp4netns", "fuse-overlayfs"})
KEYWORDS = frozenset({"if", "then", "else", "elif", "fi", "do", "done", "while", "until", "!", "{", "}"})
ASSIGNABLE = frozenset(
    {"uid", "home_dir", "runtime_dir", "user_slice", "user_service", "kconfig", "LC_ALL", "have_timeout", "run_status"}
)
LOOP_VARIABLES = frozenset({"which_name", "f", "cg"})
TIMEOUT_PREFIX = ("timeout", "-k", "2", "10")
GETCAP_PATHS = ("/usr/bin/newuidmap", "/usr/bin/newgidmap")
CURL_ARGS = ("-q", "-sS", "--noproxy", "*", "--proto", "=http", "--max-time", "5", "-w", "\\n")
CURL_URLS = ("http://127.0.0.1:11434/api/version", "http://127.0.0.1:11434/api/tags")
DPKG_FORMAT = "-f=${Package} ${Version} ${db:Status-Abbrev}\\n"
PACKAGES = (
    "podman", "crun", "runc", "conmon", "netavark", "aardvark-dns", "passt", "slirp4netns", "fuse-overlayfs",
    "containers-common", "uidmap", "catatonit",
)
AWK_OPTIONS = ["-F:", "-v", "OFS=:"]
PACKAGE = re.compile(r"[a-z0-9][a-z0-9.+-]*")
REDIRECTION = re.compile(r"\d*[<>]")
ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")
EXPANSION_ASSIGNMENT = re.compile(r"\$\{[A-Za-z_][A-Za-z0-9_]*:?=")
FUNCTION_START = re.compile(r"\s*([A-Za-z_][A-Za-z0-9_]*)\(\)\s*\{\s*")
COMMAND_BREAKS = OPENERS | {")"}


@dataclass(frozen=True)
class Command:
    raw: tuple[str, ...]  # words with quoted strings as placeholders
    words: tuple[str, ...]  # words with quoted strings restored
    function: str | None  # enclosing function definition, if any
    in_sh_run: bool  # inside an sh_run '...' body
    line: str


def _substitutions(content: str) -> list[tuple[str, bool]]:
    """Return ``(body, closed)`` for each ``$(...)`` in ``content``."""
    bodies = []
    start = content.find("$(")
    while start != -1:
        depth, end = 1, start + 2
        while end < len(content) and depth:
            depth += {"(": 1, ")": -1}.get(content[end], 0)
            end += 1
        bodies.append((content[start + 2 : end - 1], depth == 0))
        start = content.find("$(", end)
    return bodies


def commands(text: str, function: str | None = None, in_sh_run: bool = False) -> tuple[list[Command], list[str]]:
    """Collect every simple command in ``text`` plus structural problems."""
    found: list[Command] = []
    problems: list[str] = []
    code, strings, quotes = split_code(text)
    current = function

    def unquote(token: str) -> str:
        return PLACEHOLDER.sub(lambda m: strings[int(m.group(1))], token)

    # Comment-free source with quotes kept, for checks that must see strings.
    plain = PLACEHOLDER.sub(lambda m: quotes[int(m.group(1))] + strings[int(m.group(1))] + quotes[int(m.group(1))], code)
    if "`" in plain:
        problems.append("backtick outside a comment")
    if "$((" in plain:
        problems.append("arithmetic expansion")
    if EXPANSION_ASSIGNMENT.search(plain):
        problems.append("assignment inside a parameter expansion")
    for body, closed in _substitutions(plain):
        if not closed or '"' in body:
            problems.append(f"double quote inside or unterminated $(...): {body!r}")

    def recurse(body: str, body_function: str | None, body_in_sh_run: bool) -> None:
        sub_found, sub_problems = commands(body, body_function, body_in_sh_run)
        found.extend(sub_found)
        problems.extend(sub_problems)

    def emit(group: list[str], line: str) -> None:
        words = [token for token in group if not REDIRECTION.match(token)]
        while words and words[0] in KEYWORDS:
            words.pop(0)
        if not words:
            return
        if words[0] == "for":
            if words[1:2] == [] or words[1] not in LOOP_VARIABLES or words[2:3] != ["in"]:
                problems.append(f"loop variable not allowed: {unquote(line).strip()}")
            return
        assigned = []
        while words and ASSIGNMENT.match(words[0]):
            assigned.append(words.pop(0).split("=", 1)[0])
        for name in assigned:
            if name not in ASSIGNABLE:
                problems.append(f"assignment to {name!r} not allowed: {unquote(line).strip()}")
        if assigned and words:
            problems.append(f"prefix assignment on a command: {unquote(line).strip()}")
        if not words:
            return
        raw = tuple(words)
        found.append(Command(raw, tuple(unquote(w) for w in raw), current, in_sh_run, unquote(line).strip()))
        if raw[0] == "sh_run":
            literal = PLACEHOLDER.fullmatch(raw[1]) if len(raw) == 2 else None
            if literal and quotes[int(literal.group(1))] == "'":
                recurse(strings[int(literal.group(1))], None, True)
            else:
                problems.append(f"sh_run needs exactly one single-quoted literal: {unquote(line).strip()}")

    for line in code.splitlines():
        start = FUNCTION_START.fullmatch(line)
        if start:
            if start.group(1) not in OWN_FUNCTIONS:
                problems.append(f"function {start.group(1)!r} is not allowed")
            current = start.group(1)
            continue
        if line == "}":
            current = function
            continue
        for match in PLACEHOLDER.finditer(line):
            index = int(match.group(1))
            if quotes[index] == '"':
                for body, _ in _substitutions(strings[index]):
                    recurse(body, current, in_sh_run)
        group: list[str] = []
        for token in TOKEN.findall(line) + [";"]:
            if token in COMMAND_BREAKS:
                emit(group, line)
                group = []
            else:
                group.append(token)
    return found, problems


def _check_command(raw: tuple[str, ...], words: tuple[str, ...], function: str | None, in_sh_run: bool) -> list[str]:
    if not words:
        return ["missing command"]
    name, args = words[0], list(words[1:])
    if PLACEHOLDER.fullmatch(raw[0]) or name.startswith("$"):
        if raw[0] != name and name == "$@" and function == "run" and len(raw) == 1:
            return []
        return ["command word from a variable or string"]
    if name == "run":
        return _check_command(raw[1:], words[1:], None, in_sh_run)
    if name == "timeout":
        if function not in ("run", "sh_run") or words[: len(TIMEOUT_PREFIX)] != TIMEOUT_PREFIX:
            return ["timeout only as 'timeout -k 2 10' inside run/sh_run"]
        return _check_command(raw[len(TIMEOUT_PREFIX) :], words[len(TIMEOUT_PREFIX) :], function, in_sh_run)
    if name in VERSION_ONLY:
        return [] if args == ["--version"] else [f"{name} only with --version"]
    if name not in ALLOWED_COMMANDS:
        return [f"command {name!r} is not in the allowlist"]
    if name == "sh":
        dispatch = function == "sh_run" and raw[1:2] == ("-c",) and len(raw) == 3
        return [] if dispatch and PLACEHOLDER.fullmatch(raw[2]) and words[2] == "$1" else ["sh only as sh -c \"$1\" in sh_run"]
    packages = args[1:] if name == "rpm" else args[2:]
    rules = {
        "systemctl": args[:1] == ["--no-pager"]
        and args[1:2] in (["show"], ["--version"])
        and not any(a.startswith(("-H", "--host", "-M", "--machine")) for a in args),
        "rpm": args[:1] == ["-q"] and all(PACKAGE.fullmatch(a) for a in packages),
        "dpkg-query": args[:2] == ["-W", DPKG_FORMAT] and all(PACKAGE.fullmatch(a) for a in packages),
        "getcap": tuple(args) == GETCAP_PATHS,
        "/usr/sbin/getcap": tuple(args) == GETCAP_PATHS,
        "command": args[:1] == ["-v"],
        "export": args == ["LC_ALL"],
        "date": all(a == "-u" or a.startswith("+") for a in args),
        "hostname": not args,
        "set": args == ["-u"],
        "curl": tuple(args) in {CURL_ARGS + (url,) for url in CURL_URLS},
        "awk": in_sh_run
        and args[:3] == AWK_OPTIONS
        and len(args) == 4
        and not any(token in args[3].replace(">=", "") for token in (">", "|", "@", "system", "getline")),
    }
    return [] if rules.get(name, True) else [f"arguments not allowed for {name}"]


def allowlist_problems(text: str) -> list[str]:
    """Allowlist: return every command or argument outside the fixed policy."""
    found, problems = commands(text)
    for command in found:
        problems.extend(
            f"{problem}: {command.line}"
            for problem in _check_command(command.raw, command.words, command.function, command.in_sh_run)
        )
    return problems


def effective_command(command: Command) -> tuple[str, ...]:
    """Strip the ``run`` and ``timeout -k 2 10`` wrappers."""
    words = command.words
    while words[:1] == ("run",) or words[: len(TIMEOUT_PREFIX)] == TIMEOUT_PREFIX:
        words = words[1:] if words[0] == "run" else words[len(TIMEOUT_PREFIX) :]
    return words


# Every command of scripts/single_host_inventory.sh, in walker order, after
# effective_command(). Update together with the script; review every change.
EXPECTED_COMMANDS = (
    ("set", "-u"),
    ("export", "LC_ALL"),
    ("command", "-v", "timeout"),
    ("[", "$have_timeout", "=", "1", "]"),
    ("[", "$run_status", "=", "124", "]"),
    ("[", "$run_status", "=", "137", "]"),
    ("printf", "### note: exit %s from timeout; probe exceeded 10 s\\n", "$run_status"),
    ("printf", "### exit=%s\\n", "$run_status"),
    ("printf", "### %s\\n", "$*"),
    ("command", "-v", "$1"),
    ("printf", "not found: %s\\n", "$1"),
    ("[", "$have_timeout", "=", "1", "]"),
    ("$@",),
    ("$@",),
    ("finish_probe",),
    ("printf", "### %s\\n", "$1"),
    ("[", "$have_timeout", "=", "1", "]"),
    ("sh", "-c", "$1"),
    ("sh", "-c", "$1"),
    ("finish_probe",),
    ("[", "-r", "$1", "]"),
    ("[", "-f", "$1", "]"),
    ("cat", "$1"),
    ("printf", "### cat %s\\nabsent or unreadable: %s\\n", "$1", "$1"),
    ("printf", "### command -v %s\\n", "$which_name"),
    ("command", "-v", "$which_name"),
    ("printf", "not found: %s\\n", "$which_name"),
    ("printf", "\\n==== %s ====\\n", "$1"),
    ("id", "-u"),
    ("printf", "unknown"),
    ("printf", "### SynAI single-host inventory\\n"),
    ("date", "-u", "+%Y-%m-%dT%H:%M:%SZ"),
    ("printf", "### start_utc=%s\\n", "$(date -u +%Y-%m-%dT%H:%M:%SZ)"),
    ("[", "$have_timeout", "=", "1", "]"),
    ("printf", "### probe_timeout=10s\\n"),
    ("printf", "### probe_timeout=none (timeout not found; probes are unbounded)\\n"),
    ("section", "1 Host identity"),
    ("date", "-u"),
    ("hostname",),
    ("cat_file", "/proc/sys/kernel/random/boot_id"),
    ("cat_file", "/etc/os-release"),
    ("uname", "-srvm"),
    ("id",),
    ("cat_file", "/proc/self/cgroup"),
    ("sh_run", "test -e /run/systemd/timesync/synchronized && echo synchronized || echo not-confirmed"),
    ("test", "-e", "/run/systemd/timesync/synchronized"),
    ("echo", "synchronized"),
    ("echo", "not-confirmed"),
    ("section", "2 Kernel features"),
    ("uname", "-r"),
    ("[", "-r", "$kconfig", "]"),
    (
        "grep",
        "-E",
        "^CONFIG_(MEMCG|MEMCG_SWAP|SWAP|TMPFS|CGROUP_PIDS|CGROUP_FREEZER|USER_NS|SECCOMP|SECCOMP_FILTER"
        "|SECURITY_YAMA|SECURITY_APPARMOR|SECURITY_SELINUX|SECURITY_LANDLOCK)=",
        "$kconfig",
    ),
    ("printf", "### grep CONFIG_ %s\\nabsent or unreadable: %s\\n", "$kconfig", "$kconfig"),
    ("cat_file", "$f"),
    ("section", "3 cgroup v2"),
    ("stat", "-fc", "%T", "/sys/fs/cgroup"),
    ("findmnt", "-no", "OPTIONS", "/sys/fs/cgroup"),
    ("cat_file", "$cg/cgroup.controllers"),
    ("cat_file", "$cg/cgroup.subtree_control"),
    ("cat_file", "$user_service/$f"),
    ("sh_run", "systemctl --no-pager --version | head -n 2"),
    ("systemctl", "--no-pager", "--version"),
    ("head", "-n", "2"),
    ("ls", "-1", "/var/lib/systemd/linger"),
    ("section", "4 Memory and reserves"),
    ("head", "-n", "20", "/proc/meminfo"),
    ("cat_file", "/proc/swaps"),
    (
        "systemctl", "--no-pager", "show", "ollama.service",
        "-p", "ActiveState", "-p", "MemoryCurrent", "-p", "MemoryPeak", "-p", "User",
    ),
    ("ps", "-C", "ollama", "-o", "pid=,user=,rss=,vsz=,args="),
    ("command", "-v", "curl"),
    ("curl",) + CURL_ARGS + ("http://127.0.0.1:11434/api/version",),
    ("curl",) + CURL_ARGS + ("http://127.0.0.1:11434/api/tags",),
    ("printf", "### curl\\nnot found: curl; local Ollama API probes skipped\\n"),
    ("section", "5 Identities and subordinate IDs"),
    ("id", "-un"),
    ("getent", "passwd", "$(id -un 2>/dev/null)"),
    ("sh_run", 'getent passwd | awk -F: -v OFS=: "\\$3 >= 1000 && \\$3 < 65534 {print \\$1, \\$3, \\$6, \\$7}"'),
    ("getent", "passwd"),
    ("awk", "-F:", "-v", "OFS=:", "\\$3 >= 1000 && \\$3 < 65534 {print \\$1, \\$3, \\$6, \\$7}"),
    ("cat_file", "/etc/subuid"),
    ("cat_file", "/etc/subgid"),
    ("ls", "-l", "/usr/bin/newuidmap", "/usr/bin/newgidmap"),
    ("command", "-v", "getcap"),
    ("getcap", "/usr/bin/newuidmap", "/usr/bin/newgidmap"),
    ("[", "-x", "/usr/sbin/getcap", "]"),
    ("/usr/sbin/getcap", "/usr/bin/newuidmap", "/usr/bin/newgidmap"),
    ("printf", "### getcap\\nnot found: getcap\\n"),
    ("section", "6 Process visibility"),
    ("findmnt", "-no", "OPTIONS", "/proc"),
    ("section", "7 Linux security modules"),
    ("cat_file", "/sys/kernel/security/lsm"),
    ("cat_file", "/sys/module/apparmor/parameters/enabled"),
    ("[", "-e", "/sys/fs/selinux/enforce", "]"),
    ("cat_file", "/sys/fs/selinux/enforce"),
    ("printf", "### cat /sys/fs/selinux/enforce\\nabsent: /sys/fs/selinux/enforce\\n"),
    ("sh_run", 'ls -1 /etc/apparmor.d 2>/dev/null | grep -iE "podman|crun|runc|containers|lxc|lxd|unpriv|userns"'),
    ("ls", "-1", "/etc/apparmor.d"),
    ("grep", "-iE", "podman|crun|runc|containers|lxc|lxd|unpriv|userns"),
    ("[", "-e", "/usr/share/containers/seccomp.json", "]"),
    ("ls", "-l", "/usr/share/containers/seccomp.json"),
    ("sha256sum", "/usr/share/containers/seccomp.json"),
    ("printf", "### ls -l /usr/share/containers/seccomp.json\\nabsent: /usr/share/containers/seccomp.json\\n"),
    ("section", "8 Container runtime installation"),
    (
        "which_each", "podman", "crun", "runc", "conmon", "netavark", "aardvark-dns", "pasta", "slirp4netns",
        "fuse-overlayfs", "catatonit", "tini", "newuidmap",
    ),
    ("crun", "--version"),
    ("runc", "--version"),
    ("conmon", "--version"),
    ("netavark", "--version"),
    ("pasta", "--version"),
    ("slirp4netns", "--version"),
    ("fuse-overlayfs", "--version"),
    ("command", "-v", "dpkg-query"),
    ("dpkg-query", "-W", DPKG_FORMAT) + PACKAGES,
    ("command", "-v", "rpm"),
    ("rpm", "-q") + PACKAGES,
    ("printf", "### package query\\nnot found: dpkg-query and rpm\\n"),
    ("[", "-r", "$f", "]"),
    ("[", "-f", "$f", "]"),
    ("sha256sum", "$f"),
    ("grep", "-v", "-E", "^[[:space:]]*(#|$)", "$f"),
    ("printf", "### %s\\nabsent or unreadable: %s\\n", "$f", "$f"),
    (
        "ls", "-ld", "$home_dir/.local/share/containers", "$home_dir/.local/share/containers/storage",
        "$runtime_dir/containers", "$runtime_dir/libpod",
    ),
    ("section", "9 Storage"),
    ("df", "-hT"),
    ("df", "-iT"),
    ("findmnt", "-rno", "TARGET,SOURCE,FSTYPE,OPTIONS", "-t", "ext4,xfs,btrfs,zfs,tmpfs,overlay,fuse.fuse-overlayfs"),
    ("findmnt", "-T", "$home_dir"),
    ("findmnt", "-T", "/var/lib"),
    ("findmnt", "-T", "/tmp"),
    ("ls", "-ld", "/tmp", "/var/tmp", "$home_dir"),
    ("lsblk", "-o", "NAME,SIZE,TYPE,FSTYPE,MOUNTPOINTS"),
    ("df", "-h", "$runtime_dir"),
    ("sh_run", "grep -h RuntimeDirectorySize /etc/systemd/logind.conf /etc/systemd/logind.conf.d/*.conf 2>/dev/null"),
    ("grep", "-h", "RuntimeDirectorySize", "/etc/systemd/logind.conf", "/etc/systemd/logind.conf.d/*.conf"),
    ("section", "10 LXD presence (observe only)"),
    ("which_each", "lxc", "lxd"),
    ("ls", "-ld", "/snap/lxd/current"),
    ("readlink", "/snap/lxd/current"),
    ("date", "-u", "+%Y-%m-%dT%H:%M:%SZ"),
    ("printf", "\\n### end_utc=%s\\n", "$(date -u +%Y-%m-%dT%H:%M:%SZ)"),
    ("printf", "### INVENTORY COMPLETE\\n"),
    ("exit", "0"),
)

INJECTIONS = (
    # (a) backtick inside a double-quoted string
    'printf \'%s\\n\' "`buildah images`"',
    # (b) nested double quote inside "$(...)"
    'printf \'%s\\n\' "$(printf "%s" x; buildah images)"',
    # (c) allowed commands with dangerous arguments
    "run curl -q -sS -D /tmp/h http://127.0.0.1:11434/api/tags",
    "run curl -q -sS -c /tmp/j http://127.0.0.1:11434/api/tags",
    "run curl -q -sS --trace /tmp/t http://127.0.0.1:11434/api/tags",
    "run curl -q -sS --json {} http://127.0.0.1:11434/api/tags",
    "run curl -q -sS --noproxy '*' --proto =http --max-time 5 -w '\\n' --unix-socket /run/x.sock http://127.0.0.1:11434/api/tags",
    "run rpm -q --eval '%(id)'",
    "run rpm -q --pipe sh podman",
    "run dpkg-query -W --admindir=/tmp podman",
    "sh_run 'getent passwd | awk -o /tmp/x -F: -v OFS=: \"{print}\"'",
    "sh_run 'getent passwd | awk -F: -v OFS=: -p /tmp/x \"{print}\"'",
    "sh_run 'getent passwd | awk -F: -v OFS=: -d/tmp/x \"{print}\"'",
    "sh_run 'getent passwd | awk -F: -v OFS=: -E /tmp/p'",
    "sh_run 'getent passwd | awk -F: -v OFS=: -i /tmp/x \"{print}\"'",
    "sh_run 'getent passwd | awk -F: -v OFS=: -l /tmp/x \"{print}\"'",
    "sh_run 'getent passwd | awk -F: -v OFS=: \"{@f()}\"'",
    # (d) assignments and export changing the environment
    "PATH=/tmp:$PATH",
    "LD_PRELOAD=/tmp/x.so run id",
    "run_status=0 run id",
    "export PATH=/tmp",
    "export LD_PRELOAD",
    'printf \'%s\' "${PATH:=/tmp}"',
    "for PATH in /tmp; do run id; done",
    # earlier findings
    'f() { "$@"; }; f podman info',
    "run timeout 5 podman info",
    "run docker ps",
    "run buildah images",
    "run skopeo inspect x",
    "run systemd-run true",
    "run lxd.lxc list",
    "run crun spec",
    "run sed -i s/a/b/ f",
    "run find / -delete",
    "run wget x",
    "run python3 -c 1",
    "run awk '{print > \"/tmp/x\"}' f",
    "sh_run 'awk \"{print \\$1 > 1}\" f'",
    "run curl -s http://127.0.0.1:11434/api/version",
    "run curl -q -sS http://example.invalid/",
    "run systemctl daemon-reload",
    "run rpm -e podman",
    "run getcap -r /",
    "run date -s 2020-01-01",
    "run hostname evil",
    "x=$(lsof)",
    'printf "%s" "$(nc -l 1)"',
    "sh -c id",
    "run sh -c id",
    'sh_run "id"',
    "`id`",
)


@unittest.skipUnless(SCRIPT.is_file(), "inventory script is not present")
class SingleHostInventoryTests(unittest.TestCase):
    def test_posix_sh_syntax(self) -> None:
        sh = shutil.which("sh")
        if sh is None:
            self.skipTest("sh is not available")
        result = subprocess.run([sh, "-n", str(SCRIPT)], capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_script_contains_no_forbidden_commands(self) -> None:
        self.assertEqual(scan(SCRIPT.read_text(encoding="utf-8")), [])

    def test_script_commands_are_all_allowlisted(self) -> None:
        text = SCRIPT.read_text(encoding="utf-8")
        self.assertEqual(allowlist_problems(text), [])
        found, _ = commands(text)
        self.assertGreater(len(found), 50)
        self.assertIn(("getent", "passwd"), {effective_command(c)[:2] for c in found if c.in_sh_run})

    def test_script_command_list_is_pinned(self) -> None:
        found, _ = commands(SCRIPT.read_text(encoding="utf-8"))
        self.assertEqual([effective_command(c) for c in found], list(EXPECTED_COMMANDS))

    def test_every_curl_invocation_starts_with_q(self) -> None:
        found, _ = commands(SCRIPT.read_text(encoding="utf-8"))
        curls = [effective_command(c) for c in found if effective_command(c)[:1] == ("curl",)]
        self.assertEqual(len(curls), 2)
        for curl in curls:
            self.assertEqual(curl[1], "-q", curl)

    def test_allowlist_refuses_injections_into_script(self) -> None:
        text = SCRIPT.read_text(encoding="utf-8")
        self.assertTrue(text.endswith("\nexit 0\n"))
        for injection in INJECTIONS:
            with self.subTest(injection=injection):
                self.assertNotEqual(allowlist_problems(injection), [])
                injected = text[: -len("exit 0\n")] + injection + "\nexit 0\n"
                self.assertNotEqual(allowlist_problems(injected), [])

    def test_script_header_and_completion_marker(self) -> None:
        text = SCRIPT.read_text(encoding="utf-8")
        lines = text.splitlines()
        self.assertEqual(lines[0], "#!/bin/sh")
        self.assertIn("set -u", lines)
        self.assertIn("LC_ALL=C", lines)
        self.assertIn("printf '### INVENTORY COMPLETE\\n'", lines)
        self.assertEqual(lines[-1], "exit 0")

    def test_scanner_refuses_forbidden_and_allows_listed_names(self) -> None:
        refused = [
            "sudo id",
            "run podman info",
            "x=$(podman ps)",
            "true && /usr/bin/lxc list",
            "if true; then lxd init; fi",
            "sh_run 'id | podman ps'",
            "command podman ps",
            'run "$b" --version',
            "rm -f /tmp/x",
            "date > /tmp/out",
            "date >> /dev/null",
            "run curl -X POST http://127.0.0.1:11434/api/pull",
            "run curl -sd x http://127.0.0.1/",
            "run curl -o /tmp/f http://127.0.0.1/",
            "run systemctl restart ollama.service",
            "run snap list",
        ]
        for sample in refused:
            with self.subTest(sample=sample):
                self.assertNotEqual(scan(sample), [])
        allowed = (
            "for f in podman lxc lxd crun; do command -v \"$f\"; done\n"
            "which_each lxc lxd\n"
            "run dpkg-query -W -f='${Package} ${Version} ${db:Status-Abbrev}\\n' podman uidmap\n"
            "sh_run 'ls -1 /etc/apparmor.d 2>/dev/null | grep -iE \"podman|lxc|lxd\"'\n"
            "run ls -ld /snap/lxd/current # sudo podman `x` in a comment\n"
            "printf '### %s\\n' \"$*\" >&2\n"
            "run curl -q -sS --noproxy '*' --proto =http --max-time 5 -w '\\n' http://127.0.0.1:11434/api/tags\n"
            "run systemctl --no-pager show ollama.service -p MemoryCurrent\n"
        )
        self.assertEqual(scan(allowed), [])
        self.assertEqual(allowlist_problems(allowed), [])


if __name__ == "__main__":
    unittest.main()
