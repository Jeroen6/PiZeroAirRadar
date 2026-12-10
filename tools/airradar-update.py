#!/usr/bin/env python3
"""Update the radar from GitHub: sudo airradar-update

The installer keeps a git checkout in /opt/pizeroairradar/src. This fetches
asks GitHub for the newest release tag (v1.2.3), or the newest commit on main
when the update channel is "alpha"; only when that is newer does it download,
test the new code, install it with
install.sh --app-only and checks that the radar keeps running. If the test or
the restart fails, the previous version is put back.

  sudo airradar-update               install the newest version, if there is one
  sudo airradar-update --check       only say whether there is a newer version
  sudo airradar-update --rollback    go back to the version before the last update
  sudo airradar-update --alpha       follow main (alpha) this time (--stable: release tags)
  sudo airradar-update --setup-key   make a read-only key for a private GitHub repo
"""
import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time

SRC = "/opt/pizeroairradar/src"
INSTALLED_VERSION = "/opt/pizeroairradar/app/airradar/VERSION"   # git describe, written by install.sh
ETC = "/etc/pizeroairradar"
CONFIG = f"{ETC}/config.json"
KEY = f"{ETC}/deploy_key"
KNOWN_HOSTS = f"{ETC}/known_hosts"
STATE_DIR = "/var/lib/pizeroairradar"
PREVIOUS = f"{STATE_DIR}/update-previous"      # commit before the last update
STATUS = f"{STATE_DIR}/update.json"             # last result, shown on the settings page
TAG_RE = re.compile(r"^v\d+(\.\d+)*$")


class Fail(Exception):
    pass


def say(msg):
    print(msg, flush=True)


def git_env():
    env = dict(os.environ)
    if os.path.exists(KEY):
        env["GIT_SSH_COMMAND"] = (f"ssh -i {KEY} -o IdentitiesOnly=yes -o BatchMode=yes "
                                  f"-o StrictHostKeyChecking=accept-new -o UserKnownHostsFile={KNOWN_HOSTS}")
    env["GIT_TERMINAL_PROMPT"] = "0"   # a private repo without a key fails instead of asking
    return env


def git(*args, check=True, timeout=120):
    r = subprocess.run(["git", "-C", SRC, "-c", f"safe.directory={SRC}", *args], env=git_env(),
                       capture_output=True, text=True, timeout=timeout)
    if check and r.returncode != 0:
        raise Fail(f"git {' '.join(args)}: {(r.stderr or r.stdout).strip()[-300:]}")
    return r.stdout.strip()


def read_config():
    try:
        with open(CONFIG, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def write_status(state, message, **extra):
    data = {"state": state, "message": message, "time": int(time.time()), **extra}
    try:
        os.makedirs(STATE_DIR, exist_ok=True)
        tmp = STATUS + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f)
        os.replace(tmp, STATUS)
    except OSError:
        pass


def describe(rev="HEAD"):
    return git("describe", "--tags", "--always", rev, check=False) or rev[:7]


def _git_error(e):
    msg = str(e)
    if any(k in msg for k in ("Authentication", "could not read Username", "Permission denied", "Repository not found")):
        return Fail("GitHub refused access. A private repository needs a key: sudo airradar-update --setup-key")
    return e


def fetch():
    """Download the new commits and tags (only called when there is something newer)."""
    say("Downloading from " + git("remote", "get-url", "origin"))
    try:
        git("fetch", "--quiet", "--tags", "--prune", "--force", "origin", timeout=300)
    except Fail as e:
        raise _git_error(e)


def version_key(tag):
    return tuple(int(n) for n in tag[1:].split("."))


def remote_tags():
    """{tag: commit} of the release tags on GitHub. Only lists refs (a few
    kilobytes): nothing is downloaded."""
    refs = {}
    try:
        out = git("ls-remote", "--tags", "origin", timeout=60)
    except Fail as e:
        raise _git_error(e)
    for line in out.splitlines():
        sha, ref = line.split("\t")
        name = ref[len("refs/tags/"):]
        peeled = name.endswith("^{}")
        name = name[:-3] if peeled else name
        if TAG_RE.match(name) and (peeled or name not in refs):
            refs[name] = sha   # an annotated tag's commit is the ^{} line
    return refs


def local_tags():
    out = git("for-each-ref", "--format=%(refname:short) %(objectname) %(*objectname)", "refs/tags", check=False)
    tags = {}
    for line in out.splitlines():
        parts = line.split()
        if parts and TAG_RE.match(parts[0]):
            tags[parts[0]] = parts[-1]   # the commit, also for annotated tags
    return tags


def installed_tag(head):
    """The release tag of the installed version: from the version install.sh
    wrote (it survives the tag being deleted here), else from the local tags."""
    try:
        with open(INSTALLED_VERSION, encoding="utf-8") as f:
            v = f.read().strip()
        if TAG_RE.match(v):
            return v
    except OSError:
        pass
    return next((t for t, c in local_tags().items() if c == head), None)


