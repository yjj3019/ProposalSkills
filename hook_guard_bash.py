#!/usr/bin/env python3
r"""Claude Code PreToolUse(Bash) hook: deny a short list of destructive commands.

This is a lexical guardrail, NOT a security boundary and not a sandbox. It tokenizes the command with shell quoting, splits
it on control operators (`;`, `&`, `&&`, `||`, `|`, parentheses, newlines), skips shell keywords (`if`, `then`, `do`, `!`...),
checks `$(...)`, backtick and `<(...)` substitutions (also inside double quotes), and denies:
  - `rm` with a recursive/force flag aimed at a broad target (/, ~, $HOME, ., ./, .., *, .*, a drive root, a top-level folder)
  - `git push --force` / `--force-with-lease` / `-f` / `+refspec` / `--delete` / `-d` / `:branch`, `git reset --hard`,
    `git clean -f`, `git checkout .|:/|-f`, `git switch -f`, `git restore .|:/`, `git stash drop|clear`, `git branch -D`,
    including abbreviated long options that Git accepts (`--forc`, `--har`)
  - a download piped or substituted into a shell (`curl ... | sh`, `bash <(curl ...)`, `eval $(curl ...)`)
  - the same commands wrapped in `bash -c '...'`, `sh -c "..."` or `eval ...` (the inner text is checked again)
  - `find` with `-delete` and no filter, `dd of=/dev/...`, `mkfs`, `shred`, `xargs rm -r`, `chmod/chown -R` or `mv` on a
    broad target, a redirect into /etc and similar system folders, a fork bomb, `format C:`, and PowerShell
    `Remove-Item -Recurse` on a broad target
  - a download piped into `python`/`node`/`perl`/`ruby`/`php` with no script, PowerShell `iwr ... | iex`, `-EncodedCommand`,
    `git filter-branch`, `git reflog expire`, `git gc --prune=now`, `find -exec rm|shred` without a filter, `tee` into a
    system folder, `rm -rf $PWD`
  - a variable assigned earlier in the same command and then used as the command or a target (`x=/; rm -rf $x`,
    `c=rm; $c -rf /`), text piped into a shell (`echo ... | sh`), base64 output piped into a shell or interpreter,
    PowerShell `Invoke-Expression` on base64 text, abbreviated `-Recurse` (`-r`, `-rec`), and Windows or environment
    targets (`C:\Windows`, `$env:USERPROFILE`, `%USERPROFILE%`)
It still cannot see a variable set in an earlier tool call or in the environment, a command assembled from pieces, a
script file written first and run later, or an interpreter one-liner (`python -c`) that deletes files. Real approval and
host permissions are required for external or destructive effects. Unparsable input is denied (fail closed).
A `Bash` matcher does not cover the separate PowerShell tool; add it to the matcher, as in the setup below.
`--force-with-lease` is denied on purpose: it is still a history rewrite on a shared branch, so the user decides.
Also denied: a recursive `rm` of `.git`, of a system folder at any depth (`/etc/nginx`, `/usr/local/bin`, `/var/lib/db`), of a
user profile or a folder directly under it (`/home/u1`, `C:/Users/u1`, `/c/Users/u1/Documents`), of the Windows
folders on any spelling of the drive (`C:\Windows`, `/c/Windows`, `/mnt/c/ProgramData`) and of `$USERPROFILE`; a command
behind `sudo -n`, `sudo -nu root`, `doas`, `pkexec`, `su -c '...'`, `time -o file`, `powershell -Command '...'` or
`cmd /c ...`; a download piped into `sudo -E bash` or `env bash`, or sourced with `. <(curl ...)`; and a reader or copy
command aimed at an environment secrets file (`cat .env`, `cp .env.local x`; templates such as `.env.example` pass).
A backslash-newline inside a word is joined before the check, as the shell does. Not denied: `git clean -n` (dry run),
`dd of=/dev/null`, `command -v mkfs.xfs` (a lookup, nothing runs) and `del /s /q build` (the switches are not targets).

Hook protocol: reads the hook JSON on stdin (`tool_input.command`). Exit 0 allows, exit 2 denies with the reason on stderr.

Opt-in setup (nothing is installed automatically), in .claude/settings.json:
  {"hooks": {"PreToolUse": [{"matcher": "Bash|PowerShell", "hooks": [{"type": "command", "command": "python hook_guard_bash.py"}]}]}}
Both tools pass the text to run in `tool_input.command`.
"""
from __future__ import annotations

