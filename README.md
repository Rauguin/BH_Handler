<p align="center">
  <img src="caramelo.jpeg" alt="Caramelo Storm" width="160">
</p>

<h1 align="center">BH_Handler</h1>

<p align="center">
  <strong>English</strong> · <a href="README.pt-BR.md">Português</a>
</p>

<p align="center">
  <strong>Session manager for BloodHound CE: Kali package or Docker Compose.</strong><br>
  Keeps several domains/engagements apart for as long as you want. Each session is an
  independent pair (PostgreSQL database + Neo4j graph), and you switch between them with
  one command.
</p>

<p align="center">
  <em>Made by <strong>Avocado</strong> · team <strong>Caramelo Storm</strong></em><br>
  <a href="https://www.linkedin.com/in/rafael-raugi/">💼 LinkedIn</a> ·
  <a href="https://www.youtube.com/@avocado-shell">📺 YouTube @avocado-shell</a>
</p>

---

BloodHound CE from the Kali package uses a **single** PostgreSQL + Neo4j database. To
analyze a new domain you have to **wipe everything**, and you lose the previous one.
`BH_Handler` fixes that: each **session** becomes an independent snapshot (PostgreSQL
dump + tarball of the Neo4j data directory) stored on disk. You create, save, switch
and resume engagements **without touching BloodHound by hand**, going from "one domain
at a time" to "as many engagements as you want, side by side".

> 🔒 **Privacy:** snapshots live in your user's `~/.bloodhound-sessions/` and contain
> data collected from the client (AD users, groups, ACLs). **Do not put real sessions
> under version control** (the `.gitignore` already covers that). Use it on an isolated
> machine/network and purge (`del`) whatever you no longer need.

## What it does

- **Named sessions:** each engagement/domain in its own PostgreSQL + Neo4j pair.
- **Consistent snapshot:** stops the services, runs `pg_dump -Fc` + `tar` of the Neo4j
  data dir, and gives ownership of the files back to your user.
- **Atomic switch:** `use <name>` restores both databases and brings BloodHound back up.
- **Scratch:** an "unnamed" mode for quick, throwaway analysis.
- **Two backends:** `local` (Kali package) and `docker` (official SpecterOps
  docker-compose), with the same commands and the **same session format**.
- **Zero hardcoding:** `local` reads `/etc/bhapi/bhapi.json` and `/etc/neo4j/neo4j.conf`;
  `docker` reads the resolved compose (`docker compose config`): project, volumes,
  PostgreSQL user/database and published port.
- **Root only when needed:** `local` elevates itself with sudo; `docker` runs as your
  user (being in the `docker` group is enough).
- **Errors come with the fix:** if BloodHound, the first-time setup, Docker or the
  compose file is missing, or the Docker images cannot be downloaded, the message brings
  the commands ready to copy and paste.
- **Side-by-side views:** `view <name>` opens a disposable copy of a saved session next
  to the main one, on its own port, to compare two collections on the same screen.

## Backends

| | `local` | `docker` |
|---|---|---|
| Services | `pg_ctlcluster` + `neo4j` + `bhapi` | `docker compose up/stop` |
| PostgreSQL | `runuser -u postgres pg_dump/pg_restore` | `docker compose exec app-db pg_dump/pg_restore` |
| Neo4j | `tar` straight on the data dir | `tar` in a throwaway `graph-db` container with the same volume |
| Root | yes (auto-sudo) | no |
| `stop` | stops bhapi + Neo4j (PostgreSQL stays up) | stops all containers (volumes kept) |

**`local` is the default.** Docker is only used when you pick it, in one of these ways
(the first one that exists wins):

1. Flag: `--docker`, `--local` or `--compose-file PATH` (implies `--docker`)
2. Environment: `BH_BACKEND=docker|local` (and `BH_COMPOSE_FILE=PATH` to point at the
   compose file)
3. `~/.bloodhound-sessions/config.json`: **written automatically when you pass a
   flag**, so you only have to choose once. To go back to the default: `--local`

With `--docker`, the compose file is found automatically: walking up from the current
directory, in `./bloodhound/`, `~/bloodhound/` and `~/.config/bloodhound/`.

```bash
./BH_Handler.py up                 # local (default)
./BH_Handler.py --docker status    # picks docker (saved)
./BH_Handler.py new acme           # still on docker
./BH_Handler.py --local up         # back to the Kali package (saved)
```