def sync_tags(remote):
    """Forget release tags that were deleted or moved on GitHub, so a withdrawn
    version is not taken for the current one."""
    for name, sha in local_tags().items():
        if remote.get(name) != sha:
            say(f"Tag {name} " + ("was deleted on GitHub" if name not in remote else "was moved on GitHub"))
            git("tag", "-d", name, check=False)


def remote_target(channel, tags):
    """(name, commit) of the newest version on the channel."""
    if channel == "alpha":
        try:
            out = git("ls-remote", "origin", "refs/heads/main", timeout=60)
        except Fail as e:
            raise _git_error(e)
        if not out:
            raise Fail("The repository has no main branch")
        rev = out.split()[0]
        return "main " + rev[:7], rev
    if not tags:
        raise Fail("No release yet (tags like v0.3.0). Use --alpha to follow the newest commit on main.")
    name = max(tags, key=version_key)
    return name, tags[name]


def is_newer(channel, name, rev, head_tag, tags):
    """head_tag: the release tag the installed commit had before sync_tags."""
    head = git("rev-parse", "HEAD")
    if rev == head:
        return False
    if channel == "alpha":
        known = subprocess.run(["git", "-C", SRC, "-c", f"safe.directory={SRC}", "cat-file", "-e", rev + "^{commit}"],
                               capture_output=True).returncode == 0
        if not known:
            return True    # a commit we have never downloaded
        return subprocess.run(["git", "-C", SRC, "-c", f"safe.directory={SRC}", "merge-base", "--is-ancestor",
                               rev, "HEAD"]).returncode != 0
    if head_tag and tags.get(head_tag) != head:
        return True        # the installed release was withdrawn or moved: go to the newest one
    current = git("describe", "--tags", "--abbrev=0", "--match", "v*", check=False)
    return not TAG_RE.match(current or "") or version_key(name) > version_key(current)


def service(prop):
    r = subprocess.run(["systemctl", "show", "-p", prop, "--value", "airradar.service"],
                       capture_output=True, text=True)
    return r.stdout.strip()


def self_test():
    """Run the new code for a few seconds without a screen."""
    say("Testing the new version")
    with tempfile.TemporaryDirectory() as tmp:
        env = dict(os.environ, PYTHONPATH=SRC, PYTHONDONTWRITEBYTECODE="1", SDL_AUDIODRIVER="dummy")
        try:
            r = subprocess.run([sys.executable, "-m", "airradar", "--headless", "--demo", "5", "--benchmark", "3",
                                "--web-port", "0", "--state", os.path.join(tmp, "state.json")],
                               env=env, cwd=tmp, capture_output=True, text=True, timeout=180)
        except subprocess.TimeoutExpired:
            raise Fail("the new version did not finish its test within 3 minutes")
    if r.returncode != 0 or "Benchmark" not in r.stdout:
        lines = [x for x in (r.stderr or r.stdout).strip().splitlines() if x.strip()]
        raise Fail("the new version failed its test: " + (lines[-1].strip()[:200] if lines else f"exit {r.returncode}"))
    # The settings page: every template file present and filled (they are not
    # used by the radar test above, which runs without the page).
    try:
        r = subprocess.run([sys.executable, "-c", "from airradar.web.pages import self_check; self_check()"],
                           env=env, cwd=SRC, capture_output=True, text=True, timeout=120)
    except subprocess.TimeoutExpired:
        raise Fail("the new settings page did not finish its test within 2 minutes")
    if r.returncode != 0:
        lines = [x for x in r.stderr.strip().splitlines() if x.strip()]
        raise Fail("the new settings page failed its test: " + (lines[-1].strip()[:200] if lines else f"exit {r.returncode}"))


def run_install():
    say("Installing")
    r = subprocess.run(["bash", os.path.join(SRC, "install.sh"), "--app-only"],
                       capture_output=True, text=True, timeout=900)
    sys.stdout.write(r.stdout)
    if r.returncode != 0:
        raise Fail("install.sh failed: " + (r.stderr or r.stdout).strip()[-300:])


def runs_after_restart(was_running, wait_s=30):
    if not was_running:
        return True
    say(f"Checking that the radar keeps running ({wait_s} s)")
    time.sleep(3)
    first = service("InvocationID")
    time.sleep(wait_s)
    return service("ActiveState") == "active" and service("InvocationID") == first


