# Upgrading

Pulling a newer version of this repo and rebuilding is normally all that's needed:

```bash
git pull
diff .env.example .env   # check for newly-added variables and pick values for them
docker compose up -d --build
```

- **Schema changes are automatic.** `entrypoint.sh` runs `python -m app.init_db`
  before the API starts, which creates any new tables and applies small,
  idempotent migrations (column renames, new enum values) to existing ones —
  see the module docstring in `backend/app/init_db.py`. There's no separate
  migration command to remember.
- **There is no down-migration path.** Schema changes are additive and forward-only,
  so `pg_dump` the `db` volume before an upgrade that touches anything you'd
  regret losing:
  `docker compose exec db pg_dump -U papertick papertick > backup.sql`.
- **Always rebuild the frontend on a real upgrade** (`--build`, not just `up -d`).
  `BACKEND_URL`, `BASE_PATH` and other frontend config are baked in at image build
  time via Next.js, so a plain restart won't pick up compose or `.env` changes on
  that side.
- **New environment variables** ship with a default in both `.env.example` and
  `docker-compose.yml`, so an upgrade won't break an existing `.env` that's
  missing them — diff the two files after pulling to see what's new and worth
  setting explicitly.

## Dependency upgrades

[`upgrade.sh`](../upgrade.sh) bumps Python packages, npm packages, and (under `--major`)
the four Docker base images, gated behind a test run (`pytest`, `tsc --noEmit`,
`next build`, then a containerized `/healthz` check) that auto-rolls-back on failure:

```bash
./upgrade.sh --check          # print the full dependency report and stop
./upgrade.sh                  # bump within current majors
./upgrade.sh --major          # cross major versions too (review changelogs after)
./upgrade.sh --major --force  # also lift the deliberate version holds (see the script header)
./upgrade.sh --skip-tests     # skip the test gate, so a broken upgrade is not caught
```

Every run, `--check` included, starts by printing the same full report of what is
outdated; `--check` simply stops there.

### Running it in a throwaway container

`upgrade.sh` needs Python, `pip`, Node and `npm` on the host. To keep those off the host,
[`upgrade-docker.sh`](../upgrade-docker.sh) runs the same script inside a disposable
container. Its toolchain matches production: the Python image named in `backend/Dockerfile`
(currently `python:3.15-slim`), with Node and npm copied in from the same Node major as
`frontend/Dockerfile` (currently 26). Because both are read from the Dockerfiles, a
`--major` bump is tested on the new versions the next time you run it:

```bash
./upgrade-docker.sh --check          # same as ./upgrade.sh --check
./upgrade-docker.sh --run            # same as ./upgrade.sh (no flags)
./upgrade-docker.sh --major          # same as ./upgrade.sh --major
./upgrade-docker.sh --major --force
./upgrade-docker.sh --skip-tests     # combine with --run or --major
./upgrade-docker.sh --test           # pytest + tsc --noEmit only; upgrades nothing
./upgrade-docker.sh --exec CMD...    # run any command in the same environment
```

`--test` and `--exec` install the pinned `requirements*.txt` and `npm ci` from the lockfile
into the container's own copies, then run from the repo root with no compose network
(the suite uses SQLite and synthetic prices). Use them to test on the production
Python/Node versions when the host's toolchain differs, e.g.
`./upgrade-docker.sh --exec bash -c 'cd backend && .venv/bin/python -m pytest tests/test_trading.py -q'`.

An option is required, and running with none prints the help. The repo is mounted at its
own path, so the pins `upgrade.sh` rewrites land in your working tree, as they would on the
host. `backend/.venv` and `frontend/node_modules` are anonymous volumes, so the host's own
copies are left alone and the container's copies are discarded on exit.

- **The stack must already be up.** The container joins the `papertick_default` network
  and the test gate checks `http://backend:8000/healthz` there (`HEALTHZ_URL`).
- **It drives the host's Docker daemon.** The test gate's `docker compose up -d --build`
  runs through the host's `/var/run/docker.sock`, `/usr/bin/docker` and
  `/usr/libexec/docker/cli-plugins`, all bind-mounted. If your daemon or CLI lives
  somewhere else (rootless Docker, Podman, Docker Desktop), adjust those mounts.
- **The toolchain image is cached** as `papertick-upgrader:<python-tag>-node<major>`, so
  repeat runs start quickly. Remove it with `docker image rm` when you no longer need it.
- **The exit status is `upgrade.sh`'s own**, so a run that rolled back exits non-zero. On
  failure it also prints the last 50 lines of the upgrade log. That log lives inside the
  container, so it is gone once the container exits.

**Postgres major-version upgrades need a manual data migration** — a Postgres data
directory isn't binary-compatible across major versions, so swapping the image tag
alone will not work (the container simply refuses to start against an incompatible
volume; Postgres 18's image additionally changed its expected mount point from
`.../postgresql/data` to `.../postgresql` — already reflected in this repo's
`docker-compose.yml`). `upgrade.sh` deliberately does not automate this. The safe
sequence, if you're bumping the `db` image to a new major:

```bash
docker compose exec -T db pg_dump -U papertick -d papertick --format=custom > backup.dump
# point docker-compose.yml's pgdata volume at a new name so the old volume is left
# untouched as a fallback, then bring the new image up on the fresh volume:
docker compose up -d db
docker compose cp backup.dump db:/tmp/backup.dump
docker compose exec -T db pg_restore -U papertick -d papertick --no-owner --role=papertick /tmp/backup.dump
```

### Postgres 18 → 19 (upgrading from v1.0.0)

v1.0.0 kept its data in the volume `papertick_pgdata_pg18`. The current
`docker-compose.yml` runs `postgres:19-alpine` on a new, empty volume,
`papertick_pgdata_pg19`. **Dump before you pull.** If you pull and run `up` first, the
backend starts against an empty database and seeds it, and a restore on top of that fails.

```bash
# on v1.0.0, stack still running
docker compose exec -T db pg_dump -U papertick -d papertick --format=custom > backup.dump
docker compose down
git pull
docker compose up -d db               # Postgres 19 on the new, empty volume
docker compose cp backup.dump db:/tmp/backup.dump
docker compose exec -T db pg_restore -U papertick -d papertick --no-owner --role=papertick /tmp/backup.dump
docker compose up -d --build
```

If you already pulled and ran `up`, run `docker compose down`, then
`docker volume rm papertick_pgdata_pg19`. Dump from the old volume with a throwaway
Postgres 18 container, then pick up the sequence above from `docker compose up -d db`:

```bash
docker run -d --name pg18-dump -e POSTGRES_PASSWORD=unused \
  -v papertick_pgdata_pg18:/var/lib/postgresql postgres:18-alpine
docker exec pg18-dump pg_dump -U papertick -d papertick --format=custom > backup.dump
docker rm -f pg18-dump
```

`papertick_pgdata_pg18` is left untouched. Remove it once you are satisfied.

Verify row counts against the old volume before removing it — `docker run --rm -v
<old-volume>:<mountpoint> postgres:<old-tag> ...` spins up a throwaway read-only check.
Mount it where that image expects its data directory: `/var/lib/postgresql/data` up to
Postgres 17, `/var/lib/postgresql` from 18 on.

