"""⬆ Updates: what has a newer version, offered on a card; nothing is updated without a tap.

Checked once a day (rule "updates", action updates_check):
- Codex CLI (a standalone build in Ubuntu, which doesn't update itself): a release is offered once
  it has been out COOLDOWN_DAYS, so a broken or tampered release has time to be noticed. Claude
  Code and Antigravity update themselves and are left alone.
- The secretary itself: new commits on GitHub (origin/main) that this copy doesn't have.
- Termux's packages: once a month, how many updates are waiting. Only said, never offered on a
  button: a package update can move Python and stop the daemon, so it's done with the assistant.

One button updates everything the card offers (owner, 2026-12-22: "one button will update both or update
all", not one each, or the other is never offered again), and ⏰ Tomorrow brings the card back the next day.
The buttons (bin/automations update all|codex|secretary|remind) run in the background and say how it
went on a card:
- Codex: the official package for this phone is downloaded, checked against the SHA-256 GitHub
  publishes for it, unpacked next to the installed version, and ~/.local/bin's links switched to
  it. Then a real `codex exec` must answer and report its usage. If anything fails, the links go
  back to the old version (it's kept, never removed).
- The secretary: the new version's tests run first, on a separate copy (a git worktree in
  var/updates/next). Only if they all pass is this copy moved forward (fast-forward only, and only
  when it has no changes of its own), the daemon restarted and its log watched for WATCH_SECONDS.
  A code error in that time, or the daemon not running, moves it back and restarts it again.
"""

from __future__ import annotations

import fcntl
import json
import re
import shlex
import subprocess
import sys
import time
import urllib.request
from contextlib import contextmanager
from datetime import datetime, timezone

from .paths import ROOT, VAR, write_atomic

STATE = VAR / "updates.json"
LOG = VAR / "automations.log"
NEXT = VAR / "updates" / "next"
TESTS_OUT = VAR / "updates" / "last-tests.out"   # the new version's last test run, kept
COOLDOWN_DAYS = 3
SNOOZE_DAYS = 3
REMIND_HOURS = 20                             # ⏰ Tomorrow: the next daily look shows the card again
PACKAGES_DAYS = 30
WATCH_SECONDS = 300
TESTS_TIMEOUT = 1200
RELEASES = "https://api.github.com/repos/openai/codex/releases"
TARGET = "aarch64-unknown-linux-musl"
VERSION = re.compile(r"^\d+\.\d+\.\d+$")
LINKS = ("codex", "codex-code-mode-host")     # what ~/.local/bin links into the Codex package
# A Python error that means the code itself is broken (not a network or phone hiccup).
CODE_ERROR = re.compile(r"^(?:\w+\.)*(ImportError|ModuleNotFoundError|AttributeError|NameError|TypeError|"
                        r"SyntaxError|IndentationError|UnboundLocalError)\b", re.M)


# ---- state ------------------------------------------------------------------

def _load() -> dict:
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save(d: dict) -> None:
    write_atomic(STATE, json.dumps(d, ensure_ascii=False, indent=1))


@contextmanager
def _one_at_a_time():
    """Only one update runs at a time; a second tap while one runs does nothing."""
    VAR.mkdir(parents=True, exist_ok=True)
    with open(VAR / "updates.lock", "w") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            yield False
            return
        try:
            yield True
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def _newer(a: str, b: str) -> bool:
    return tuple(map(int, a.split("."))) > tuple(map(int, b.split(".")))


# ---- Codex ------------------------------------------------------------------

def _ubuntu(script: str, timeout: float) -> subprocess.CompletedProcess:
    from .assistant import UBUNTU
    return subprocess.run([*UBUNTU, 'export PATH="$HOME/.local/bin:$PATH"; ' + script],
                          capture_output=True, text=True, timeout=timeout)


def installed_codex() -> str:
    try:
        m = re.search(r"\d+\.\d+\.\d+", _ubuntu("codex --version", 60).stdout)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return m[0] if m else ""