import fnmatch
import json
import posixpath
import re
import shlex
import sys

OPERATOR_CHARS = "();<>|&\n"
REDIRECTS = {">", ">>", "<", "<<", "<<<", ">&", "<&", "&>", "&>>", ">|", "<>"}
SHELL_KEYWORDS = {"if", "then", "elif", "else", "while", "until", "do", "!"}
# `curl ... | sudo -E bash`, `| sudo -u root bash`, `| env bash`: the options of the wrapper must not hide the shell.
_ELEVATED = (r"(?:(?:sudo|doas|env)(?:\s+-\S+(?:\s+(?!(?:ba|z|da|k)?sh\b|python|node\b|perl\b|ruby\b|php\b|pwsh\b|powershell\b)"
             r"[^-\s|;&]\S*)?)*\s+)?")
PIPE_TO_SHELL = re.compile(
    r"\b(?:curl|wget)\b[^\n|]*\|\s*" + _ELEVATED + r"(?:ba|z|da|k)?sh\b"
    r"|\b(?:(?:ba|z|da|k)?sh|source|eval)\b[^\n]*(?:<\(|\$\(|`)\s*(?:curl|wget)\b"
    r"|(?:^|[\s;&|(])\.\s+<\(\s*(?:curl|wget)\b", re.I | re.M)
PIPE_TO_INTERPRETER = re.compile(r"\b(?:curl|wget)\b[^\n|]*\|\s*" + _ELEVATED + r"(?:python[0-9.]*|node|perl|ruby|php)(?:\s+-)?\s*(?:$|[;&])", re.I | re.M)
PS_DOWNLOAD_EXEC = re.compile(r"\b(?:iwr|irm|invoke-webrequest|invoke-restmethod)\b[^\n|]*\|\s*(?:iex|invoke-expression)\b"
                              r"|\b(?:iex|invoke-expression)\b[^\n]*\b(?:iwr|irm|invoke-webrequest|invoke-restmethod|downloadstring)\b", re.I)
SYSTEM_REDIRECT = re.compile(r"(?:^|\s)\d?>>?\s*/(?:etc|boot|bin|sbin|usr|lib|dev/(?!null\b|stderr\b|stdout\b|tty\b))", re.I)
BROAD = re.compile(r"^(?:/|/\*|\$\{?PWD\}?/?|\.|\./?|\.\.|\*|\.\*|\./\.\*|\./\*|\.\./\*|[A-Za-z]:[\\/]?|/[A-Za-z0-9._-]+/?"
                   r"|[A-Za-z]:[\\/][A-Za-z0-9._-]+[\\/]?"
                   r"|\$env:(?:HOMEDRIVE|SYSTEMDRIVE|SYSTEMROOT|WINDIR)(?:[\\/].*)?"
                   r"|%(?:HOMEDRIVE|SYSTEMDRIVE|SYSTEMROOT|WINDIR)%(?:[\\/].*)?)$", re.I)
# Every spelling of the user's own folder. It is rewritten to one path so the same depth rule applies to all of them:
# `~/proj/build` and `/home/u1/proj/build` are the same folder and used to get different answers.
HOME_PREFIX = re.compile(r"^(?:~|\$HOME|\$\{HOME\}|\$USERPROFILE|\$\{USERPROFILE\}|\$env:(?:USERPROFILE|HOME|HOMEPATH)"
                         r"|%(?:USERPROFILE|HOMEPATH)%)(?=/|$)", re.I)
