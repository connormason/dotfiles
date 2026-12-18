[Project Root](../../README.md) > [Roles](../README.md) > **services**

# services

Puts the Compose services on the NAS and starts them: syncs the repository's `services/` tree to `~/docker`, renders the
per-service secret files, and runs `deploy.sh all`. Runs last in `playbooks/nas_bootstrap.yml`, after the
[`docker`](../docker/README.md) role has installed the engine and `deploy.sh`.

## Tasks

All of `tasks/main.yml`, in order.

| Task                                  | What it does                                                                                                                                                                                                                                                                                            |
| ------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Install rsync                         | `apt` install on the NAS (`synchronize` runs rsync on both ends; a minimal Debian ships without it)                                                                                                                                                                                                     |
| Sync compose files to the NAS         | `ansible.posix.synchronize` of `services/` to `~/docker/`, excluding `*.j2`, `.env`, `.backups/`, `.DS_Store` and `homeassistant/config/` (the HAOS VM mirror, deployed with `run.py ha-push`); no delete, directory times not copied                                                                   |
| Find per-service secret templates     | `find` for `env.j2` (`depth: 2`) in the checkout's `services/`, on the machine running Ansible (`delegate_to: localhost`, `connection: local`); `check_mode: false`, so it also runs under `--check` (tag `secrets`)                                                                                    |
| Create per-service secret directories | Ensures `~/docker/<svc>/` exists for every template found, but only for a service that has a `compose.yml` (tag `secrets`)                                                                                                                                                                              |
| Render per-service secret files       | Renders each such `env.j2` to `~/docker/<svc>/.env`, mode `0600`, no diff output; same `compose.yml` condition (tag `secrets`)                                                                                                                                                                          |
| Render Dozzle's users file            | A block, only when the checkout has `services/dozzle/compose.yml` (tag `secrets`): asserts `dozzle_users` is a non-empty list of users with bcrypt `password_hash`es, creates `~/docker/dozzle/`, and renders `users.yml.j2` to `users.yml`, mode `0600`, no diff output                                |
| Create host directories…              | Creates each `services_host_dirs` path (with `become`), owned by the SSH user, mode per entry (default `0755`), so Docker never creates a bind-mount source as root; only for a service that has a `compose.yml` in the checkout; not under `--tags secrets`, and `run.py nas-deploy` / CI never run it |
| Look up the host render group         | `getent group render`; feeds the next task                                                                                                                                                                                                                                                              |
| Assert Jellyfin's group_add matches…  | Fails the run when the checkout's `services/jellyfin/compose.yml` `group_add` lacks the host's `render` GID, which would silently drop Jellyfin back to CPU transcoding                                                                                                                                 |
| Deploy all services                   | Runs `~/docker/deploy.sh all` as the SSH user, async (3600 s, polled every 15 s); changed only when containers start, recreate, create, or pull; skipped under `--check`                                                                                                                                |

## Variables

| Variable              | Default                                 | Purpose                                                                  |
| --------------------- | --------------------------------------- | ------------------------------------------------------------------------ |
| `services_target_dir` | `~/docker` (the SSH user's home)        | Must match `docker_dir` in the `docker` role                             |
| `services_source_dir` | `{{ playbook_dir }}/../services`        | The checkout's `services/` on the machine running Ansible                |
| `services_host_dirs`  | copyparty's, Homarr's and Immich's dirs | `{service, path[, mode]}` bind-mount sources to create before the deploy |

## Per-service secrets

A service that needs a secret ships `services/<svc>/env.j2` and sets `env_file: <svc>/.env` in its `compose.yml`
(relative to `~/docker`, because `deploy.sh` passes `--project-directory ~/docker`). The template's variables come from
the inventory.

The directory and render tasks run only for a service whose `compose.yml` exists in the checkout. A disabled service
(`compose.yml.disabled`) has no consumer for its secret, and its variable may be undefined, so it is skipped.
`services/pihole/env.j2` (variable `pihole_web_password`) is the only template today and PiHole is disabled, so nothing
is rendered and `pihole_web_password` is not needed; re-enabling PiHole makes it required. Dozzle is the one service
with a rendered file beyond `.env`: its login needs `/data/users.yml`, so `dozzle_users` (a list of `username`,
`password_hash`, optional `name`) is required while `services/dozzle/compose.yml` exists. See
[Secrets](../../services/README.md#secrets) for the rest of the secret flow.

## Host directories

A container that runs as uid 1000 cannot write to a bind-mount source Docker creates for it, because Docker creates a
missing one as root. `services_host_dirs` lists the sources that need to exist first, each tied to the service that
mounts it, with an optional `mode` (Postgres needs `0700`). The task creates them for enabled services; a service with
only `compose.yml.disabled` gets none. It does not run under `--tags secrets`, and `run.py nas-deploy` and CI never run
it, so provision before a service first starts. Add an entry when a service mounts a writable host path; a unit test
fails when a listed service mounts one that has no entry.

## Tags and running

```bash
python3 run.py nas-provision --tags services          # the whole role: sync, secrets, deploy
python3 run.py nas-provision --tags secrets           # rotate secrets only; then: run.py nas-deploy <svc>
```

The playbook include carries the tags `services` and `secrets`, and `apply` hands `services` to every task in the role.
A tag on `include_role` selects only the include itself, so `--tags secrets` reaches just the tasks that carry it: the
discovery, directory, and render tasks, and the Dozzle users-file block. The sync, the host directories, and the deploy
do not run.

Under `--check` the discovery task still runs and the deploy is skipped.

The sync pushes the working tree of the machine running Ansible, as `run.py nas-deploy` does; a later CI deploy of
`main` supersedes a branch deploy for any service it changes.

## Related

- [`services/README.md`](../../services/README.md): the Compose definitions, secrets, and deploy routes
- [`roles/docker/README.md`](../docker/README.md): the engine, `~/docker`, and `deploy.sh` this role depends on
