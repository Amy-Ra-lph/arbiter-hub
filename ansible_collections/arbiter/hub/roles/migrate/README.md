# arbiter.hub.migrate

Runs Alembic schema migrations inside the API container, with optional
database backup and single-revision rollback.

## Requirements

- Hub node with the `arbiter-hub-api` and `arbiter-hub-db` containers

## Role Variables

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `arbiter_db_password` | yes | — | Passed to Alembic via the API container |
| `arbiter_api_port` | no | `8400` | Health check port |
| `arbiter_backup_dir` | no | `/var/lib/arbiter-hub/backups` | pg_dump output |
| `arbiter_db_container` | no | `arbiter-hub-db` | Database container name |
| `arbiter_db_name` / `arbiter_db_user` | no | `arbiter` | pg_dump target |

## Task Files

- `main.yml` — wait for the API, run `alembic upgrade head`
- `backup_db.yml` — `pg_dump` to a timestamped file (mode 0600)
- `rollback.yml` — `alembic downgrade -1`

## Dependencies

None.

## Example Playbook

```yaml
- hosts: hub
  roles:
    - arbiter.hub.migrate
  vars:
    arbiter_db_password: !vault |
      $ANSIBLE_VAULT;1.1;AES256
      ...
```

## IdP Modes

Applies to all modes.