ENCODED_EXEC = re.compile(r"\bbase64\b[^\n|]*\|\s*" + _ELEVATED + r"(?:(?:ba|z|da|k)?sh|python[0-9.]*|node|perl|ruby|php|pwsh|powershell)\b", re.I)
PS_ENCODED = re.compile(r"\b(?:iex|invoke-expression)\b[^\n]*frombase64string|frombase64string[^\n]*\|\s*(?:iex|invoke-expression)\b", re.I)
PIPE_TO_ANY_SHELL = re.compile(r"\|\s*" + _ELEVATED + r"(?:ba|z|da|k)?sh\s*(?:-s\b|-)?\s*(?:$|[;&|)])", re.I | re.M)
ASSIGNMENT = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)=(.*)", re.S)
# Each wrapper and the letters of its options that take a value. One shared list read `sudo -n rm -rf /` as
# `sudo -n <value>` and judged nothing: `-n` takes a value for nice and none for sudo.
WRAPPER_VALUE_LETTERS = {
    "sudo": "ughpCDRTUrt", "doas": "uC", "pkexec": "", "env": "uCS", "nice": "n", "ionice": "cnp", "timeout": "sk",
    "time": "of", "stdbuf": "ioe", "exec": "a", "command": "", "builtin": "", "nohup": "", "busybox": "", "setsid": "",
}
WRAPPERS = set(WRAPPER_VALUE_LETTERS)
WRAPPER_VALUE_LONG = {"--user", "--group", "--host", "--prompt", "--chdir", "--chroot", "--role", "--type", "--other-user",
                      "--close-from", "--command-timeout", "--signal", "--kill-after", "--output", "--format", "--unset"}
UPLOAD = re.compile(r"\b(?:curl|wget)\b[^\n|;&]*(?:\s-d\s*@|--data(?:-binary|-raw|-urlencode)?[ =]@|\s-F\s*\S*=@|\s-T\s|--upload-file|--post-file)", re.I)
SHELLS = {"bash", "sh", "zsh", "dash", "ksh"}
GIT_VALUE_OPTIONS = {"-C", "-c", "--git-dir", "--work-tree", "--namespace"}
FIND_FILTERS = {"-name", "-iname", "-path", "-ipath", "-regex", "-type", "-newer", "-mtime", "-mmin", "-size", "-empty", "-user"}
PS_REMOVE = {"remove-item", "ri", "rd", "rmdir", "del", "erase"}
# Commands that print or copy a file. The host's Read deny rule covers only its Read tool, so `cat .env` reached the same bytes.
ENV_READERS = {"cat", "bat", "less", "more", "head", "tail", "grep", "egrep", "fgrep", "rg", "sed", "awk", "gawk", "cut", "sort",
               "uniq", "tr", "od", "xxd", "hexdump", "strings", "base64", "nl", "tac", "rev", "diff", "cmp",
               "cp", "mv", "ln", "scp", "copy", "type", "gc", "get-content", "select-string", "sls"}
# These copy their operands into the last one. Only what they read counts: `cp .env.example .env` creates the file
# from its template and is how every project is set up; `cp .env /tmp/x` takes the secrets out.
ENV_COPIERS = {"cp", "mv", "ln", "scp", "copy"}
ENV_TEMPLATES = (".example", ".sample", ".template", ".dist", ".tpl")


def is_env_secret(word: str) -> bool:
    """`.env` or `.env.<name>` that is not a template, also when a pattern starting with a dot would match `.env`."""
    leaf = word.strip("\"'").replace("\\", "/").removeprefix("--file=").rsplit("/", 1)[-1].lower()
    if leaf.endswith(ENV_TEMPLATES):
        return False
    if leaf == ".env" or leaf.startswith(".env."):
        return True
    # `cat .e*` and `cat .en?` read the same file. Only a pattern with a literal leading dot: `cat *` matches no dotfile.
    return leaf.startswith(".") and any(ch in leaf for ch in "*?[") and fnmatch.fnmatchcase(".env", leaf)