> ⚠️ Both backends publish the UI on `127.0.0.1:8080`: do not run them at the same time.
> Each backend has its own live database and therefore **its own active session**
> (`active.local` / `active.docker`): a command on Docker never saves over the session
> that is active on the local package, and vice versa.
> Snapshots are portable between backends (same `pg.dump` + `neo4j_data.tar.gz`), but a
> cross-backend restore depends on compatible PostgreSQL/Neo4j versions: a dump restores
> into the same or a newer PostgreSQL, not into an older one.

## How to run

```bash
cd BH_Handler
./BH_Handler.py up              # start the services and RESUME the active session
./BH_Handler.py new acme        # create a CLEAN session "acme" and switch to it
./BH_Handler.py list            # list all sessions (marks the active one)
./BH_Handler.py use client-x    # switch to a saved session (loads its data)
./BH_Handler.py save            # checkpoint of the active session
./BH_Handler.py status          # state of the services and of the active session
```
On `local` the script elevates itself with `sudo`; open `http://127.0.0.1:8080`.
Login: `admin / admin` on the Kali package. On Docker, every new database
(`new`/`clean`) generates a random initial password: `BH_Handler` reads it from the
container logs and prints it.

<p align="center">
  <img src="Print-novos/use.png" alt="BH_Handler use: a saved session is loaded and Neo4j and bhapi are started" width="720">
  <br><sub><code>use</code>: the saved session is loaded and BloodHound comes up on
  <code>http://127.0.0.1:8080</code>.</sub>
</p>

<p align="center">
  <img src="Print-novos/list.png" alt="BH_Handler list: the saved sessions with creation date and size" width="651">
  <br><sub><code>list</code>: every saved session, with creation date and size.</sub>
</p>

<p align="center">
  <img src="print_stop.png" alt="stop / status / up cycle: services stop and come back resuming the active session" width="720">
  <br><sub><code>stop</code> → <code>status</code> → <code>up</code> cycle: the services stop (PostgreSQL
  stays up) and <code>up</code> brings Neo4j + bhapi back, <strong>resuming the session</strong>.</sub>
</p>

## Commands

<p align="center">
  <img src="Print-novos/help.png" alt="BH_Handler help output with the list of commands" width="720">
  <br><sub>BH_Handler help (<code>./BH_Handler.py</code> with no arguments, or <code>help</code>).</sub>
</p>


| Command | Action |
|---------|--------|
| `up` (`start`) | Start the services and resume the active session |
| `new <name> [desc]` | Create a **clean** (empty) session and switch to it |
| `clean` (`reset`, `fresh`) | Wipe the live databases → clean scratch (unnamed) |
| `use <name>` (`switch`) | Switch to a saved session (restores its data) |
| `list` (`ls`) | List all sessions with size and description; the active one gets a `*` and its URL while BloodHound is running |
| `save [name]` | Save the current state (to the active session, or creating/using `<name>`) |
| `del <name>` (`rm`) | Delete a saved session |
| `rename <a> <b>` (`mv`) | Rename a session |
| `stop` (`down`) | Stop the services (see the backends table) |
| `status` (`st`) | Backend, state of the services and of the active session |
| `view <name>` | Open a disposable copy of a saved session side by side (Docker, own port) |
| `view` | List the open views |
| `view --stop [name]` | Close one view, or all of them (the copy is deleted) |
| `help` | Help |

## Side by side: `view`

The main instance holds one session at a time. `view` opens **another** BloodHound next
to it, with a copy of a saved session, so you can have two on the same screen: for
example, a collection from months ago beside the current one, to see which ACLs changed.

```bash
./BH_Handler.py use acme-2026-12      # main instance, as usual: http://127.0.0.1:8080
./BH_Handler.py view acme-2026-06     # a copy of the old collection: http://127.0.0.1:8081
./BH_Handler.py view                  # list the open views
./BH_Handler.py view --stop           # close them all (or: view --stop acme-2026-06)
```

<p align="center">
  <img src="Print-novos/view.png" alt="First view on a machine without the compose file: the error brings the commands and, after running them, the view comes up on port 8081">
  <br><sub>First <code>view</code> on a machine without the compose file: the error brings the
  commands to copy and paste and, after them, the copy comes up on port 8081.</sub>
</p>

<p align="center">
  <img src="Print-novos/view2.png" alt="BH_Handler list with a view running: the active session marked in green and the session with an open view in orange, with the view URL" width="667">
  <br><sub><code>list</code> with a view running: the active session in green and the session
  with an open view in orange, with the view's URL.</sub>