def _release(tag: str = "latest", get=None) -> dict:
    url = f"{RELEASES}/latest" if tag == "latest" else f"{RELEASES}/tags/{tag}"
    if get:
        return get(url)
    req = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.load(r)


def codex_release(rel: dict) -> dict | None:
    """{"version", "published" (epoch), "url", "sha256"} of a stable release's package for this
    phone, or None (a pre-release, no package, or no published digest to check it against)."""
    m = re.fullmatch(r"rust-v(\d+\.\d+\.\d+)", str(rel.get("tag_name", "")))
    if not m or rel.get("prerelease") or rel.get("draft"):
        return None
    name = f"codex-package-{TARGET}.tar.gz"
    asset = next((a for a in rel.get("assets", []) if a.get("name") == name), None)
    digest = str((asset or {}).get("digest") or "")
    if not asset or not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
        return None
    url = str(asset.get("browser_download_url", ""))
    if not url.startswith("https://github.com/openai/codex/releases/download/"):
        return None
    try:
        published = datetime.fromisoformat(str(rel.get("published_at", "")).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None
    return {"version": m[1], "published": published, "url": url, "sha256": digest[7:]}


def codex_offer(installed: str, rel: dict, now: float) -> dict | None:
    """The release to offer: newer than what's installed and out COOLDOWN_DAYS already."""
    r = codex_release(rel)
    if not r or not installed or not _newer(r["version"], installed):
        return None
    if now - r["published"] < COOLDOWN_DAYS * 86400:
        return None
    return r


def install_script(r: dict) -> str:
    """The Ubuntu shell script that unpacks a checked package next to the installed one and
    switches the links; it prints OLD <link> <target> for each link it changed."""
    v = r["version"]
    assert VERSION.match(v) and re.fullmatch(r"[0-9a-f]{64}", r["sha256"])
    q = shlex.quote
    links = " ".join(LINKS)
    return f"""set -e
d="$HOME/.local/share/codex"; new="$d/{v}"; part="$d/.{v}.partial"
if [ ! -x "$new/bin/codex" ]; then
  rm -rf "$part" "$part.tar.gz"; mkdir -p "$part"
  curl -fsSL --retry 2 -o "$part.tar.gz" {q(r["url"])}
  echo {q(r["sha256"])}"  $part.tar.gz" | sha256sum -c --status -
  tar -xzf "$part.tar.gz" -C "$part"; rm -f "$part.tar.gz"
  "$part/bin/codex" --version | grep -q {q(v)}
  [ -e "$new" ] && mv "$new" "$d/.{v}.broken.$$"
  mv "$part" "$new"
fi
for f in {links}; do
  [ -x "$new/bin/$f" ] || continue
  t="$(readlink "$HOME/.local/bin/$f" || true)"
  case "$t" in "$d"/*) ;; *) continue ;; esac     # only a link into the Codex packages is ever switched
  echo "OLD $f $t"
  ln -sfn "$new/bin/$f" "$HOME/.local/bin/.$f.new"
  mv -Tf "$HOME/.local/bin/.$f.new" "$HOME/.local/bin/$f"
done
codex --version
"""


def restore_script(old: dict[str, str]) -> str:
    lines = ["set -e"]
    for f, target in old.items():
        if f in LINKS and "/.local/share/codex/" in target and "\n" not in target:
            lines.append(f'ln -sfn {shlex.quote(target)} "$HOME/.local/bin/.{f}.old" && '
                         f'mv -Tf "$HOME/.local/bin/.{f}.old" "$HOME/.local/bin/{f}"')
    return "\n".join(lines + ["codex --version"])


def _codex_works(version: str) -> tuple[bool, str]:
    """The new Codex answers a real prompt and reports its usage (what the secretary reads)."""
    from . import usage
    if installed_codex() != version:
        return False, "codex --version doesn't say the new version"
    if usage._codex_refusing():                  # out of allowance: a prompt can't be tried now
        ok = _ubuntu("codex exec --help >/dev/null", 60).returncode == 0
        return ok, "" if ok else "codex exec doesn't start"
    before = usage._load().get("tools", {}).get("Codex", {}).get("at", 0)
    usage._codex_probe()
    if usage._load().get("tools", {}).get("Codex", {}).get("at", 0) <= before:
        return False, "a test prompt got no answer, or its usage couldn't be read"
    return True, ""


def update_codex(notify, version: str = "", get=None) -> bool:
    try:
        rel = _release(f"rust-v{version}" if version else "latest", get)
    except (OSError, ValueError) as e:
        notify("⚠ Codex not updated", f"GitHub didn't answer ({e}). Nothing changed.")
        return False
    r = codex_release(rel)
    if not r:
        notify("⚠ Codex not updated", "No checked package for this phone in that release. Nothing changed.")
        return False
    was = installed_codex()
    try:
        out = _ubuntu(install_script(r), 1200)
    except (OSError, subprocess.TimeoutExpired) as e:
        out = subprocess.CompletedProcess([], 1, "", str(e))
    old = {m[1]: m[2] for m in re.finditer(r"^OLD (\S+) (\S+)$", out.stdout, re.M)}
    if out.returncode != 0:
        if old:
            _ubuntu(restore_script(old), 120)
        why = (out.stderr.strip().splitlines() or ["the download or its check failed"])[-1][:160]
        notify("⚠ Codex not updated", f"{why}. Codex {was} is still the one in use.")
        return False
    ok, why = _codex_works(r["version"])
    if not ok:
        _ubuntu(restore_script(old), 120)
        notify("⚠ Codex update undone", f"Codex {r['version']} was installed, but {why}. "
                                        f"Back on {was}; {r['version']} stays unpacked for a look.")
        return False
    st = _load()
    st["codex"] = {"version": r["version"], "previous": old, "at": time.time()}
    _save(st)
    notify("✅ Codex updated", f"{was} → {r['version']}. A test prompt answered and its usage reads fine. "
                              f"{was} is kept, in case it's needed again.")
    return True


# ---- the secretary itself ---------------------------------------------------

def _git(*args: str, timeout: float = 120) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, text=True, timeout=timeout)