DRIVE = r"(?:[A-Za-z]:|/(?:mnt/)?[A-Za-z])"  # C:, /c (Git Bash), /mnt/c (WSL)
# Folders whose contents are the system or somebody's whole profile. A build or temp folder deeper inside a profile
# (`C:/Users/u1/AppData/Local/Temp/x`, `/home/u1/project/build`) is routine and stays allowed: a guard that denies
# those gets switched off (design decision D04).
PROTECTED = re.compile(
    r"^(?:/(?:bin|sbin|boot|etc|root|usr|lib|lib64|proc|sys)(?:/.*)?"
    r"|/dev(?:/(?!shm/|null$|stdout$|stderr$|tty$).*)?"
    r"|/var/(?:lib|log|spool|mail|www|db|backups)(?:/.*)?"
    r"|/(?:home|Users)/[^/]+(?:/[^/]+)?"
    r"|/(?:opt|srv|mnt|media)/[^/]+"
    r"|" + DRIVE + r"/(?:Windows|Program Files(?: \(x86\))?|ProgramData)(?:/.*)?"
    r"|" + DRIVE + r"/Users(?:/[^/]+(?:/[^/]+)?)?"
    r"|(?:.*/)?\.git)$", re.I)


def is_broad(target: str, destination: bool = False) -> bool:
    """`destination`: the place a file is moved INTO. Putting a file in Documents or /opt/tool is routine, so only the
    older, narrower list applies there; deleting or moving such a folder itself is judged with the protected list."""
    flat = target.replace("\\", "/")
    if BROAD.match(flat) or BROAD.match(target):
        return True
    home = HOME_PREFIX.sub("/home/~", flat)
    if home != flat and re.fullmatch(r"/home/~(?:/\*?)?", home):
        return True  # the home folder itself, also as the place something is moved into
    trimmed = re.sub(r"^(?:\./)+", "", flat)  # `././*` and `./.git` name the same entries as `*` and `.git`
    trimmed = trimmed.rstrip("/") if len(trimmed) > 1 else trimmed
    if trimmed != flat and (BROAD.match(trimmed) or not trimmed):
        return True
    if re.fullmatch(r"\.\.(?:/\.\.)*(?:/\*)?", trimmed):
        return True
    if not destination:
        # `X/*` empties X and `X/sub/..` is X: judge the folder that is really named. Only for the protected list;
        # `/tmp/*` and `build/*` stay routine.
        named = HOME_PREFIX.sub("/home/~", trimmed)
        named = named[:-2] if named.endswith("/*") else named
        resolved = posixpath.normpath(named) if named.startswith("/") or re.match(r"[A-Za-z]:/", named) else named
        if PROTECTED.match(resolved) or (resolved != named and BROAD.match(resolved)):
            return True
    if not flat.startswith(("$", "~")) and "*" not in flat and flat:
        return bool(BROAD.match(posixpath.normpath(re.sub(r"/{2,}", "/", flat))))  # `//` and `/tmp/..` are the root
    return False


def expand_variables(word: str, variables: dict[str, str]) -> str:
    """Replace `$name` and `${name}` that were assigned earlier in the same command; unknown names stay as written."""
    return re.sub(r"\$(?:\{(\w+)\}|(\w+))", lambda m: variables.get(m.group(1) or m.group(2), m.group(0)), word)


