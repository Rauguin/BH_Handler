#!/usr/bin/env python3
"""
BH_Handler - session manager for BloodHound CE (Kali package or Docker Compose).

Each "session" is an independent pair (BloodHound's PostgreSQL database + Neo4j
graph). Keep several domains/engagements apart for as long as you want, and
switch between them without touching BloodHound by hand.

Usage:
  BH_Handler.py [--docker|--local] [--compose-file PATH] <command> [args]

Commands:
  up                    # start the services and RESUME the active session
  new   <name> [desc]   # create a CLEAN (empty) session and switch to it
  clean                 # wipe the LIVE databases (unnamed) -> clean scratch
  use   <name>          # switch to a saved session (loads its data)
  list                  # list all sessions (marks the active one)
  save  [name]          # save the current state to disk (active session, or a name)
  del   <name>          # delete a saved session
  rename <a> <b>        # rename a session
  stop                  # stop the BloodHound services
  status                # backend, services and active session
  view  <name>          # open a disposable COPY of a saved session side by side (Docker)
  view  [--stop [name]] # list the open views / close one (or all of them)

Backends:
  --local               Kali package (`apt install bloodhound`): local
                        systemd/neo4j/bhapi. Elevates itself with sudo. Reads
                        /etc/bhapi/bhapi.json and /etc/neo4j/neo4j.conf.
  --docker              official SpecterOps docker-compose (services app-db,
                        graph-db, bloodhound). No root needed, only access to
                        the Docker daemon (`docker` group).
  --compose-file PATH   BloodHound compose file (implies --docker).

Backend selection: the default is --local. Docker is only used when you pick it:
  1. flag --docker / --local / --compose-file
  2. environment BH_BACKEND=docker|local (and BH_COMPOSE_FILE=PATH)
  3. ~/.bloodhound-sessions/config.json (written when you pass a flag;
     to go back to the default: --local)

If something is missing (BloodHound, first-time setup, Docker, compose file),
the error comes with the commands to copy and paste.

Views: `view` always runs on Docker, whatever the main backend is. Each view is
its own compose project (own containers, volumes and ports, from 8081 up), so it
runs next to the main instance: two BloodHounds on the same screen, e.g. to
compare an old collection with a new one. A view is a copy: nothing is saved
back to the session, and closing it deletes it. Each one takes about 3.5 GB of RAM.

Sessions have the same format on both backends (pg.dump + neo4j_data.tar.gz).
Each backend has its own active session (active.local / active.docker).
"""

import hashlib
import json
import os
import pwd
import re
import shlex
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from abc import ABC, abstractmethod
from datetime import datetime
from functools import cached_property
from pathlib import Path

# colors
R, B   = "\033[0m", "\033[1m"
RED    = "\033[1;31m"
GRN    = "\033[1;32m"
YLW    = "\033[1;33m"
CYN    = "\033[1;36m"
ORG    = "\033[1;38;5;208m"     # orange (256-color palette): sessions with a view running

DEVNULL = subprocess.DEVNULL


def info(msg): print(f"{GRN}[*]{R} {msg}")
def warn(msg): print(f"{YLW}[!]{R} {msg}")
def err(msg):  print(f"{RED}[x]{R} {msg}", file=sys.stderr)


def report(msg, fix=None):
    """Print an error. `fix` = ready-made lines for the user to copy and paste."""
    err(msg)
    if fix:
        print("\n  To fix it, copy and paste:\n", file=sys.stderr)
        for line in fix:
            print(f"    {line}", file=sys.stderr)
        print(file=sys.stderr)


def die(msg, fix=None):
    """Fatal error: report it (with the lines to fix it, when given) and leave."""
    report(msg, fix)
    sys.exit(1)


class Fixable(RuntimeError):
    """A failure the user can solve: `fix` = ready-made lines to copy and paste (see die)."""

    def __init__(self, msg, fix):
        super().__init__(msg)
        self.fix = fix


# how to call this script from any directory (used in the suggested commands)
SELF = f"python3 {shlex.quote(os.path.abspath(__file__))}"
COMPOSE_URL = ("https://raw.githubusercontent.com/SpecterOps/BloodHound/main/"
               "examples/docker-compose/docker-compose.yml")


# ------------------------------------------------------------------ utilities
def out(cmd, env=None):
    """Run and return stdout (str), swallowing errors."""
    try:
        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=DEVNULL, text=True, env=env)
    except FileNotFoundError:
        return ""
    return p.stdout.strip()


def run(cmd, check=False, **kw):
    return subprocess.run(cmd, check=check, **kw)


def stderr_tail(p, n=5):
    """Last lines of a command's stderr (accepts bytes or str)."""
    e = p.stderr or ""
    if isinstance(e, bytes):
        e = e.decode(errors="replace")
    return "\n".join("    " + line for line in e.strip().splitlines()[-n:])


def real_user():
    return os.environ.get("SUDO_USER") or os.environ.get("USER") or "root"


def real_home():
    try:
        return Path(pwd.getpwnam(real_user()).pw_dir)
    except KeyError:
        return Path.home()


def http_up(url, timeout=2):
    """True if something answers HTTP at `url` (any status counts)."""
    try:
        urllib.request.urlopen(url, timeout=timeout)
        return True
    except urllib.error.HTTPError:
        return True
    except (urllib.error.URLError, OSError, ValueError):
        return False


def wait_http(url, tries, delay):
    for _ in range(tries):
        if http_up(url):
            return True
        time.sleep(delay)
    return False


def open_browser(url):
    opener = shutil.which("xdg-open") or shutil.which("wslview")
    if not opener:
        return
    ru = os.environ.get("SUDO_USER")
    cmd = ["runuser", "-u", ru, "--", opener, url] if ru and os.geteuid() == 0 else [opener, url]
    try:
        subprocess.Popen(cmd, stdout=DEVNULL, stderr=DEVNULL)
    except OSError:
        pass


# ------------------------------------------------------------------ data area
BASE = SESS_DIR = LOG_F = CONFIG_F = None
BACKENDS = ("local", "docker")


def init_paths():
    global BASE, SESS_DIR, LOG_F, CONFIG_F
    BASE     = real_home() / ".bloodhound-sessions"
    SESS_DIR = BASE / "sessions"
    LOG_F    = BASE / "logs" / "bhapi.log"
    CONFIG_F = BASE / "config.json"
    SESS_DIR.mkdir(parents=True, exist_ok=True)
    LOG_F.parent.mkdir(parents=True, exist_ok=True)
    # give ownership back to the real user (in case we created them as root)
    try:
        pw = pwd.getpwnam(real_user())
        for p in (BASE, SESS_DIR, LOG_F.parent):
            os.chown(p, pw.pw_uid, pw.pw_gid)
    except (KeyError, PermissionError):
        pass


def session_path(name):
    return SESS_DIR / name


def valid_name(name):
    return bool(name) and "/" not in name and not name.startswith(".")


def active_file(backend):
    # each backend has its own live database, so each one has its own active session
    return BASE / f"active.{backend}"


def active_session(backend):
    f = active_file(backend)
    return (f.read_text().strip() or None) if f.exists() else None


def set_active(backend, name):
    if name is None:
        active_file(backend).unlink(missing_ok=True)
    else:
        active_file(backend).write_text(name)
    chown_real(BASE)


def active_markers():
    """Every active-session marker: one per backend, plus the single `active`
    file written by older versions (until a backend adopts it)."""
    return [f for f in (*map(active_file, BACKENDS), BASE / "active") if f.exists()]


def adopt_legacy_active(backend):
    """Older versions wrote a single `active` file, without saying which backend it was for."""
    legacy = BASE / "active"
    if legacy.exists() and not active_file(backend).exists():
        legacy.rename(active_file(backend))