def self_offer(fetch: bool = True) -> dict | None:
    """{"behind", "head", "commits": [subjects], "blocked": why it can't be a tap or ""}."""
    if fetch and _git("fetch", "-q", "origin", timeout=180).returncode != 0:
        return None
    behind = _git("rev-list", "--count", "HEAD..origin/main").stdout.strip()
    if not behind.isdigit() or int(behind) == 0:
        return None
    head = _git("rev-parse", "origin/main").stdout.strip()
    commits = _git("log", "--format=%s", "-n", "3", "HEAD..origin/main").stdout.splitlines()
    blocked = ""
    if _git("rev-parse", "--abbrev-ref", "HEAD").stdout.strip() != "main":
        blocked = "this copy isn't on main"
    elif _git("rev-list", "--count", "origin/main..HEAD").stdout.strip() != "0":
        blocked = "this copy has commits GitHub doesn't"
    elif _git("status", "--porcelain", "--untracked-files=no").stdout.strip():
        blocked = "this copy has changes not committed yet"
    return {"behind": int(behind), "head": head, "commits": commits, "blocked": blocked}


def _run_tests(sha: str) -> tuple[bool, str]:
    """The new version's tests, on a separate copy: nothing here changes until they pass."""
    subprocess.run(["git", "-C", str(ROOT), "worktree", "remove", "--force", str(NEXT)], capture_output=True)
    NEXT.parent.mkdir(parents=True, exist_ok=True)
    if _git("worktree", "add", "-q", "--detach", str(NEXT), sha).returncode != 0:
        return False, "couldn't make a copy to test"
    try:
        out = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "tests"], cwd=NEXT,
                             capture_output=True, text=True, timeout=TESTS_TIMEOUT)
        text = out.stderr + out.stdout
        try:                                       # the whole run, to see why later (the card has the names only)
            write_atomic(TESTS_OUT, text)
        except OSError:
            pass
        if out.returncode == 0:
            return True, (re.findall(r"^Ran (\d+) tests?", text, re.M) or ["?"])[-1]
        failed = re.findall(r"^(?:FAIL|ERROR): (\S+)", text, re.M)
        return False, (f"{len(failed)} test(s) fail: " + ", ".join(failed[:3])) if failed else "the tests didn't run"
    except subprocess.TimeoutExpired:
        return False, "the tests took too long"
    finally:
        _git("worktree", "remove", "--force", str(NEXT))