def strip_wrappers(words: list[str]) -> list[str]:
    """Drop leading wrappers, their options and VAR=value words, so `nice -n 5 rm -rf /` is judged as `rm -rf /`."""
    words = [w for w in words if w not in {"(", ")", "{", "}"}]
    while words:
        head = words[0]
        if head in SHELL_KEYWORDS:
            words = words[1:]
        elif head.rsplit("/", 1)[-1] in WRAPPERS:
            head = head.rsplit("/", 1)[-1]
            words = words[1:]
            if head == "command" and words and re.fullmatch(r"-[pP]*[vV][pvV]*", words[0]):
                return []  # `command -v name` looks a name up; nothing runs
            letters = WRAPPER_VALUE_LETTERS[head]
            while words and words[0].startswith("-"):
                option = words[0]
                if option == "--":
                    words = words[1:]
                    break
                if option.startswith("--"):
                    takes_value = option in WRAPPER_VALUE_LONG
                else:  # `-nu root` takes the next word; an attached value (`-uroot`) does not
                    first_value = next((k for k, ch in enumerate(option[1:]) if ch in letters), None)
                    takes_value = first_value is not None and first_value == len(option) - 2
                words = words[2:] if takes_value else words[1:]
            if head == "timeout" and words and re.fullmatch(r"\d+[smhd]?", words[0]):
                words = words[1:]
        elif re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=.*", head):
            words = words[1:]
        else:
            break
    return words


def rm_denied(words: list[str]) -> str | None:
    flags = "".join(w.lstrip("-") for w in words if w.startswith("-") and not w.startswith("--"))
    long_flags = {w for w in words if w.startswith("--")}
    recursive = "r" in flags.lower() or "--recursive" in long_flags
    if not recursive:
        return None
    for target in (w for w in words if not w.startswith("-")):
        if is_broad(target):
            return f"recursive rm of broad target {target!r}"
    return None


def abbreviates(word: str, option: str, shortest: int) -> bool:
    """Git accepts a unique prefix of a long option, so `--forc` means `--force`."""
    return len(word) >= shortest and option.startswith(word)


def git_denied(words: list[str]) -> str | None:
    i = 1
    while i < len(words):
        word = words[i]
        if word in GIT_VALUE_OPTIONS:
            i += 2
            continue
        if word.startswith("-"):
            i += 1
            continue
        break
    if i >= len(words):
        return None
    sub, rest = words[i], words[i + 1:]
    short_f = any(re.fullmatch(r"-[a-zA-Z]*f[a-zA-Z]*", w) for w in rest)
    long_force = any(abbreviates(w, "--force", 5) or w.startswith("--force") for w in rest)
    if sub == "push" and (short_f or long_force or any(w.startswith("+") and len(w) > 1 for w in rest)):
        return "git push with force"
    if sub == "push" and any(abbreviates(w, "--mirror", 4) for w in rest):
        return "git push --mirror"
    if sub == "push" and (any(abbreviates(w, "--delete", 4) or re.fullmatch(r"-[a-zA-Z]*d[a-zA-Z]*", w) for w in rest)
                          or any(w.startswith(":") and len(w) > 1 for w in rest)):
        return "git push that deletes a remote branch"
    if sub == "reset" and any(abbreviates(w, "--hard", 4) for w in rest):
        return "git reset --hard"
    if sub == "clean" and (short_f or any(abbreviates(w, "--force", 3) for w in rest)):
        options = rest[:rest.index("--")] if "--" in rest else rest  # after `--` a word is a path, not a flag
        dry_run = any(abbreviates(w, "--dry-run", 3) or re.fullmatch(r"-[a-zA-Z]*n[a-zA-Z]*", w) for w in options)
        if not dry_run:
            return "git clean with force"
    if sub in {"checkout", "restore"} and any(w in {".", "./", "*", ":/", ":/*"} for w in rest):
        # `git restore --staged .` only takes files out of the index; the working tree keeps every change.
        index_only = sub == "restore" and any(w == "-S" or abbreviates(w, "--staged", 4) for w in rest) \
            and not any(w == "-W" or abbreviates(w, "--worktree", 3) or re.fullmatch(r"-[a-zA-Z]*W[a-zA-Z]*", w) for w in rest)
        if not index_only:
            return f"git {sub} that discards all working-tree changes"
    if sub == "add" and (short_f or long_force) and any(is_env_secret(w) for w in rest):
        return "git add --force of an environment secrets file"
    if sub in {"checkout", "switch"} and (short_f or long_force or any(abbreviates(w, "--discard-changes", 4) for w in rest)):
        return f"git {sub} that discards local changes"
    if sub == "stash" and rest[:1] and rest[0] in {"drop", "clear"}:
        return f"git stash {rest[0]} (unrecoverable)"
    if sub == "filter-branch":
        return "git filter-branch rewrites history"
    if sub == "reflog" and "expire" in rest:
        return "git reflog expire (unrecoverable)"
    if sub == "gc" and any(w.startswith("--prune") and "now" in w for w in rest):
        return "git gc --prune=now (unrecoverable)"
    if sub == "branch" and any(abbreviates(w, "--delete", 4) or re.fullmatch(r"-[a-zA-Z]*D[a-zA-Z]*", w) for w in rest):
        return "git branch -D"
    if sub == "branch" and short_f and any(re.fullmatch(r"-[a-zA-Z]*d[a-zA-Z]*", w) for w in rest):
        return "git branch -d with force"
    return None