def chown_real(*paths):
    try:
        pw = pwd.getpwnam(real_user())
    except KeyError:
        return
    for p in paths:
        for root, dirs, files in os.walk(p):
            for d in (root, *(os.path.join(root, x) for x in dirs + files)):
                try:
                    os.chown(d, pw.pw_uid, pw.pw_gid)
                except (PermissionError, FileNotFoundError):
                    pass


def load_user_config():
    try:
        return json.loads(CONFIG_F.read_text())
    except (OSError, json.JSONDecodeError):
        return {}


def save_user_config(cfg):
    CONFIG_F.write_text(json.dumps(cfg, indent=2) + "\n")
    chown_real(CONFIG_F)


# =================================================================== backends
class Backend(ABC):
    """Primitives the commands need. Neo4j must be STOPPED for
    snapshot/restore/clean; PostgreSQL must be UP for dump/restore."""

    name = "?"
    needs_root = False
    url = "http://127.0.0.1:8080"

    @abstractmethod
    def check(self): ...

    @abstractmethod
    def ensure_postgres(self): ...

    @abstractmethod
    def start_app(self):
        """Start Neo4j + BloodHound (PostgreSQL must already be up)."""

    @abstractmethod
    def stop_app(self):
        """Stop BloodHound + Neo4j, leaving PostgreSQL up."""

    @abstractmethod
    def stop_all(self): ...

    @abstractmethod
    def pg_recreate_empty(self): ...

    @abstractmethod
    def _pg_query(self, db, sql):
        """Run `sql` on `db` and return the output. Raises RuntimeError when it
        cannot connect: "empty answer" and "could not ask" are different things."""

    def pg_db_exists(self):
        return self._pg_query(
            "postgres", f"SELECT 1 FROM pg_database WHERE datname='{self.pg_db}';") == "1"

    def _require_readable_dump(self, listing, src):
        """`listing` = result of `pg_restore --list`. Called BEFORE dropping the live database."""
        if listing.returncode != 0:
            raise RuntimeError(f"The dump {src} is corrupted or came from a newer PostgreSQL; "
                               f"nothing was changed.\n{stderr_tail(listing)}")

    def _check_restore(self, restore):
        """pg_restore exits 1 even on harmless errors, so it is only fatal when
        nothing was restored; otherwise show the error instead of swallowing it."""
        if restore.returncode == 0:
            return
        tables = self._pg_query(self.pg_db, "SELECT count(*) FROM pg_tables "
                                "WHERE schemaname NOT IN ('pg_catalog', 'information_schema');")
        if tables == "0":
            raise RuntimeError(f"pg_restore failed and the database was left empty:\n{stderr_tail(restore)}")
        warn(f"pg_restore finished with errors (rc={restore.returncode}); the database has "
             f"{tables} tables. Last messages:")
        print(stderr_tail(restore), file=sys.stderr)

    @abstractmethod
    def pg_dump_to(self, dest: Path): ...

    @abstractmethod
    def pg_restore_from(self, src: Path): ...

    @abstractmethod
    def neo4j_snapshot_to(self, dest: Path): ...

    @abstractmethod
    def neo4j_restore_from(self, src: Path): ...

    @abstractmethod
    def neo4j_clean_graph(self): ...

    @abstractmethod
    def status_lines(self):
        """List of (label, value) pairs for `status`."""

    def login_hint(self):
        return "Default login: admin / admin"

    stop_note = ""