def switch_to(rev, name):
    """Check out rev, test, install, verify. Raises Fail after putting the old version back."""
    prev = git("rev-parse", "HEAD")
    was_running = service("ActiveState") == "active"
    git("checkout", "--quiet", "--force", "--detach", rev)
    try:
        self_test()
        run_install()
        if not runs_after_restart(was_running):
            raise Fail("the radar stopped running after the update")
    except Fail as e:
        say(f"{e}. Putting back {describe(prev)}")
        git("checkout", "--quiet", "--force", "--detach", prev)
        try:
            run_install()
        except Fail as e2:
            say(str(e2))
        raise Fail(f"{e}; kept {describe(prev)}")
    if prev != rev:
        with open(PREVIOUS, "w") as f:
            f.write(prev + "\n")
    return describe(prev)


def setup_key():
    os.makedirs(ETC, exist_ok=True)
    if not os.path.exists(KEY):
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "airradar-update (read-only)",
                        "-f", KEY], check=True)
    url = git("remote", "get-url", "origin")
    m = re.match(r"https://github\.com/([^/]+)/([^/]+?)(\.git)?/?$", url)
    if m:
        url = f"git@github.com:{m.group(1)}/{m.group(2)}.git"
        git("remote", "set-url", "origin", url)
    with open(KEY + ".pub") as f:
        pub = f.read().strip()
    page = "the repository on GitHub"
    m = re.match(r"git@github\.com:([^/]+)/(.+?)(\.git)?$", url)
    if m:
        page = f"https://github.com/{m.group(1)}/{m.group(2)}/settings/keys"
    say(f"""Add this key on {page}
(Add deploy key, any title, leave "Allow write access" OFF):

{pub}

Then test it with: sudo airradar-update --check""")


def main():
    p = argparse.ArgumentParser(description="Update PiZeroAirRadar from GitHub.")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--check", action="store_true", help="only report whether a newer version exists")
    g.add_argument("--rollback", action="store_true", help="go back to the version before the last update")
    g.add_argument("--setup-key", action="store_true", help="make a read-only deploy key for a private repo")
    p.add_argument("--alpha", "--main", dest="channel", action="store_const", const="alpha",
                   help="follow the newest commit on main (alpha)")
    p.add_argument("--stable", "--release", dest="channel", action="store_const", const="stable",
                   help="follow release tags (stable)")
    p.add_argument("--json", action="store_true", help="with --check: print the result as JSON")
    args = p.parse_args()

    if os.geteuid() != 0:
        sys.exit("Run as root: sudo airradar-update")
    if not os.path.isdir(os.path.join(SRC, ".git")):
        sys.exit(f"No git checkout in {SRC}. Run install.sh from a git clone of the repository first.")
    if args.setup_key:
        return setup_key()

    channel = args.channel or read_config().get("update_channel", "stable")
    channel = {"main": "alpha", "release": "stable"}.get(channel, channel)
    try:
        if args.rollback:
            try:
                with open(PREVIOUS) as f:
                    rev = f.read().strip()
            except OSError:
                raise Fail("Nothing to roll back to yet")
            write_status("running", f"Going back to {describe(rev)}")
            old = switch_to(rev, describe(rev))
            write_status("done", f"Went back from {old} to {describe()}", version=describe())
            say(f"Now running {describe()}")
            return 0

        say("Asking " + git("remote", "get-url", "origin"))
        head = git("rev-parse", "HEAD")
        head_tag = installed_tag(head)
        tags = remote_tags()
        sync_tags(tags)
        name, rev = remote_target(channel, tags)
        current = describe()
        newer = is_newer(channel, name, rev, head_tag, tags)
        if head_tag and tags.get(head_tag) != head:
            current = f"{head_tag} (withdrawn)"
            say(f"The installed release {head_tag} is no longer on GitHub")
        if args.check:
            if args.json:
                print(json.dumps({"current": current, "latest": name, "update": newer, "channel": channel}))
            else:
                say(f"Running {current}; newest {name} ({channel}): "
                    + ("update available, install with: sudo airradar-update"
                       + (f" --{args.channel}" if args.channel else "") if newer else "up to date"))
            return 10 if newer else 0
        if not newer:
            say(f"Up to date: {current}")
            write_status("done", f"Up to date: {current}", version=current)
            return 0
        say(f"Updating {current} -> {name}")
        write_status("running", f"Updating {current} to {name}")
        fetch()
        switch_to(rev, name)
        write_status("done", f"Updated {current} to {name}", version=name)
        say(f"Updated to {name}. Undo with: sudo airradar-update --rollback")
        return 0
    except Fail as e:
        if args.check and args.json:
            print(json.dumps({"error": str(e), "channel": channel}))
            return 1
        write_status("failed", str(e))
        say(f"Update failed: {e}")
        return 1
    except subprocess.TimeoutExpired as e:
        write_status("failed", f"timed out: {e.cmd[0]}")
        say(f"Update failed: timed out ({e.cmd[0]})")
        return 1


if __name__ == "__main__":
    sys.exit(main())