def other_denied(name: str, words: list[str]) -> str | None:
    args = words[1:]
    flags = "".join(w.lstrip("-") for w in args if w.startswith("-") and not w.startswith("--"))
    targets = [w for w in args if not w.startswith("-")]
    broad = [t for t in targets if is_broad(t)]
    if name in ENV_READERS:
        read = args
        # With `-t DIR` every operand is a source.
        if name in ENV_COPIERS and len(targets) > 1 and not any(w == "-t" or w.startswith("--target-directory") for w in args):
            read = [w for w in args if w != targets[-1]] + ([] if targets.count(targets[-1]) == 1 else [targets[-1]])
        if any(is_env_secret(word) for word in read):
            return "reading an environment secrets file through the shell"
    if name == "gh" and targets[:2] == ["repo", "delete"]:
        return "gh repo delete (unrecoverable)"
    if name == "gh" and targets[:2] == ["pr", "merge"] and "--admin" in args:
        return "gh pr merge --admin bypasses the branch rules"
    if name in {"powershell", "pwsh"}:  # the text after -Command / -c is PowerShell: judge it again
        at = next((k for k, w in enumerate(args) if abbreviates(w.lower(), "-command", 2)), None)
        if at is not None and args[at + 1:]:
            return deny_reason(" ".join(args[at + 1:]))
    if name == "cmd" and args[:1] and args[0].lower() in {"/c", "/k"} and args[1:]:
        return deny_reason(" ".join(args[1:]))
    if name == "su":  # `su -c '...'`, `su root -c '...'`
        at = next((k for k, w in enumerate(args[:-1]) if w in {"-c", "--command"}), None)
        if at is not None:
            return deny_reason(args[at + 1])
    if name in SHELLS:  # `-c` may be clustered: `bash -lc`, `sh -ec`
        script_at = next((k for k, w in enumerate(args[:-1]) if re.fullmatch(r"-[A-Za-z]*c[A-Za-z]*", w)), None)
        if script_at is not None:
            return deny_reason(args[script_at + 1])
    if name == "kill":
        # The first option is the signal: `kill -1 1234` sends SIGHUP to one process. `kill -9 -1`, `kill -- -1`
        # and `kill 0` name every process.
        pids = list(args)
        if pids[:1] == ["-s"] or pids[:1] == ["-n"]:
            pids = pids[2:]
        elif pids and re.fullmatch(r"-(?:\d+|[A-Za-z][A-Za-z0-9+-]*)", pids[0]) and pids[0] != "--" and len(pids) > 1:
            pids = pids[1:]
        if any(w in {"-1", "0"} for w in pids if w != "--"):
            return "kill of every process"
    if name == "eval":
        return deny_reason(" ".join(args))
    if name == "find" and "-delete" in args and not FIND_FILTERS & set(args):
        return "find -delete without a filter"
    exec_at = next((k for k, w in enumerate(args) if w in {"-exec", "-execdir"}), None)
    if name == "find" and exec_at is not None and args[exec_at + 1:exec_at + 2]:
        runner = args[exec_at + 1].rsplit("/", 1)[-1]
        start = targets[0] if targets else "."
        if runner == "shred" or (runner == "rm" and (not FIND_FILTERS & set(args) or (is_broad(start) and start not in {".", "./"}))):
            return f"find -exec {runner} without a filter or from a broad start"
    if name == "tee" and any(re.match(r"/(?:etc|boot|bin|sbin|usr|lib)(?:/|$)", t) for t in targets):
        return "tee into a system folder"
    if name in {"powershell", "pwsh"} and any(w.lower() in {"-enc", "-ec", "-encodedcommand"} for w in args):
        return "encoded PowerShell command"
    if name == "dd" and any(w.startswith("of=/dev/") and w[3:] not in {"/dev/null", "/dev/stdout", "/dev/stderr"} for w in args):
        return "dd onto a device"
    if name.startswith("mkfs") or name == "shred":
        return f"{name} destroys data"
    if name in {"chmod", "chown", "chgrp"} and ("R" in flags or "--recursive" in args) and broad:
        return f"recursive {name} of broad target {broad[0]!r}"
    if name == "mv" and targets:
        # Moving a file into the current or parent folder is routine; moving such a folder is not.
        risky = [t for t in targets[:-1] if is_broad(t)]
        if is_broad(targets[-1], destination=True) and targets[-1] not in {".", "./", "..", "../"}:
            risky.append(targets[-1])
        if risky:
            return f"mv of broad target {risky[0]!r}"
    if name == "xargs" and "rm" in args and any(re.fullmatch(r"-[a-zA-Z]*[rR][a-zA-Z]*", w) for w in args):
        return "xargs rm -r (targets unknown)"
    if name in PS_REMOVE and any(w.lower() == "/s" or abbreviates(w.lower().split(":")[0], "-recurse", 2) for w in args):
        # `/s` and `/q` are cmd switches, not folders: `del /s /q build` deletes `build`.
        ps_broad = [t for t in targets if not re.fullmatch(r"/[A-Za-z?]", t) and is_broad(t)]
        if ps_broad:
            return f"recursive delete of broad target {ps_broad[0]!r}"
    if name == "format" and targets and re.fullmatch(r"[A-Za-z]:", targets[0]):
        return "format of a drive"
    return None