# ---------------------------------------------------------------- local (Kali)
class LocalBackend(Backend):
    name = "local"
    needs_root = True
    stop_note = " (PostgreSQL stays up for other uses)"

    PG_SUPER   = "postgres"                     # PostgreSQL system user
    NEO4J_CONF = Path("/etc/neo4j/neo4j.conf")
    NEO4J_HTTP = "http://localhost:7474/"
    BHAPI_BIN  = "./bhapi"
    BHAPI_USER = "_bloodhound"
    BHAPI_PROC = "bhapi"                        # process name (comm) for pkill -x
    BHAPI_CONF = Path("/etc/bhapi/bhapi.json")
    BHAPI_DIRS = ("/usr/lib/bloodhound/bin", "/usr/share/bloodhound/bin")

    # from nothing to BloodHound running; [1:] = first-time setup only (package already installed)
    INSTALL = [
        "sudo apt update && sudo apt install -y bloodhound",
        "sudo bloodhound-setup",
        "# the setup opens http://localhost:7474 : log in with neo4j / neo4j and set a new password.",
        '# then write that password to "neo4j" -> "secret" in this file:',
        f"sudoedit {BHAPI_CONF}",
        f"{SELF} up",
    ]

    def __init__(self):
        # fallbacks; overwritten by BloodHound's own files
        self.pg_db       = "bloodhound"
        self.pg_owner    = "_bloodhound"
        self.pg_password = "bloodhound"
        self.pg_port     = "5432"               # port bhapi connects to
        self.bhapi_dir   = self.BHAPI_DIRS[0]
        self.neo4j_data  = Path("/etc/neo4j/data")
        self._load_config()

    # ------------------------------------------------------------ config
    def _load_config(self):
        try:
            db = json.loads(self.BHAPI_CONF.read_text()).get("database", {})
            self.pg_db       = db.get("database", self.pg_db)
            self.pg_owner    = db.get("username", self.pg_owner)
            self.pg_password = db.get("secret", self.pg_password)
            addr = db.get("addr", "")
            if ":" in addr:
                self.pg_port = addr.rsplit(":", 1)[1]
        except (json.JSONDecodeError, OSError):
            pass
        self.neo4j_data = self._detect_neo4j_data()
        for cand in self.BHAPI_DIRS:
            if Path(cand, "bhapi").exists():
                self.bhapi_dir = cand
                break

    def _detect_neo4j_data(self):
        """Find the Neo4j data directory from neo4j.conf."""
        data_val, home = None, Path("/usr/share/neo4j")
        try:
            lines = self.NEO4J_CONF.read_text().splitlines()
        except OSError:
            lines = []
        for line in lines:
            line = line.strip()
            if line.startswith("#") or "=" not in line:
                continue
            k, v = (x.strip() for x in line.split("=", 1))
            if k in ("server.directories.data", "dbms.directories.data"):
                data_val = v
            elif k in ("server.directories.neo4j_home", "dbms.directories.neo4j_home"):
                home = Path(v)
        if data_val:
            p = Path(data_val)
            return p if p.is_absolute() else home / p
        for c in (Path("/etc/neo4j/data"), Path("/var/lib/neo4j/data"), home / "data"):
            if c.exists():
                return c
        return Path("/etc/neo4j/data")

    def check(self):
        missing = [b for b in ("neo4j", "pg_lsclusters", "runuser", "psql") if not shutil.which(b)]
        if not Path(self.bhapi_dir, "bhapi").exists():
            missing.append("bhapi")
        if missing:
            die(f"The BloodHound Kali package is not installed (missing: {', '.join(missing)}).",
                fix=[*self.INSTALL, "", f"# rather run BloodHound in Docker?  {SELF} --docker up"])
        self.pg_cluster()       # no cluster on bhapi's port: stop here (before sudo)

    # -------------------------------------------------------- PostgreSQL
    def pg_clusters(self):
        """[(version, cluster, port, status)] for every PostgreSQL cluster."""
        rows = (line.split() for line in out(["pg_lsclusters", "--no-header"]).splitlines())
        return [tuple(cols[:4]) for cols in rows if len(cols) >= 4]

    def pg_cluster(self):
        """The cluster BloodHound connects to: the one on the port from bhapi.json.
        After a pg_upgradecluster there are two, and the old one (which moved
        to another port) is still the first in the list."""
        clusters = self.pg_clusters()
        for cl in clusters:
            if cl[2] == self.pg_port:
                return cl
        found = ", ".join(f"{v}/{n} (port {p})" for v, n, p, _ in clusters) or "none"
        die(f"BloodHound connects to PostgreSQL on port {self.pg_port} ({self.BHAPI_CONF}), "
            f"but no cluster uses that port. Clusters found: {found}.",
            fix=["pg_lsclusters",
                 '# point "database" -> "addr" to the port of the cluster that holds the BloodHound database:',
                 f"sudoedit {self.BHAPI_CONF}"])

    @cached_property
    def pg_cluster_id(self):
        ver, cluster = self.pg_cluster()[:2]
        return f"{ver}/{cluster}"

    def _as_pg(self, args, **kw):
        """Run a PostgreSQL command as the database's system user, on BloodHound's
        cluster: --cluster picks the port AND the binary of the right version."""
        return run(["runuser", "-u", self.PG_SUPER, "--",
                    args[0], "--cluster", self.pg_cluster_id, *args[1:]], **kw)

    def _pg_query(self, db, sql):
        p = self._as_pg(["psql", "-d", db, "-tAc", sql],
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        if p.returncode != 0:
            raise RuntimeError(f"Could not query PostgreSQL (cluster {self.pg_cluster_id}):\n"
                               f"{stderr_tail(p)}")
        return p.stdout.strip()

    def _pg_refresh_collation(self):
        """Refresh the collation version on the system databases and on bloodhound.

        After a glibc upgrade (e.g. 2.42 -> 2.43), PostgreSQL refuses to create
        databases from templates whose collation version is outdated."""
        for db in ("template1", "template0", "postgres", self.pg_db):
            if db == self.pg_db and not self.pg_db_exists():
                continue
            if db == "template0":
                self._as_pg(["psql", "-d", "postgres", "-c",
                             "ALTER DATABASE template0 ALLOW_CONNECTIONS = true;"],
                            stdout=DEVNULL, stderr=DEVNULL)
            self._as_pg(["psql", "-d", db, "-c",
                         f"ALTER DATABASE \"{db}\" REFRESH COLLATION VERSION;"],
                        stdout=DEVNULL, stderr=DEVNULL)
            if db == "template0":
                self._as_pg(["psql", "-d", "postgres", "-c",
                             "ALTER DATABASE template0 ALLOW_CONNECTIONS = false;"],
                            stdout=DEVNULL, stderr=DEVNULL)

    def ensure_postgres(self):
        ver, cluster, port, status = self.pg_cluster()
        if status != "online":
            info(f"Starting PostgreSQL cluster {ver}/{cluster} (port {port})")
            run(["pg_ctlcluster", ver, cluster, "start"])
        for _ in range(30):
            if run(["pg_isready", "-p", port], stdout=DEVNULL, stderr=DEVNULL).returncode == 0:
                if self._pg_query("postgres", f"SELECT 1 FROM pg_roles WHERE rolname='{self.pg_owner}';") != "1":
                    die(f"PostgreSQL has no '{self.pg_owner}' user: BloodHound's first-time setup was never run.",
                        fix=self.INSTALL[1:])
                self._pg_refresh_collation()
                return
            time.sleep(0.5)
        warn("PostgreSQL did not answer pg_isready in time (carrying on anyway).")

    def _pg_kill_connections(self):
        self._as_pg(["psql", "-d", "postgres", "-c",
                     f"SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                     f"WHERE datname='{self.pg_db}' AND pid<>pg_backend_pid();"],
                    stdout=DEVNULL, stderr=DEVNULL)

    def _pg_set_password(self):
        self._as_pg(["psql", "-d", self.pg_db, "-c",
                     f"ALTER USER \"{self.pg_owner}\" WITH PASSWORD '{self.pg_password}';"],
                    stdout=DEVNULL, stderr=DEVNULL)

    def _pg_drop_create(self):
        self._pg_kill_connections()
        self._as_pg(["dropdb", "--if-exists", self.pg_db], stdout=DEVNULL, stderr=DEVNULL)
        self._as_pg(["createdb", "-O", self.pg_owner, self.pg_db], check=True)

    def pg_recreate_empty(self):
        """Drop and recreate the database empty; bhapi migrates the schema on its next boot."""
        self._pg_drop_create()
        self._pg_set_password()

    def pg_dump_to(self, dest: Path):
        with open(dest, "wb") as f:
            p = self._as_pg(["pg_dump", "-Fc", self.pg_db], stdout=f)
        if p.returncode != 0:
            raise RuntimeError("pg_dump failed")

    def pg_restore_from(self, src: Path):
        with open(src, "rb") as f:
            self._require_readable_dump(
                self._as_pg(["pg_restore", "--list"], stdin=f, stdout=DEVNULL, stderr=subprocess.PIPE), src)
        self._pg_drop_create()
        with open(src, "rb") as f:
            restore = self._as_pg(["pg_restore", "--no-owner", f"--role={self.pg_owner}", "-d", self.pg_db],
                                  stdin=f, stdout=DEVNULL, stderr=subprocess.PIPE)
        self._pg_set_password()
        self._check_restore(restore)

    # ------------------------------------------------------------- Neo4j
    def neo4j_running(self):
        p = run(["neo4j", "status"], stdout=subprocess.PIPE, stderr=DEVNULL, text=True)
        return p.returncode == 0 and "is running" in (p.stdout or "")

    def _neo4j_start(self):
        if not self.neo4j_running():
            info("Starting Neo4j")
            run(["neo4j", "start"])
        if not wait_http(self.NEO4J_HTTP, 120, 0.5):
            warn("Neo4j HTTP did not answer in time (carrying on anyway).")

    def _neo4j_stop(self):
        if self.neo4j_running():
            info("Stopping Neo4j")
            run(["neo4j", "stop"])
            for _ in range(60):
                if not self.neo4j_running():
                    break
                time.sleep(0.5)

    def neo4j_snapshot_to(self, dest: Path):
        """tar.gz of the WHOLE data directory (Neo4j must be stopped)."""
        run(["tar", "czf", str(dest), "-C", str(self.neo4j_data), "."], check=True)

    def neo4j_restore_from(self, src: Path):
        st = self.neo4j_data.stat()
        for child in self.neo4j_data.iterdir():
            if child.is_dir() and not child.is_symlink():
                shutil.rmtree(child)
            else:
                child.unlink()
        run(["tar", "xzf", str(src), "-C", str(self.neo4j_data)], check=True)
        run(["chown", "-R", f"{st.st_uid}:{st.st_gid}", str(self.neo4j_data)])

    def neo4j_clean_graph(self):
        """Delete only the `neo4j` graph, keeping the `system` db (authentication)."""
        for sub in ("databases/neo4j", "transactions/neo4j"):
            p = self.neo4j_data / sub
            if p.exists():
                shutil.rmtree(p)

    # ------------------------------------------------------------- bhapi
    def bhapi_running(self):
        return run(["pgrep", "-x", self.BHAPI_PROC], stdout=DEVNULL).returncode == 0

    @classmethod
    def live_url(cls):
        """URL of the instance while bhapi is running, else None (no root, no config needed)."""
        return cls.url if out(["pgrep", "-x", cls.BHAPI_PROC]) else None

    def _bhapi_start(self):
        if self.bhapi_running():
            info("bhapi is already running")
            return
        info("Starting bhapi (this can take a while...)")
        logf = open(LOG_F, "ab")
        subprocess.Popen(["runuser", "-u", self.BHAPI_USER, "--", self.BHAPI_BIN],
                         cwd=self.bhapi_dir, stdout=logf, stderr=logf, start_new_session=True)
        if not wait_http(self.url, 180, 1):
            warn(f"bhapi did not answer at {self.url} in time. Check the log: {LOG_F}")

    def _bhapi_stop(self):
        if self.bhapi_running():
            info("Stopping bhapi")
            run(["pkill", "-x", self.BHAPI_PROC])
            for _ in range(30):
                if not self.bhapi_running():
                    break
                time.sleep(0.5)

    # ----------------------------------------------------------- services
    def start_app(self):
        self._neo4j_start()
        self._bhapi_start()

    def stop_app(self):
        self._bhapi_stop()
        self._neo4j_stop()

    def stop_all(self):
        self.stop_app()

    def status_lines(self):
        ver, cluster, port, status = self.pg_cluster()
        return [
            ("PostgreSQL", f"{ver}/{cluster} port {port} [{status}]  (db={self.pg_db})"),
            ("Neo4j", f"{'running' if self.neo4j_running() else 'stopped'}  (data={self.neo4j_data})"),
            ("bhapi", "running" if self.bhapi_running() else "stopped"),
        ]


# ------------------------------------------------------------- Docker Compose
class DockerBackend(Backend):
    name = "docker"
    needs_root = False
    stop_note = " (containers stopped; volumes kept)"

    SVC_PG    = "app-db"
    SVC_NEO4J = "graph-db"
    SVC_BH    = "bloodhound"
    GRAPH_DIRS = ("databases/neo4j", "transactions/neo4j")     # the graph, without the `system` db

    def __init__(self, compose_file: Path, project=None, env=None):
        self.compose_file = compose_file
        # project/env are only given for views: one more instance of the same compose file
        self.dc = ["docker", "compose", *(["-p", project] if project else []), "-f", str(compose_file)]
        self.env = {**os.environ, **env} if env else None
        self.project = project or compose_file.parent.name
        self.pg_user = self.pg_db = "bloodhound"
        self.neo4j_volume = f"{self.project}_neo4j-data"
        self.ports = []                         # host ports the project publishes (set by check)
        self._images_ok = False                 # set by pull_missing, so it only looks once per run
        self.retry = f"{SELF} --docker up"      # what to run again after applying a fix

    def _dc(self, *args, **kw):
        kw.setdefault("env", self.env)
        return run(self.dc + list(args), **kw)

    def check(self):
        if not shutil.which("docker"):
            die("Docker is not installed.",
                fix=["sudo apt update && sudo apt install -y docker.io docker-compose",
                     "sudo systemctl enable --now docker",
                     "sudo usermod -aG docker $USER",
                     "newgrp docker",
                     self.retry,
                     "",
                     "# not on Kali/Debian? https://docs.docker.com/engine/install/"])
        p = run(["docker", "info"], stdout=DEVNULL, stderr=subprocess.PIPE, text=True)
        if p.returncode != 0:
            if "permission denied" in p.stderr.lower():
                die("Your user is not allowed to use Docker.",
                    fix=["sudo usermod -aG docker $USER", "newgrp docker", self.retry])
            die("The Docker service is not running.",
                fix=["sudo systemctl enable --now docker", self.retry])
        if run(["docker", "compose", "version"], stdout=DEVNULL, stderr=DEVNULL).returncode != 0:
            die("The `docker compose` plugin is missing.",
                fix=["sudo apt update && sudo apt install -y docker-compose", self.retry])
        p = self._dc("config", "--format", "json",
                     stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        if p.returncode != 0:
            die(f"`docker compose config` failed for {self.compose_file}:\n{p.stderr.strip()}")
        cfg = json.loads(p.stdout)
        self.project = cfg.get("name", self.project)
        svcs = cfg.get("services", {})
        missing = {self.SVC_PG, self.SVC_NEO4J, self.SVC_BH} - set(svcs)
        if missing:
            die(f"The compose file lacks the expected services: {', '.join(sorted(missing))} "
                f"(use the official SpecterOps docker-compose).")

        env = svcs[self.SVC_PG].get("environment") or {}
        if isinstance(env, list):
            env = dict(e.split("=", 1) for e in env if "=" in e)
        self.pg_user = env.get("POSTGRES_USER") or "postgres"
        self.pg_db   = env.get("POSTGRES_DB") or self.pg_user

        for port in svcs[self.SVC_BH].get("ports") or []:
            if isinstance(port, dict) and int(port.get("target", 0)) == 8080 and port.get("published"):
                host = port.get("host_ip") or "127.0.0.1"
                if host in ("0.0.0.0", "::"):
                    host = "127.0.0.1"
                self.url = f"http://{host}:{port['published']}"
        self.ports = [int(port["published"]) for svc in svcs.values() for port in svc.get("ports") or []
                      if isinstance(port, dict) and port.get("published")]

        for v in svcs[self.SVC_NEO4J].get("volumes") or []:
            if isinstance(v, dict) and v.get("target") == "/data":
                src = v.get("source", "")
                if v.get("type") == "volume":
                    self.neo4j_volume = (cfg.get("volumes", {}).get(src) or {}).get(
                        "name", f"{self.project}_{src}")
                else:
                    self.neo4j_volume = src

    # -------------------------------------------------------- PostgreSQL
    def _pg_exec(self, args, **kw):
        return self._dc("exec", "-T", self.SVC_PG, *args, **kw)

    def _pg_query(self, db, sql):
        p = self._pg_exec(["psql", "-U", self.pg_user, "-d", db, "-tAc", sql],
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        if p.returncode != 0:
            raise RuntimeError(f"Could not query PostgreSQL (service {self.SVC_PG}):\n"
                               f"{stderr_tail(p)}")
        return p.stdout.strip()

    def ensure_postgres(self):
        self.pull_missing()     # no network on the first run: stop here, with the lines to fix it
        if self._dc("up", "-d", "--wait", self.SVC_PG).returncode != 0:
            die(f"Could not start the {self.SVC_PG} service.")

    def pg_recreate_empty(self):
        """Drop and recreate the database empty; BloodHound migrates the schema on its next boot."""
        self._pg_exec(["dropdb", "-U", self.pg_user, "--if-exists", "--force", self.pg_db],
                      stdout=DEVNULL, stderr=DEVNULL)
        if self._pg_exec(["createdb", "-U", self.pg_user, "-O", self.pg_user, self.pg_db]).returncode != 0:
            raise RuntimeError("createdb failed")

    def pg_dump_to(self, dest: Path):
        with open(dest, "wb") as f:
            p = self._pg_exec(["pg_dump", "-U", self.pg_user, "-Fc", self.pg_db], stdout=f)
        if p.returncode != 0:
            raise RuntimeError("pg_dump failed")

    def pg_restore_from(self, src: Path):
        with open(src, "rb") as f:
            self._require_readable_dump(
                self._pg_exec(["pg_restore", "--list"], stdin=f, stdout=DEVNULL, stderr=subprocess.PIPE), src)
        self.pg_recreate_empty()
        with open(src, "rb") as f:
            restore = self._pg_exec(["pg_restore", "-U", self.pg_user, "--no-owner", "--no-acl",
                                     f"--role={self.pg_user}", "-d", self.pg_db],
                                    stdin=f, stdout=DEVNULL, stderr=subprocess.PIPE)
        self._check_restore(restore)

    # ------------------------------------------------------------- Neo4j
    def _neo4j_volume_sh(self, script, backup_dir=None, readonly=False):
        """Run `sh -c script` in a throwaway graph-db container with the same
        /data volume mounted (graph-db must be stopped)."""
        args = ["run", "--rm", "--no-deps", "-T", "--entrypoint", "sh"]
        if backup_dir:
            args += ["-v", f"{backup_dir}:/backup" + (":ro" if readonly else "")]
        args += [self.SVC_NEO4J, "-c", script]
        if self._dc(*args, stdout=DEVNULL).returncode != 0:
            raise RuntimeError(f"Neo4j volume operation failed: {script}")

    def neo4j_snapshot_to(self, dest: Path):
        f = shlex.quote(f"/backup/{dest.name}")
        self._neo4j_volume_sh(
            f"tar czf {f} -C /data . && chown {os.getuid()}:{os.getgid()} {f}",
            backup_dir=dest.parent.resolve())

    def neo4j_restore_from(self, src: Path):
        f = shlex.quote(f"/backup/{src.name}")
        self._neo4j_volume_sh(
            f"find /data -mindepth 1 -delete && tar xzf {f} -C /data "
            f"&& chown -R \"$(stat -c %u:%g /data)\" /data",
            backup_dir=src.parent.resolve(), readonly=True)

    def neo4j_clean_graph(self):
        self._neo4j_volume_sh("rm -rf /data/databases/neo4j /data/transactions/neo4j")

    def neo4j_restore_graph_from(self, src: Path):
        """Restore ONLY the graph from a session tarball, keeping this instance's own
        `system` db. The password lives there, so a session saved on another install
        (e.g. the Kali package) opens with the password this instance already has."""
        f = shlex.quote(f"/backup/{src.name}")
        dirs = " ".join(f"/data/{d}" for d in self.GRAPH_DIRS)
        members = " ".join(f"./{d}" for d in self.GRAPH_DIRS)
        self._neo4j_volume_sh(
            f"o=$(stat -c %u:%g /data) && rm -rf {dirs} "
            f"&& tar xzf {f} -C /data {members} && chown -R \"$o\" {dirs}",
            backup_dir=src.parent.resolve(), readonly=True)

    # ----------------------------------------------------------- services
    def pull_missing(self):
        """Download the images the project still lacks, with the progress on screen. Only the
        missing ones, one by one: `docker compose pull` would also refresh the others and
        could bring a newer BloodHound (`latest`) without anyone asking for it."""
        if self._images_ok:
            return
        images = out(self.dc + ["config", "--images"], env=self.env).split()
        missing = [i for i in images
                   if run(["docker", "image", "inspect", i], stdout=DEVNULL, stderr=DEVNULL).returncode != 0]
        if missing:
            info(f"Downloading {len(missing)} image(s), first time only: {', '.join(missing)}")
        for image in missing:
            if run(["docker", "pull", image]).returncode != 0:
                names, archive = " ".join(missing), "bloodhound-images.tar.gz"
                raise Fixable(
                    f"Could not download the BloodHound image {image} (`docker pull` failed; "
                    "its own error is right above).",
                    fix=["# most of the time this machine cannot reach the internet: no DNS, or a route problem",
                         "# (for instance a VPN or a lab network that took over the default route). Check it:",
                         "getent hosts registry-1.docker.io || echo 'no DNS / no internet on this machine'",
                         "ip route show default",
                         "# if `sudo apt update` fails as well, it is this machine's network or route, not Docker:",
                         "sudo apt update",
                         "# once those work, run it again:",
                         self.retry,
                         "",
                         "# no internet here at all? On a machine that has it:",
                         f'for i in {names}; do docker pull "$i"; done',
                         f"docker save {names} | gzip > {archive}",
                         "# copy that file to this machine and then:",
                         f"docker load -i {archive}",
                         self.retry])
        self._images_ok = True

    def init_databases(self):
        """First start of a brand-new project: both databases come up once, so that Neo4j
        creates its own `system` db (with the password from the compose file), and then
        Neo4j stops again so the graph can be written. BloodHound itself is not started."""
        if self._dc("up", "-d", "--wait", self.SVC_PG, self.SVC_NEO4J).returncode != 0:
            raise RuntimeError(f"Could not start the {self.SVC_PG} / {self.SVC_NEO4J} services.")
        self._dc("stop", self.SVC_NEO4J, stderr=DEVNULL)

    def destroy(self):
        """Remove the whole project: containers, network and volumes."""
        cmd = self.dc if self.compose_file.is_file() else ["docker", "compose", "-p", self.project]
        p = run(cmd + ["down", "-v", "--remove-orphans"], env=self.env,
                stdout=DEVNULL, stderr=subprocess.PIPE, text=True)
        if p.returncode != 0:
            raise RuntimeError(f"Could not remove the compose project {self.project}:\n{stderr_tail(p)}")
        # without the compose file `down` cannot name the volumes: sweep them by label
        left = out(["docker", "volume", "ls", "-q", "--filter",
                    f"label=com.docker.compose.project={self.project}"]).split()
        if left:
            run(["docker", "volume", "rm", *left], stdout=DEVNULL, stderr=DEVNULL)

    def start_app(self):
        info("Starting containers (this can take a while...)")
        if self._dc("up", "-d", "--wait").returncode != 0:
            warn("`docker compose up --wait` reported a failure; check `docker compose logs`.")
        if not wait_http(self.url, 180, 1):
            warn(f"BloodHound did not answer at {self.url} in time. "
                 f"Check: docker compose -f {self.compose_file} logs {self.SVC_BH}")

    def stop_app(self):
        info("Stopping bloodhound + graph-db")
        self._dc("stop", self.SVC_BH, self.SVC_NEO4J, stderr=DEVNULL)

    def stop_all(self):
        info("Stopping all containers")
        self._dc("stop", stderr=DEVNULL)

    def login_hint(self):
        logs = out(self.dc + ["logs", "--no-log-prefix", "--tail", "500", self.SVC_BH], env=self.env)
        pw = [l.split(":", 1)[1].strip(" #") for l in logs.splitlines()
              if "Initial Password Set To:" in l]
        if pw:
            return f"Login: admin / {pw[-1]}"
        return f"Login: admin (initial password: docker compose -f {self.compose_file} logs {self.SVC_BH})"

    def _ps(self):
        raw = out(self.dc + ["ps", "-a", "--format", "json"], env=self.env)
        try:
            rows = json.loads(raw) if raw.startswith("[") else [
                json.loads(l) for l in raw.splitlines() if l.strip()]
        except json.JSONDecodeError:
            rows = []
        return {r.get("Service"): r for r in rows}

    def live_url(self):
        """URL of the BloodHound container while it is running, else None (works without check())."""
        row = self._ps().get(self.SVC_BH) or {}
        if row.get("State") != "running":
            return None
        for pub in row.get("Publishers") or []:
            if pub.get("TargetPort") == 8080 and pub.get("PublishedPort"):
                host = pub.get("URL") or "127.0.0.1"
                if host in ("0.0.0.0", "::"):
                    host = "127.0.0.1"
                return f"http://{host}:{pub['PublishedPort']}"
        return self.url

    def status_lines(self):
        ps = self._ps()
        lines = [("Compose", str(self.compose_file)), ("Project", self.project)]
        for svc in (self.SVC_PG, self.SVC_NEO4J, self.SVC_BH):
            r = ps.get(svc)
            if not r:
                state = "no container"
            else:
                state = r.get("State", "?")
                if r.get("Health"):
                    state += f" ({r['Health']})"
            lines.append((svc, state))
        lines.append(("Neo4j volume", self.neo4j_volume))
        lines.append(("PG db/user", f"{self.pg_db} / {self.pg_user}"))
        return lines


# ---------------------------------------------------------- backend selection
COMPOSE_NAMES = ("docker-compose.yml", "docker-compose.yaml", "compose.yml", "compose.yaml")


def is_bh_compose(p: Path):
    try:
        return p.is_file() and "specterops/bloodhound" in p.read_text(errors="ignore")
    except OSError:
        return False


def find_compose_file():
    """Look for a BloodHound compose file walking up from the CWD (and in
    ./bloodhound), then in ~/bloodhound and ~/.config/bloodhound."""
    cwd = Path.cwd()
    dirs = [x for d in (cwd, *cwd.parents) for x in (d, d / "bloodhound")]
    home = real_home()
    dirs += [home / "bloodhound", home / ".config" / "bloodhound"]
    for d in dirs:
        for n in COMPOSE_NAMES:
            if is_bh_compose(d / n):
                return d / n
    return None


def parse_global_flags(argv):
    backend, compose, rest = None, None, []
    it = iter(argv)
    for a in it:
        if a in ("--docker", "--local"):
            backend = a[2:]
        elif a == "--compose-file":
            compose = next(it, None)
            if not compose:
                die("--compose-file needs a path")
        elif a.startswith("--compose-file="):
            compose = a.split("=", 1)[1]
        else:
            rest.append(a)
    if compose and backend is None:
        backend = "docker"
    if compose and backend == "local":
        die("--compose-file only makes sense with --docker")
    return backend, compose, rest


def locate_compose(compose, retry, retry_with_path):
    """Path of BloodHound's compose file: the one given, or the one found on disk.
    `retry` / `retry_with_path` = how to run the command again, shown when there is none."""
    compose = compose or find_compose_file()
    if not compose:
        die("Could not find BloodHound's docker-compose file (looked from this directory "
            "upwards, in ~/bloodhound and in ~/.config/bloodhound).",
            fix=["mkdir -p ~/bloodhound",
                 f"curl -L -o ~/bloodhound/docker-compose.yml {COMPOSE_URL}",
                 f"{SELF} {retry}",
                 "",
                 f"# already have the file somewhere else?  {SELF} --compose-file PATH {retry_with_path}"])
    compose = Path(compose).expanduser().resolve()
    if not compose.is_file():
        die(f"compose file does not exist: {compose}")
    return compose


def resolve_backend(flag, compose_flag):
    cfg = load_user_config()
    # local is the default; docker is only used when the user picks it (flag, variable or saved config)
    choice = flag or os.environ.get("BH_BACKEND") or cfg.get("backend") or "local"
    compose = compose_flag or os.environ.get("BH_COMPOSE_FILE") or cfg.get("compose_file")

    if choice not in ("docker", "local"):
        die(f"invalid backend: {choice!r} (use docker or local)")

    if choice == "docker":
        compose = locate_compose(compose, "--docker up", "up")
        backend = DockerBackend(compose)
    else:
        backend = LocalBackend()

    if flag:
        cfg["backend"] = choice
        if choice == "docker":
            cfg["compose_file"] = str(compose)
        save_user_config(cfg)
    return backend


def main_instance_url(backend):
    """URL of the main instance of `backend` if its BloodHound is running right now, else
    None. Read-only, without root and without dying: `list` uses it to tell a session that
    is running from one that is only loaded in the databases (services stopped)."""
    if backend == "local":
        return LocalBackend.live_url()
    compose = (os.environ.get("BH_COMPOSE_FILE") or load_user_config().get("compose_file")
               or find_compose_file())
    if not compose or not Path(compose).expanduser().is_file():
        return None
    return DockerBackend(Path(compose).expanduser().resolve()).live_url()


# -------------------------------------------------------------------- helpers
def write_meta(name, description="", created=None):
    meta = {
        "name": name,
        "description": description,
        "created": created or datetime.now().isoformat(timespec="seconds"),
        "updated": datetime.now().isoformat(timespec="seconds"),
    }
    (session_path(name) / "meta.json").write_text(json.dumps(meta, indent=2))
    return meta


def read_meta(name):
    f = session_path(name) / "meta.json"
    if f.exists():
        try:
            return json.loads(f.read_text())
        except json.JSONDecodeError:
            pass
    return {"name": name, "description": "", "created": None, "updated": None}


def snapshot_to(be, name, reason=""):
    """Save the current LIVE state into session `name` (Neo4j stopped, for consistency).
    Writes to temporary files and only swaps them in at the end: if anything
    fails, the session's previous snapshot stays intact."""
    sp = session_path(name)
    sp.mkdir(parents=True, exist_ok=True)
    chown_real(sp)
    info(f"Saving state to '{name}' {reason}".rstrip())
    be.stop_app()
    be.ensure_postgres()
    pg, neo = sp / "pg.dump", sp / "neo4j_data.tar.gz"
    pg_tmp, neo_tmp = sp / "pg.dump.tmp", sp / "neo4j_data.tar.gz.tmp"
    try:
        has_pg = be.pg_db_exists()
        if has_pg:
            be.pg_dump_to(pg_tmp)
        else:
            warn(f"Database '{be.pg_db}' does not exist in PostgreSQL; this session's pg.dump was not updated.")
        be.neo4j_snapshot_to(neo_tmp)
        if has_pg:
            os.replace(pg_tmp, pg)
        os.replace(neo_tmp, neo)
    finally:
        pg_tmp.unlink(missing_ok=True)
        neo_tmp.unlink(missing_ok=True)
    meta = read_meta(name)
    write_meta(name, meta.get("description", ""), meta.get("created"))
    chown_real(sp)


def snapshot_active(be, reason=""):
    """Persist the active session (if there is a named one) before anything destructive."""
    name = active_session(be.name)
    if name:
        snapshot_to(be, name, reason)
    else:
        warn("Current session is unnamed (scratch): unsaved data will be discarded.")


def require_existing(name, usage):
    if not name or not valid_name(name):
        die(usage if not name else f"invalid name: {name}")
    if not session_path(name).exists():
        die(f"Session '{name}' does not exist. See 'list'.")


# ---------------------------------------------------------------------- views
# A view is a disposable COPY of a saved session, running next to the main instance in a
# compose project of its own (containers, volumes and ports). Nothing is ever saved back.

# variables the official compose file reads, with the first port tried for each one
# (the main instance keeps the defaults: 8080 / 7687 / 7474)
VIEW_PORTS = {"BLOODHOUND_PORT": 8081, "NEO4J_DB_PORT": 7688, "NEO4J_WEB_PORT": 7475}
VIEW_RAM_GB = 4         # an idle instance was measured at about 3.5 GB
VIEW_USAGE = "usage: BH_Handler.py view <name>  |  view  |  view --stop [<name>]"


def load_views():
    try:
        return json.loads((BASE / "views.json").read_text())
    except (OSError, json.JSONDecodeError):
        return {}


def save_views(views):
    f = BASE / "views.json"
    if views:
        f.write_text(json.dumps(views, indent=2) + "\n")
        chown_real(BASE)
    else:
        f.unlink(missing_ok=True)


def view_project(name):
    """Compose project of a session's view. Project names only take [a-z0-9_-], so two
    session names could collapse into the same slug: the hash keeps them apart."""
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:30] or "session"
    return f"bhview-{slug}-{hashlib.sha1(name.encode()).hexdigest()[:6]}"


def port_free(port):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


def pick_view_ports(views):
    """First free port for each variable, skipping the ones other views already hold."""
    taken = {p for v in views.values() for p in v["ports"].values()}
    ports = {}
    for var, port in VIEW_PORTS.items():
        while port in taken or not port_free(port):
            port += 1
        taken.add(port)
        ports[var] = port
    return ports


def mem_available_gb():
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) / 1024 / 1024
    except (OSError, ValueError, IndexError):
        pass
    return None


def view_backend(entry):
    # quiet: compose would print some forty progress lines every time a view opens
    env = {var: str(port) for var, port in entry["ports"].items()}
    return DockerBackend(Path(entry["compose_file"]), project=entry["project"],
                         env={**env, "COMPOSE_PROGRESS": "quiet"})


def running_view_projects():
    """Compose projects whose BloodHound container is running right now (a single docker call)."""
    return set(out(["docker", "ps", "--filter", "status=running",
                    "--filter", f"label=com.docker.compose.service={DockerBackend.SVC_BH}",
                    "--format", '{{.Label "com.docker.compose.project"}}']).split())


def refuse_if_viewed(name):
    if name in load_views():
        die(f"'{name}' has an open view. Close it first: BH_Handler.py view --stop {shlex.quote(name)}")


def view_ready(name, be, fresh_db=False):
    print()
    if not http_up(be.url):
        warn(f"The view of '{name}' is not answering on {be.url}. "
             f"Check: {' '.join(be.dc)} logs {be.SVC_BH}")
        return
    info(f"View of '{name}' is up  |  {be.url}")
    info(be.login_hint() if fresh_db else "Log in with this session's own BloodHound user and password.")
    info(f"Nothing done here is saved back. Close it with: BH_Handler.py view --stop {shlex.quote(name)}")
    open_browser(be.url)


def close_view(name):
    """Delete a view (containers, network and volumes of the copy) and forget it."""
    views = load_views()
    entry = views.pop(name, None)
    if entry is None:
        return False
    view_backend(entry).destroy()
    save_views(views)
    return True


def open_view(name, compose_flag):
    require_existing(name, VIEW_USAGE)
    views = load_views()
    # the suggested commands repeat --compose-file when it was given (a view never saves it)
    flag = f"--compose-file {shlex.quote(str(compose_flag))} " if compose_flag else ""
    retry = f"{flag}view {shlex.quote(name)}"
    if name in views:
        be = view_backend(views[name])
        be.retry = f"{SELF} {retry}"
        if not shutil.which("docker"):
            be.check()                  # stops here, with the install commands
        if be._ps():                    # its containers still exist (running or not): bring it back
            be.check()
            info(f"The view of '{name}' is already open. Starting...")
            be.start_app()
            view_ready(name, be)
            return
        close_view(name)                # registered, but Docker no longer has it: start over
        views = load_views()

    cfg = load_user_config()
    compose = locate_compose(
        compose_flag or os.environ.get("BH_COMPOSE_FILE") or cfg.get("compose_file"), retry, retry)
    entry = {"project": view_project(name), "compose_file": str(compose),
             "ports": pick_view_ports(views), "opened": datetime.now().isoformat(timespec="seconds")}
    be = view_backend(entry)
    be.retry = f"{SELF} {retry}"
    be.check()
    if sorted(be.ports) != sorted(entry["ports"].values()):
        die(f"{compose} does not take its ports from {' / '.join(VIEW_PORTS)}, so a second "
            f"instance would collide with the first one. Use the official compose file: {COMPOSE_URL}")
    entry["url"] = be.url

    sp = session_path(name)
    pg, neo = sp / "pg.dump", sp / "neo4j_data.tar.gz"
    has_pg = pg.exists() and pg.stat().st_size > 0
    if any(f.read_text().strip() == name for f in active_markers()):
        saved = max((f.stat().st_mtime for f in (pg, neo) if f.exists()), default=None)
        when = datetime.fromtimestamp(saved).isoformat(" ", "seconds") if saved else "never"
        warn(f"'{name}' is the active session: the view shows its last SAVED state ({when}). "
             f"Run 'save' first to include what you did since then.")
    ram = mem_available_gb()
    if ram is not None and ram < VIEW_RAM_GB:
        warn(f"Only {ram:.1f} GB of RAM available and a view takes about 3.5 GB: "
             f"it may be slow or fail to start.")

    info(f"Opening a view of '{name}' on {be.url} (a disposable copy; the session is only read)")
    views[name] = entry                 # registered first, so a failure below can still be cleaned up
    save_views(views)
    try:
        be.pull_missing()
        info("Creating the copy's databases and loading the session into them")
        be.init_databases()
        if has_pg:
            be.pg_restore_from(pg)
        else:
            warn("session has no PostgreSQL dump (or an empty one); the view starts with an empty database")
        if neo.exists():
            be.neo4j_restore_graph_from(neo)
        else:
            warn("session has no Neo4j snapshot; the view starts with an empty graph")
        be.start_app()
    except (RuntimeError, subprocess.CalledProcessError, SystemExit, KeyboardInterrupt):
        warn("Could not open the view; removing what was created.")
        close_view(name)
        raise
    view_ready(name, be, fresh_db=not has_pg)


def close_views(name):
    views = load_views()
    if name and name not in views:
        die(f"There is no open view of '{name}'. See: BH_Handler.py view")
    if not views:
        info("No open views.")
        return
    if not shutil.which("docker"):
        die("`docker` not found in PATH: cannot remove the view's containers.")
    for n in [name] if name else sorted(views):
        info(f"Closing the view of '{n}' (the copy's containers and volumes are deleted)")
        close_view(n)
    info("Done. The sessions themselves were not touched.")


def list_views():
    views = load_views()
    if not views:
        info("No open views. Open one with:  BH_Handler.py view <name>")
        return
    print(f"\n{B}BloodHound views{R}   (disposable copies; nothing is saved back)\n")
    print(f"   {'SESSION':<18}{'URL':<26}{'STATE':<10}OPENED")
    print(f"   {'-'*16:<18}{'-'*22:<26}{'-'*7:<10}{'-'*16}")
    for n in sorted(views):
        entry = views[n]
        be = view_backend(entry)
        row = be._ps().get(be.SVC_BH)
        state = row.get("State", "?") if row else "gone"
        mark = f"{ORG}*{R}" if state == "running" else " "
        print(f" {mark} {n:<18}{entry.get('url', '?'):<26}{state:<10}{entry['opened'][:16].replace('T', ' ')}")
    print()


# ------------------------------------------------------------------- commands
def cmd_up(args, be):
    name = active_session(be.name)
    be.ensure_postgres()
    be.start_app()
    print()
    label = f"{CYN}{name}{R}" if name else f"{YLW}(scratch, unnamed){R}"
    info(f"BloodHound is up  |  session: {label}  |  {be.url}")
    open_browser(be.url)


def cmd_new(args, be):
    if not args or not valid_name(args[0]):
        die("usage: BH_Handler.py new <name> [description]")
    name, desc = args[0], " ".join(args[1:])
    if session_path(name).exists():
        die(f"Session '{name}' already exists. Use 'use {name}' or pick another name.")
    snapshot_active(be, reason="(before creating the new one)")
    # from here on the live state is no longer the old session's: if anything fails
    # halfway, the next command must not save that partial state on top of it
    set_active(be.name, None)
    info(f"Creating CLEAN session '{name}'")
    be.stop_app()
    be.ensure_postgres()
    be.pg_recreate_empty()
    be.neo4j_clean_graph()
    session_path(name).mkdir(parents=True, exist_ok=True)
    write_meta(name, desc)
    set_active(be.name, name)
    chown_real(session_path(name))
    be.start_app()
    print()
    info(f"Session '{name}' created, empty and active. {be.url}")
    info(be.login_hint())
    open_browser(be.url)


def cmd_clean(args, be):
    snapshot_active(be, reason="(before cleaning)")
    set_active(be.name, None)
    info("Wiping the databases (clean scratch)")
    be.stop_app()
    be.ensure_postgres()
    be.pg_recreate_empty()
    be.neo4j_clean_graph()
    be.start_app()
    print()
    info(f"BloodHound is clean and up (scratch, unnamed). {be.url}")
    info(be.login_hint())
    open_browser(be.url)


def cmd_use(args, be):
    name = args[0] if args else None
    require_existing(name, "usage: BH_Handler.py use <name>")
    if active_session(be.name) == name:
        info(f"'{name}' is already the active session. Starting...")
        cmd_up([], be)
        return
    snapshot_active(be, reason="(before switching)")
    set_active(be.name, None)       # same reason as in cmd_new
    info(f"Loading session '{name}'")
    be.stop_app()
    be.ensure_postgres()
    sp = session_path(name)
    pg = sp / "pg.dump"
    if pg.exists() and pg.stat().st_size > 0:
        be.pg_restore_from(pg)
    else:
        warn("session has no PostgreSQL dump (or an empty one); creating an empty database")
        be.pg_recreate_empty()
    if (sp / "neo4j_data.tar.gz").exists():
        be.neo4j_restore_from(sp / "neo4j_data.tar.gz")
    else:
        warn("session has no Neo4j snapshot; cleaning the graph")
        be.neo4j_clean_graph()
    set_active(be.name, name)
    be.start_app()
    print()
    info(f"Session '{name}' is active. {be.url}")
    open_browser(be.url)


def cmd_save(args, be):
    name = args[0] if args else active_session(be.name)
    if not name:
        die("No active session. Use: BH_Handler.py save <name>")
    if not valid_name(name):
        die(f"invalid name: {name}")
    is_new = not session_path(name).exists()
    snapshot_to(be, name, reason="(manual checkpoint)")
    if args:
        set_active(be.name, name)
    info(f"{'Created and saved' if is_new else 'Saved'} session '{name}'. Reopening...")
    be.start_app()


def cmd_list(args, be=None):
    markers = active_markers()
    names = sorted(p.name for p in SESS_DIR.iterdir() if p.is_dir())
    if not names:
        info("No saved sessions yet. Create one with:  BH_Handler.py new <name>")
        if not markers:
            info("Current live session: scratch (unnamed). Save it with:  save <name>")
        return
    # The marks show what is RUNNING. An active session whose services are stopped is still
    # the one loaded in the databases (`up` resumes it, `save` writes to it), so its marker
    # stays on disk; it only loses the mark here and goes to the footer instead.
    default = os.environ.get("BH_BACKEND") or load_user_config().get("backend") or "local"
    live, idle = {}, []             # session -> URL  /  [(session, backend)] loaded but stopped
    for f in markers:
        backend = f.suffix[1:] or default       # no suffix: file written by an older version
        url = main_instance_url(backend)
        if url:
            live[f.read_text().strip()] = url
        else:
            idle.append((f.read_text().strip(), backend))
    views = load_views()
    running = running_view_projects() if views else set()
    # with no view registered the header stays exactly as it always was
    legend = f"{GRN}*{R} = active   {ORG}*{R} = view running" if views else "* = active"
    print(f"\n{B}BloodHound sessions{R}   ({legend})\n")
    print(f"   {'NAME':<18}{'CREATED':<20}{'SIZE':>7}  DESCRIPTION")
    print(f"   {'-'*16:<18}{'-'*18:<20}{'-'*5:>7}  {'-'*18}")
    for n in names:
        meta = read_meta(n)
        size = (out(["du", "-sh", str(session_path(n))]).split("\t") or ["-"])[0] or "-"
        created = (meta.get("created") or "?")[:19].replace("T", " ")
        view = views.get(n)
        viewing = bool(view) and view["project"] in running
        # the mark sits right before the name; a session that is active AND viewed gets both
        marks = (f"{ORG}*{R}" if viewing else "") + (f"{GRN}*{R}" if n in live else "")
        pad = " " * (2 - viewing - (n in live))
        note = f"  {GRN}[active: {live[n]}]{R}" if n in live else ""
        if viewing:
            note += f"  {ORG}[view: {view.get('url', '?')}]{R}"
        elif view:
            note += "  [view stopped]"
        print(f"{pad}{marks} {n:<18}{created:<20}{size:>7}  {meta.get('description','')}{note}")
    if not markers:
        print("\n   (current live session: scratch, unnamed)")
    elif len(markers) > 1:
        print("\n   active: " + ", ".join(
            f"{f.read_text().strip()} ({f.suffix[1:] or 'backend not recorded'})" for f in markers))
    if idle:
        print()
    for name, backend in idle:
        up = f"--{backend} up" if len(markers) > 1 else "up"
        print(f"   (current live session: {name}, stopped; '{up}' starts it again)")
    print()


def cmd_del(args, be=None):
    name = args[0] if args else None
    require_existing(name, "usage: BH_Handler.py del <name>")
    if any(f.read_text().strip() == name for f in active_markers()):
        die(f"'{name}' is the ACTIVE session. Switch with 'use <other>' or 'clean' before deleting it.")
    refuse_if_viewed(name)
    shutil.rmtree(session_path(name))
    info(f"Session '{name}' deleted.")


def cmd_rename(args, be=None):
    if len(args) < 2 or not valid_name(args[1]):
        die("usage: BH_Handler.py rename <old> <new>")
    old, new = args[0], args[1]
    require_existing(old, "usage: BH_Handler.py rename <old> <new>")
    if session_path(new).exists():
        die(f"Session '{new}' already exists.")
    refuse_if_viewed(old)
    session_path(old).rename(session_path(new))
    meta = read_meta(new)
    write_meta(new, meta.get("description", ""), meta.get("created"))
    for f in active_markers():
        if f.read_text().strip() == old:
            f.write_text(new)
    info(f"'{old}' -> '{new}'")


def cmd_stop(args, be):
    be.stop_all()
    info(f"Services stopped{be.stop_note}.")


def cmd_status(args, be):
    act = active_session(be.name)
    print(f"\n{B}BloodHound status{R}")
    print(f"  {'Backend':<14}: {CYN}{be.name}{R}")
    print(f"  {'Active session':<14}: " + (f"{CYN}{act}{R}" if act else f"{YLW}(scratch, unnamed){R}"))
    for label, value in be.status_lines():
        print(f"  {label:<14}: {value}")
    print(f"  {'URL':<14}: {be.url}  [{'up' if http_up(be.url) else 'down'}]")
    print(f"  {'Sessions in':<14}: {SESS_DIR}\n")


def cmd_view(args, compose_flag=None):
    stop = "--stop" in args
    names = [a for a in args if a != "--stop"]
    if len(names) > 1 or any(a.startswith("--") for a in names):
        die(VIEW_USAGE)
    name = names[0] if names else None
    if stop:
        close_views(name)
    elif name:
        open_view(name, compose_flag)
    else:
        list_views()


def cmd_help(args=None, be=None):
    print(__doc__)


COMMANDS = {
    "up": cmd_up, "start": cmd_up,
    "new": cmd_new,
    "clean": cmd_clean, "reset": cmd_clean, "fresh": cmd_clean,
    "use": cmd_use, "switch": cmd_use,
    "list": cmd_list, "ls": cmd_list,
    "save": cmd_save,
    "del": cmd_del, "rm": cmd_del, "delete": cmd_del,
    "rename": cmd_rename, "mv": cmd_rename,
    "stop": cmd_stop, "down": cmd_stop,
    "status": cmd_status, "st": cmd_status,
    "view": cmd_view,
    "help": cmd_help, "-h": cmd_help, "--help": cmd_help,
}

# these only touch the session files: no backend and no root needed
NO_BACKEND = {cmd_list, cmd_del, cmd_rename}


def main():
    flag, compose_flag, argv = parse_global_flags(sys.argv[1:])

    if not argv or argv[0] in ("help", "-h", "--help"):
        cmd_help()
        return

    handler = COMMANDS.get(argv[0])
    if not handler:
        err(f"unknown command: {argv[0]}\n")
        cmd_help()
        sys.exit(1)

    init_paths()
    if handler in NO_BACKEND:
        handler(argv[1:])
        return
    if handler is cmd_view:
        # always Docker, never root, and it never changes the backend saved for the main instance
        try:
            cmd_view(argv[1:], compose_flag)
        except (RuntimeError, subprocess.CalledProcessError) as e:
            die(str(e), fix=getattr(e, "fix", None))
        return

    be = resolve_backend(flag, compose_flag)
    # validate before sudo: a missing package/docker must not ask for a password
    be.check()
    if be.needs_root and os.geteuid() != 0:
        os.execvp("sudo", ["sudo", "-E", sys.executable, os.path.abspath(__file__), *sys.argv[1:]])

    adopt_legacy_active(be.name)
    before = active_session(be.name)
    try:
        handler(argv[1:], be)
    except (RuntimeError, subprocess.CalledProcessError) as e:
        report(str(e), getattr(e, "fix", None))
        if before and active_session(be.name) is None:
            warn(f"Session '{before}' was saved before the failure and the live state is now unnamed. "
                 f"To go back to it: BH_Handler.py use {before}")
        sys.exit(1)


if __name__ == "__main__":
    main()