</p>

- **Always Docker, whatever the main backend is.** Each view is a compose project of its
  own (containers, volumes and ports, from 8081 up), so it never touches the main
  instance, which can stay on `local`. It needs Docker and the official compose file;
  if either is missing, the error shows the commands (the "docker" block in
  [First time](#first-time)). The first view also downloads the Docker images: see
  [Docker images](#docker-images).
- **It is a copy, and it is disposable.** The session files are only read. Nothing you do
  in a view (marks, saved queries) is saved back, and closing the view deletes it. The
  BloodHound image in Docker can be newer than the Kali package; it then upgrades the
  copy's database when it opens, one more reason not to write it back.
- **Login:** the session's own BloodHound user and password, the same you use after `use`.
- **About 3.5 GB of RAM per open view** (measured idle). `view` warns when less than 4 GB
  is available.
- **Saved state only.** A view of the active session shows what was last saved: run
  `save` first.
- **`list` shows what is running.** A session with a view running gets an orange `*`
  before its name and the view's URL at the end of the row; the active session gets a
  green `*` and its own URL. After `stop` (or with a view's containers stopped) the mark
  goes away: the footer then says which session is still loaded and that `up` starts it
  again, and a stopped view shows `[view stopped]`.
- `del` and `rename` refuse a session that has an open view. After a reboot the
  containers are stopped: `view <name>` brings the same copy back.

## Requirements

- Python 3 (stdlib only, **no external dependencies**)
- **local:** Kali with the official package (`sudo apt install bloodhound`); binaries
  `neo4j`, `pg_lsclusters`, `psql`, `runuser` in `PATH` (the script checks)
- **docker:** Docker + the `docker compose` v2 plugin, a user with access to the daemon
  and the [official docker-compose](https://github.com/SpecterOps/BloodHound) (services
  `app-db`, `graph-db`, `bloodhound`). The first run downloads the images: see
  [Docker images](#docker-images)
- **view:** the same as **docker**, even when the main backend is `local`

### First time

No need to memorize this: if a step is missing, `BH_Handler` itself prints these
commands in the error message.

```bash
# local (default), on Kali
sudo apt update && sudo apt install -y bloodhound
sudo bloodhound-setup            # opens http://localhost:7474: log in with neo4j / neo4j and set a new password
sudoedit /etc/bhapi/bhapi.json   # write that password to "neo4j" -> "secret"
./BH_Handler.py up
```

```bash
# docker (optional)
sudo apt update && sudo apt install -y docker.io docker-compose
sudo systemctl enable --now docker
sudo usermod -aG docker $USER && newgrp docker
mkdir -p ~/bloodhound
curl -L -o ~/bloodhound/docker-compose.yml \
  https://raw.githubusercontent.com/SpecterOps/BloodHound/main/examples/docker-compose/docker-compose.yml
./BH_Handler.py --docker up
```

### Docker images

The first `--docker` command, or the first `view`, downloads the images the compose file
uses (BloodHound, PostgreSQL and Neo4j: close to 2 GB on disk). Only the missing ones are
pulled, one at a time. An image that is already on the machine is never refreshed, so a
newer BloodHound `latest` does not come in on its own; to update on purpose, run
`docker pull` on it yourself.

If the download fails, the error brings the lines below. Most of the time the machine
cannot reach the internet: no DNS, or a route problem (for instance a VPN or a lab
network that took over the default route).

```bash
getent hosts registry-1.docker.io    # no answer: no DNS / no internet
ip route show default                 # is the default route still there?
sudo apt update                       # fails as well: it is the machine's network or route, not Docker
```

A machine with no internet at all can receive the images from one that has them. The
error prints these lines with the exact image names of your compose file; the ones below
are those of the official file today.

```bash
# on the machine with internet
docker pull docker.io/specterops/bloodhound:latest
docker pull docker.io/library/postgres:18
docker pull docker.io/library/neo4j:4.4.42
docker save docker.io/specterops/bloodhound:latest docker.io/library/postgres:18 \
  docker.io/library/neo4j:4.4.42 | gzip > bloodhound-images.tar.gz

# copy the file to the machine without internet and, there:
docker load -i bloodhound-images.tar.gz
./BH_Handler.py --docker up          # or: ./BH_Handler.py view <name>
```

## Windows (via WSL2)

BH_Handler is a Linux tool, but it runs **unchanged** inside WSL2, which is a real
Linux kernel inside Windows. BloodHound's web interface (`http://127.0.0.1:8080`) is
reachable from the Windows browser (WSL2 forwards localhost). The script prints the URL
at the end of each command; it only opens the browser by itself when WSL has `xdg-open`
or `wslview` installed.

**Setup (once):**

```powershell
# PowerShell (admin)
wsl --install -d kali-linux
```

Then, inside Kali WSL:

```bash
# docker backend (recommended on Windows)
# 1. Install Docker Desktop with WSL2 integration enabled
# 2. Download BloodHound's official docker-compose:
mkdir -p ~/bloodhound
curl -L -o ~/bloodhound/docker-compose.yml \
  https://raw.githubusercontent.com/SpecterOps/BloodHound/main/examples/docker-compose/docker-compose.yml

# 3. Clone and run BH_Handler:
git clone https://github.com/Rauguin/BH_Handler.git ~/BH_Handler
cd ~/BH_Handler
./BH_Handler.py --compose-file ~/bloodhound/docker-compose.yml new acme
# Open http://127.0.0.1:8080 in the Windows browser
```

To use the local backend inside WSL, follow the "local" block in
[First time](#first-time).

> The `docker` backend is the most natural one on Windows: it needs no root and uses
> the Docker Desktop that already runs on the host. After the first run with
> `--compose-file` (or `--docker`), the choice is saved in
> `~/.bloodhound-sessions/config.json`.

## How it works (technical summary)

1. **Real config, not hardcoded:** `local`: `bhapi.json` + `neo4j.conf`; `docker`:
   `docker compose config --format json`. The defaults in the code are only a fallback.
   On `local`, the PostgreSQL cluster used is the one on the **port BloodHound connects
   to** (`database.addr` in `bhapi.json`), and the commands run with
   `--cluster version/name`. That keeps the script correct after a PostgreSQL upgrade
   (`pg_upgradecluster` leaves the old cluster installed, on another port).
2. **Save:** stops BloodHound + Neo4j (PostgreSQL stays up), runs `pg_dump -Fc` on the
   database and `tar czf` on the Neo4j data dir into
   `~/.bloodhound-sessions/sessions/<name>/`, with a `meta.json`. On Docker the `tar`
   runs in `docker compose run --rm graph-db`, which mounts the same volume. Both files
   are written as temporaries and only replace the previous ones at the end: if the
   dump or the `tar` fails, the snapshot that already existed stays intact.
3. **Restore:** validates the dump (`pg_restore --list`) **before** touching the live
   database, drops/recreates the database and runs `pg_restore --no-owner`, extracts
   the Neo4j tarball (keeping the owner) and brings the services back up. If the
   restore fails and the database is left empty, the command stops with an error
   instead of carrying on.
4. **Clean:** recreates the database empty and removes only the `neo4j` graph,
   **keeping** Neo4j's `system` db (so authentication survives). BloodHound re-migrates
   the schema on boot.
5. **View:** `docker compose -p bhview-<session>` with its own ports gives a second,
   independent instance of the same compose file. The databases start once (so Neo4j
   creates its own `system` db), the dump goes in with `pg_restore`, and from the Neo4j
   tarball **only the graph** is extracted (`databases/neo4j` + `transactions/neo4j`).
   The password lives in the `system` db, so a session saved by the Kali package opens
   with the password the container already has.

## Layout
```
BH_Handler.py     the manager (Python 3, stdlib; local and docker backends)
README.pt-BR.md   documentation in Portuguese (README.md = this page)
caramelo.jpeg     team logo
~/.bloodhound-sessions/        (created at runtime; NOT versioned)
  ├── active.local             active session on the local backend
  ├── active.docker            active session on the docker backend
  ├── config.json              backend + compose file chosen via flag
  ├── views.json               open views (project and ports of each one)
  ├── sessions/<name>/         pg.dump + neo4j_data.tar.gz + meta.json
  └── logs/bhapi.log
```

## Disclaimer

A support tool for **authorized offensive operations**. BloodHound and the data it
collects (the structure of the client's Active Directory) must only be used within the
scope of a **written authorization**. You are responsible for how you use it.

## License

[MIT](LICENSE). Authorized use only, in assessments with written authorization.

---

<p align="center">
  <sub>⚡ <strong>Caramelo Storm</strong> ·
  <a href="https://www.linkedin.com/in/rafael-raugi/">LinkedIn</a> ·
  <a href="https://www.youtube.com/@avocado-shell">YouTube @avocado-shell</a></sub>
</p>