WINDOWS_PATH = re.compile(r"(?<![\w$%.])((?:[A-Za-z]:|%\w+%|\$env:\w+|\.{1,2})(?:\\[^\s\"';|&()<>]*)+)", re.I)


def simple_commands(command: str, inputs: list[str] | None = None) -> list[list[str]]:
    """Split on unquoted control operators. A redirect and its target stay out of the command's words.

    `inputs` collects the files read with `<`. They are taken here, after quoting is resolved, so the text
    `"cat < .env"` inside a commit message is not a redirect.
    """
    # POSIX quoting would read the backslashes of `C:\Windows` as escapes and merge them away.
    command = WINDOWS_PATH.sub(lambda m: m.group(1).replace("\\", "/"), command)
    lexer = shlex.shlex(command, posix=True, punctuation_chars=OPERATOR_CHARS)
    lexer.whitespace = " \t\r"
    lexer.whitespace_split = True
    lexer.commenters = ""  # a `#` must not hide the next line from the check
    commands: list[list[str]] = [[]]
    skip_next = False
    for token in lexer:
        if token in REDIRECTS:
            skip_next = token
        elif token and all(ch in OPERATOR_CHARS for ch in token):
            skip_next = False
            commands.append([])
        elif skip_next:
            if skip_next == "<" and inputs is not None:
                inputs.append(token)
            skip_next = False
        else:
            commands[-1].append(token)
    return [words for words in commands if words]