def code_errors(text: str) -> list[str]:
    """Lines in the daemon's log that say the code is broken, or that it stopped."""
    out = [m[0] for m in re.finditer(r"^.*daemon exited with.*$", text, re.M)]
    out += [line for line in text.splitlines() if CODE_ERROR.match(line)]
    return out


def _restart() -> None:
    subprocess.run([str(ROOT / "bin" / "automations"), "restart"], capture_output=True, timeout=280)


def _running() -> bool:
    out = subprocess.run([str(ROOT / "bin" / "automations"), "status"], capture_output=True, text=True,
                         timeout=60).stdout
    return out.startswith("running")


def update_self(notify, wait: float = WATCH_SECONDS, sleep=time.sleep) -> bool:
    offer = self_offer()
    if not offer:
        notify("✅ Secretary up to date", "Nothing new on GitHub.")
        return False
    if offer["blocked"]:
        notify("⚠ Secretary not updated", f"{offer['blocked'].capitalize()}: ask the assistant to bring it "
                                          "up to date. Nothing changed.")
        return False
    sha = offer["head"]                          # what's there now (checked again, never the button's word)
    ok, detail = _run_tests(sha)
    if not ok:
        notify("⚠ Secretary not updated", f"The new version's {detail}. Nothing changed; ask the assistant "
                                          "to look.")
        return False
    old = _git("rev-parse", "HEAD").stdout.strip()
    if _git("merge", "-q", "--ff-only", sha).returncode != 0:
        notify("⚠ Secretary not updated", "It couldn't move forward cleanly. Nothing changed.")
        return False
    start = LOG.stat().st_size if LOG.exists() else 0
    _restart()
    sleep(wait)
    try:
        with open(LOG, encoding="utf-8", errors="replace") as f:
            f.seek(start)
            new_log = f.read()
    except OSError:
        new_log = ""
    errors = code_errors(new_log)
    if errors or not _running():
        _git("reset", "-q", "--keep", old)
        _restart()
        why = errors[0][:160] if errors else "the daemon didn't keep running"
        notify("⚠ Secretary update undone", f"After the update: {why}. Back on the version before; the new one "
                                            "stays on GitHub. Ask the assistant to fix it.")
        return False
    st = _load()
    st["self"] = {"from": old, "to": sha, "at": time.time()}
    _save(st)
    notify("✅ Secretary updated", f"{offer['behind']} change(s): {detail} tests passed, then "
                                  f"{round(wait / 60)} minutes running with no errors.")
    return True


# ---- Termux packages --------------------------------------------------------

def packages_waiting(run=subprocess.run) -> int | None:
    """How many Termux packages have an update (refreshes the package lists only; installs nothing)."""
    try:
        if run(["apt-get", "update", "-qq"], capture_output=True, timeout=300).returncode != 0:
            return None
        out = run(["apt", "list", "--upgradable"], capture_output=True, text=True, timeout=120).stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    return sum("[upgradable from" in line for line in out.splitlines())