def substitutions(text: str) -> list[str]:
    """Bodies of `$(...)`, `<(...)`, `>(...)` and backticks that the shell would run; single quotes keep them literal."""
    found: list[str] = []
    i, quote = 0, ""
    while i < len(text):
        ch = text[i]
        if quote == "'":
            quote = "" if ch == "'" else quote
        elif ch == "\\":
            i += 1
        elif ch == '"':
            quote = "" if quote else '"'
        elif ch == "'" and not quote:
            quote = "'"
        elif ch == "`":
            end = text.find("`", i + 1)
            end = len(text) if end < 0 else end
            found.append(text[i + 1:end])
            i = end
        elif ch in "$<>" and text[i + 1:i + 2] == "(":
            depth, end = 1, i + 2
            while end < len(text) and depth:
                depth += {"(": 1, ")": -1}.get(text[end], 0)
                end += 1
            found.append(text[i + 2:end - 1 if depth == 0 else end])
            i = end - 1
        i += 1
    return found


def deny_reason(command: str) -> str | None:
    # The shell joins a backslash-newline before it splits words, so a command name split across lines is one word.
    command = re.sub(r"\\\r*\n", "", command)
    if PIPE_TO_SHELL.search(command):
        return "download piped into a shell"
    if PIPE_TO_INTERPRETER.search(command):
        return "download piped into an interpreter"
    if PS_DOWNLOAD_EXEC.search(command):
        return "PowerShell download executed with iex"
    if PS_ENCODED.search(command):
        return "PowerShell base64 text executed with iex"
    if ENCODED_EXEC.search(command):
        return "base64 output piped into a shell or interpreter"
    if PIPE_TO_ANY_SHELL.search(command):
        return "text piped into a shell"
    if SYSTEM_REDIRECT.search(command):
        return "redirect into a system folder"
    if UPLOAD.search(command):
        return "upload of a local file to a remote host"
    if ":(){" in command.replace(" ", ""):
        return "fork bomb"
    for inner in substitutions(command):
        reason = deny_reason(inner)
        if reason:
            return reason
    inputs: list[str] = []
    try:
        commands = simple_commands(command, inputs)
    except ValueError:
        return "command could not be parsed (unbalanced quote)"
    if any(is_env_secret(word) for word in inputs):
        return "reading an environment secrets file through the shell"
    variables: dict[str, str] = {}
    for words in commands:
        # Remember `name=value` words so `x=/; rm -rf $x` is judged as `rm -rf /`. Only this command text is
        # visible, so a variable set in an earlier call or in the environment stays unknown.
        for word in words[1:] if words[:1] == ["export"] else words:
            assignment = ASSIGNMENT.fullmatch(word)
            if not assignment:
                break
            variables[assignment.group(1)] = expand_variables(assignment.group(2), variables)
        words = [expand_variables(w, variables) for w in strip_wrappers(words)]
        if not words:
            continue
        name = words[0].replace("\\", "/").rsplit("/", 1)[-1].lower().removesuffix(".exe")
        reason = rm_denied(words[1:]) if name == "rm" else git_denied(words) if name == "git" else other_denied(name, words)
        if reason:
            return reason
    return None


def main(stdin=None) -> int:
    raw = (stdin or sys.stdin).read()
    try:
        command = json.loads(raw).get("tool_input", {}).get("command", "")
    except (ValueError, AttributeError, RecursionError):  # any other exit code than 2 lets the command run
        print("Blocked: hook input is not valid JSON", file=sys.stderr)
        return 2
    if not isinstance(command, str):
        print("Blocked: command is not text", file=sys.stderr)
        return 2
    try:
        reason = deny_reason(command)
    except RecursionError:
        reason = "command is nested too deeply to check"
    if reason:
        print(f"Blocked by hook_guard_bash.py: {reason}. Have the user run it, or approve it, themselves.", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