# ---- the card ---------------------------------------------------------------

def card(codex: dict | None, mine: dict | None, packages: int, installed: str) -> tuple[str, list[tuple[str, str]]]:
    """(text, [(label, update-subcommand)]) for the ⬆ Updates card."""
    lines, offered = [], []
    if codex:
        out = datetime.fromtimestamp(codex["published"], timezone.utc).astimezone().strftime("%-d %b")
        lines.append(f"Codex {installed} → {codex['version']} (out since {out}). ⬆ installs it next to the old "
                     "one and tries a prompt; if that fails, it goes back.")
        offered.append("codex")
    if mine:
        what = "; ".join(mine["commits"]) + ("; …" if mine["behind"] > len(mine["commits"]) else "")
        if mine["blocked"]:
            lines.append(f"Secretary: {mine['behind']} new change(s) ({what}), but {mine['blocked']}: "
                         "ask the assistant.")
        else:
            lines.append(f"Secretary: {mine['behind']} new change(s): {what}. ⬆ tests them first, then "
                         "watches it run for a few minutes; any error and it goes back.")
            offered.append("secretary")
    if packages:
        lines.append(f"Termux: {packages} package update(s) waiting. Do these with the assistant: one can move "
                     "Python and stop the secretary.")
    buttons = []
    if offered == ["codex", "secretary"]:       # one button for all of it, Codex first (the secretary restarts)
        buttons.append(("⬆ Update both", f"update all {codex['version']}"))
    elif offered == ["codex"]:
        buttons.append(("⬆ Update Codex", f"update codex {codex['version']}"))
    elif offered == ["secretary"]:
        buttons.append(("⬆ Update secretary", "update secretary"))
    if buttons:
        buttons.append(("⏰ Tomorrow", "update remind"))
    return "\n".join(lines), buttons


def check(post, now: float | None = None, get=None, packages=packages_waiting, record: bool = True) -> str:
    """The daily look. post(text, buttons) shows the card; returns its text ("" when nothing's new).
    record=False: only look (`update check`), so the real card still comes."""
    now = now or time.time()
    st = _load()
    save = _save if record else (lambda d: None)
    if st.get("snoozed", 0) > now:
        return ""
    installed = installed_codex()
    try:
        codex = codex_offer(installed, _release("latest", get), now) if installed else None
    except (OSError, ValueError):
        codex = None
    mine = self_offer()
    pkg = st.get("packages", {})
    if now - pkg.get("checked", 0) > PACKAGES_DAYS * 86400:
        count = packages()
        if count is not None:
            pkg = {"checked": now, "count": count, "said": False}
    waiting = pkg.get("count", 0) if not pkg.get("said") else 0
    text, buttons = card(codex, mine, waiting, installed)
    if not text:
        st["packages"] = pkg
        save(st)
        return ""
    key = json.dumps([codex and codex["version"], mine and mine["head"]])     # what makes it a new card
    reminded = st.pop("remind", False) and bool(buttons)                       # ⏰ Tomorrow: again, as it is
    if not waiting and not reminded and key == st.get("shown") and now - st.get("shown_at", 0) < SNOOZE_DAYS * 86400:
        st["packages"] = pkg
        save(st)
        return ""                                # the same card was up lately: not again every day
    if waiting:
        pkg["said"] = True                       # the packages line: once a month
    st.update(packages=pkg, shown=key, shown_at=now)
    save(st)
    post(text, buttons)
    return text


def remind(now: float | None = None) -> None:
    """⏰ Tomorrow: the card comes back at the next daily look after REMIND_HOURS, even if nothing changed."""
    st = _load()
    st["snoozed"] = (now or time.time()) + REMIND_HOURS * 3600
    st["remind"] = True
    _save(st)


def snooze(now: float | None = None) -> None:
    st = _load()
    st["snoozed"] = (now or time.time()) + SNOOZE_DAYS * 86400
    _save(st)
