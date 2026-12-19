#!/bin/sh
set -eu
umask 077

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
BUNDLE_DIR=$(CDPATH= cd -- "$SCRIPT_DIR/.." && pwd)
ROOT_DIR=${LENS_DEPLOY_DIR:-$BUNDLE_DIR}
version=${1:-}
if ! printf '%s' "$version" | grep -Eq '^v[0-9]+\.[0-9]+\.[0-9]+$'; then
  printf 'Usage: upgrade.sh vX.Y.Z\n' >&2
  exit 1
fi
for file in .env backend.env user-service.env compose.yml; do
  [ -f "$ROOT_DIR/$file" ] || { printf 'Missing runtime file: %s\n' "$file" >&2; exit 1; }
done
set -a
. "$ROOT_DIR/.env"
set +a
export PGPASSWORD="${POSTGRES_PASSWORD:-}"

current_compose() {
  docker compose --project-directory "$ROOT_DIR" --env-file "$ROOT_DIR/.env" -f "$ROOT_DIR/compose.yml" "$@"
}

target_compose() {
  LENS_VERSION="$version" docker compose --project-directory "$ROOT_DIR" --env-file "$ROOT_DIR/.env" -f "$BUNDLE_DIR/compose.yml" "$@"
}

install_bundle() {
  if [ "$BUNDLE_DIR" = "$ROOT_DIR" ]; then
    return
  fi
  for file in compose.yml .env.example backend.env.example user-service.env.example README.md install.sh; do
    cp "$BUNDLE_DIR/$file" "$ROOT_DIR/$file"
  done
  for file in lens doctor.sh upgrade.sh prepare-identity.sh; do
    cp "$BUNDLE_DIR/scripts/$file" "$ROOT_DIR/scripts/$file"
  done
}

current_compose config -q
legacy=$(current_compose exec -T postgres psql -U lens -d lens -Atc \
  "SELECT to_regclass('public.auth_users') IS NOT NULL")
if [ "$legacy" != f ]; then
  printf 'Legacy identity tables remain. Complete the documented stopped-write account import and 0099 cutover before routine upgrade.\n' >&2
  exit 1
fi
current_revision=$(current_compose exec -T postgres psql -U lens -d lens -Atc \
  'SELECT version_num FROM alembic_version')
case "$current_revision" in
  20261118_0103|b71000000006|20261211_0121|20261219_0130) ;;
  *)
    printf 'Routine upgrade supports 20261118_0103, b71000000006, 20261211_0121 or 20261219_0130. Current revision is %s. Restore the last verified recovery point before retrying.\n' "$current_revision" >&2
    exit 1
    ;;
esac

target_compose config -q
target_services=$(target_compose config --services)
target_compose pull

backup=
archive_db=
capture_dir=$(mktemp -d "${TMPDIR:-/tmp}/lens-upgrade-capture.XXXXXX")
finished=false
backup_ready=false
cleanup_capture=false

state_value() {
  key="$1"
  sed -n "s/^${key}=//p" "$backup/state.env" | tail -n 1
}

write_state() {
  stage="$1"
  {
    printf 'version=%s\n' "$version"
    printf 'stage=%s\n' "$stage"
    printf 'archive_db=%s\n' "$archive_db"
  } > "$backup/state.env"
  chmod 600 "$backup/state.env"
}

select_backup() {
  if [ -n "${LENS_UPGRADE_BACKUP:-}" ]; then
    backup=$LENS_UPGRADE_BACKUP
  elif [ -d "$ROOT_DIR/backups" ]; then
    for candidate in "$ROOT_DIR"/backups/*-"$version".*; do
      [ -d "$candidate" ] || continue
      backup=$candidate
    done
  fi
  [ -n "$backup" ] && [ -d "$backup" ] || {
    printf 'No resumable backup was supplied. Set LENS_UPGRADE_BACKUP to the verified maintenance backup.\n' >&2
    exit 1
  }
  [ -f "$backup/state.env" ] || {
    printf 'Backup %s has no staged upgrade state.\n' "$backup" >&2
    exit 1
  }
  [ "$(state_value version)" = "$version" ] || {
    printf 'Backup %s belongs to another release version.\n' "$backup" >&2
    exit 1
  }
  archive_db=$(state_value archive_db)
  if [ -n "$archive_db" ]; then
    case "$archive_db" in
      lens_archive_[0-9_]*) ;;
      *) printf 'Backup %s contains an invalid archive database identity.\n' "$backup" >&2; exit 1 ;;
    esac
  fi
  backup_ready=true
}

on_exit() {
  result=$?
  if [ "$finished" != true ]; then
    for service in $target_services; do
      [ "$service" = postgres ] || target_compose stop "$service" >/dev/null 2>&1 || true
    done
    if [ "$backup_ready" = true ]; then
      printf 'Upgrade stopped in maintenance mode. Restore %s with the matching old images/configuration; no schema downgrade was attempted.\n' "$backup" >&2
    else
      printf 'Backup is incomplete; no migration was started. Keep maintenance mode and inspect %s.\n' "$capture_dir" >&2
    fi
    if [ -n "$archive_db" ]; then
      printf 'The independently restored intermediate database %s was retained for review.\n' "$archive_db" >&2
    fi
  elif [ "$cleanup_capture" = true ]; then
    rm -rf "$capture_dir"
  fi
  exit "$result"
}
trap on_exit EXIT

services=$(current_compose config --services)
for service in $services; do
  [ "$service" = postgres ] || current_compose stop "$service"
done

if [ "$current_revision" = 20261118_0103 ] && [ -z "${LENS_UPGRADE_BACKUP:-}" ]; then
  mkdir -p "$ROOT_DIR/backups"
  old_backups_dir="$ROOT_DIR/backups"
  if [ ! -d "$old_backups_dir" ]; then
    old_backups_dir="$capture_dir/empty-backups"
    mkdir -p "$old_backups_dir"
  fi
  target_compose run --rm --no-deps \
    -v "$ROOT_DIR/data:/inventory/data:ro,z" \
    -v "$capture_dir:/reports:rw,z" \
    backend python scripts/verify_installation_files.py /inventory/data --report /reports/data.json
  target_compose run --rm --no-deps \
    -v "$old_backups_dir:/inventory/backups:ro,z" \
    -v "$capture_dir:/reports:rw,z" \
    backend python scripts/verify_installation_files.py /inventory/backups --report /reports/old-backups.json

  tar -czf "$capture_dir/old-backups.tgz" -C "$old_backups_dir" .
  backup=$(mktemp -d "$ROOT_DIR/backups/$(date -u +%Y%m%dT%H%M%SZ)-$version.XXXXXX")
  chmod 700 "$backup"
  cp "$capture_dir/data.json" "$backup/data-inventory.json"
  cp "$capture_dir/old-backups.json" "$backup/old-backups-inventory.json"
  cp "$capture_dir/old-backups.tgz" "$backup/old-backups.tgz"
  current_compose exec -T postgres pg_dump -U lens -Fc lens > "$backup/lens.dump"
  current_compose exec -T postgres pg_dump -U lens -Fc lens_users > "$backup/lens_users.dump"
  current_compose exec -T postgres pg_restore --list < "$backup/lens.dump" > /dev/null
  current_compose exec -T postgres pg_restore --list < "$backup/lens_users.dump" > /dev/null
  tar -czf "$backup/runtime.tgz" -C "$ROOT_DIR" .env backend.env user-service.env compose.yml scripts identity-certs public-tls
  [ -f "$ROOT_DIR/model-secrets/model-key" ] || { printf 'Missing model-secrets/model-key\n' >&2; exit 1; }
  cp "$ROOT_DIR/model-secrets/model-key" "$backup/model-key"
  chmod 600 "$backup/model-key"
  tar -czf "$backup/resources.tgz" -C "$ROOT_DIR" data
  current_compose exec -T postgres psql -U lens -d postgres -Atc \
    "SELECT rolname, rolsuper, rolinherit, rolcreaterole, rolcreatedb, rolcanlogin, rolreplication, rolbypassrls FROM pg_roles WHERE rolname IN ('lens', 'lens_users') ORDER BY rolname" \
    > "$backup/roles.txt"
  current_compose exec -T postgres psql -U lens -d postgres -Atc \
    "SELECT datname, pg_encoding_to_char(encoding), datcollate, datctype FROM pg_database WHERE datname IN ('lens', 'lens_users') ORDER BY datname" \
    > "$backup/databases.txt"
  (
    cd "$backup"
    sha256sum data-inventory.json old-backups-inventory.json lens.dump lens_users.dump \
      runtime.tgz resources.tgz old-backups.tgz model-key roles.txt databases.txt \
      > checksums.sha256
  )
  backup_ready=true
  write_state capture
else
  select_backup
fi

install_bundle

if [ "$current_revision" = 20261118_0103 ]; then
  LENS_DEPLOY_DIR="$ROOT_DIR" "$ROOT_DIR/scripts/prepare-identity.sh"
  export GOOSE_DBSTRING="postgres://lens_users:${LENS_USERS_PASSWORD:?Set LENS_USERS_PASSWORD}@postgres:5432/lens_users"
  target_compose run --rm --no-deps -e GOOSE_DRIVER=postgres -e GOOSE_DBSTRING \
    --entrypoint goose user-service -dir /app/migrations up
  target_compose run --rm --no-deps backend alembic upgrade b71000000006
  current_revision=b71000000006
  write_state intermediate_schema
fi

if [ "$current_revision" = b71000000006 ]; then
  if [ -z "$archive_db" ]; then
    intermediate="$backup/intermediate.dump"
    target_compose exec -T postgres pg_dump -U lens -Fc lens > "$intermediate"
    target_compose exec -T postgres pg_restore --list < "$intermediate" > /dev/null
    archive_db="lens_archive_$(date -u +%Y%m%d%H%M%S)_$$"
    target_compose exec -T postgres psql -U lens -d postgres -v ON_ERROR_STOP=1 \
      -c "CREATE DATABASE \"$archive_db\" OWNER lens"
    target_compose exec -T postgres pg_restore --exit-on-error -U lens -d "$archive_db" < "$intermediate"
    write_state intermediate_archive
  fi
  [ -f "$backup/agents.json" ] || {
    conversation_ids=$(target_compose exec -T postgres psql -U lens -d lens -Atc \
      'SELECT conversation_id FROM chat_conversations ORDER BY conversation_id')
    mkdir -p "$backup/conversation-paths"
    if [ -n "$conversation_ids" ]; then
      printf '%s\n' "$conversation_ids" | while IFS= read -r conversation_id; do
        [ -n "$conversation_id" ] || continue
        case "$conversation_id" in
          *[!A-Za-z0-9_-]*) printf 'Unsafe Conversation ID from database: %s\n' "$conversation_id" >&2; exit 1 ;;
        esac
        target_compose run --rm --no-deps backend python scripts/backfill_conversations.py "$conversation_id" \
          > "$backup/conversation-paths/$conversation_id.json"
      done
    fi
    target_compose run --rm --no-deps backend python scripts/backfill_agent_tasks.py > "$backup/agents.json"
    write_state chat_backfill
  }
  target_compose run --rm --no-deps \
    -e LENS_AGENT_BACKFILL_REVIEWED="${LENS_AGENT_BACKFILL_REVIEWED:-false}" \
    -v "$backup:/upgrade-backup:ro,z" backend python -c '
import json, os, sys
report = json.loads(open("/upgrade-backup/agents.json", encoding="utf-8").read())
if report.get("unresolved") and os.environ.get("LENS_AGENT_BACKFILL_REVIEWED") != "true":
    print("Review agents.json unresolved entries before Chat retirement", file=sys.stderr)
    raise SystemExit(2)
'
  if [ ! -f "$backup/write-review.json" ]; then
    set +e
    target_compose run --rm --no-deps \
      -e PGHOST=postgres -e PGUSER=lens -e PGPASSWORD \
      -v "$backup:/upgrade-backup:rw,z" backend \
      python scripts/review_legacy_writes.py "$archive_db" --report /upgrade-backup/write-review.json
    review_status=$?
    set -e
    [ "$review_status" -eq 0 ] || [ "$review_status" -eq 2 ] || {
      printf 'Legacy write review failed with status %s.\n' "$review_status" >&2
      exit 1
    }
  fi
  [ -s "$backup/write-review.json" ] || { printf 'Legacy write review did not produce a report.\n' >&2; exit 1; }
  [ "${LENS_CHAT_WRITE_REVIEWED:-false}" = true ] || {
    printf 'Set LENS_CHAT_WRITE_REVIEWED=true after recording decisions from %s.\n' "$backup/write-review.json" >&2
    exit 1
  }
  if [ -n "${LENS_CHAT_WRITE_REVIEW_ACK_FILE:-}" ]; then
    [ -s "$LENS_CHAT_WRITE_REVIEW_ACK_FILE" ] || { printf 'Chat review acknowledgement file is empty or missing.\n' >&2; exit 1; }
    cp "$LENS_CHAT_WRITE_REVIEW_ACK_FILE" "$backup/chat-review-ack.txt"
    chmod 600 "$backup/chat-review-ack.txt"
  else
    printf 'Set LENS_CHAT_WRITE_REVIEW_ACK_FILE to the private operator decision record before continuing.\n' >&2
    exit 1
  fi
  [ "${LENS_CHAT_HISTORY_ARCHIVED:-false}" = true ] || {
    printf 'Set LENS_CHAT_HISTORY_ARCHIVED=true after reviewing %s.\n' "$backup/write-review.json" >&2
    exit 1
  }
  target_compose run --rm --no-deps backend alembic -x chat_history_archived=true upgrade 20261211_0121
  current_revision=20261211_0121
  write_state pipeline_review
fi

if [ "$current_revision" = 20261211_0121 ]; then
  [ -n "$archive_db" ] || { printf 'The staged backup has no intermediate archive database identity.\n' >&2; exit 1; }
  [ -f "$backup/pipeline.json" ] || target_compose run --rm --no-deps \
    -e PGHOST=postgres -e PGUSER=lens -e PGPASSWORD \
    -v "$backup:/upgrade-backup:rw,z" backend \
    python scripts/verify_migration.py pipeline "$archive_db" lens --report /upgrade-backup/pipeline.json
  [ "${LENS_PIPELINE_HISTORY_ARCHIVED:-false}" = true ] || {
    printf 'Set LENS_PIPELINE_HISTORY_ARCHIVED=true after reviewing %s.\n' "$backup/pipeline.json" >&2
    exit 1
  }
  if [ -n "${LENS_PIPELINE_HISTORY_ACK_FILE:-}" ]; then
    [ -s "$LENS_PIPELINE_HISTORY_ACK_FILE" ] || { printf 'PipelineRun acknowledgement file is empty or missing.\n' >&2; exit 1; }
    cp "$LENS_PIPELINE_HISTORY_ACK_FILE" "$backup/pipeline-review-ack.txt"
    chmod 600 "$backup/pipeline-review-ack.txt"
  else
    printf 'Set LENS_PIPELINE_HISTORY_ACK_FILE to the private operator decision record before continuing.\n' >&2
    exit 1
  fi
  target_compose run --rm --no-deps backend alembic -x pipeline_history_archived=true upgrade 20261219_0130
  current_revision=20261219_0130
  write_state cutover
fi

if [ "$current_revision" = 20261219_0130 ]; then
  select_backup
  workspace_source="$ROOT_DIR/data/backend/collections"
  workspace_target="$ROOT_DIR/data/backend/workspaces"
  if [ -d "$workspace_source" ]; then
    mkdir -p "$workspace_target"
    if [ ! -f "$backup/resource-move-started" ]; then
      if find "$workspace_target" -mindepth 1 -print -quit | grep -q .; then
        printf 'data/backend/workspaces is not empty before the recorded resource move. Review it before continuing.\n' >&2
        exit 1
      fi
      : > "$backup/resource-move-started"
      chmod 600 "$backup/resource-move-started"
    fi
    command -v rsync >/dev/null 2>&1 || { printf 'rsync is required to move collections to workspaces safely.\n' >&2; exit 1; }
    rsync -a --delete "$workspace_source/" "$workspace_target/"
    rsync -anc --delete "$workspace_source/" "$workspace_target/" > "$backup/resource-diff.txt"
    [ ! -s "$backup/resource-diff.txt" ] || { printf 'Workspace resource verification found differences.\n' >&2; exit 1; }
  else
    : > "$backup/resource-diff.txt"
    mkdir -p "$workspace_target"
  fi
  if [ ! -f "$backup/cutover.json" ]; then
    target_compose run --rm --no-deps \
      -e PGHOST=postgres -e PGUSER=lens -e PGPASSWORD \
      -v "$backup:/upgrade-backup:rw,z" \
      -v "$workspace_target:/upgrade-workspaces:ro,z" backend \
      python scripts/verify_migration.py cutover "$archive_db" lens \
        --backfill /upgrade-backup/agents.json \
        --workspaces /upgrade-workspaces \
        --report /upgrade-backup/cutover.json
  fi
  users_version=$(target_compose exec -T postgres psql -U lens_users -d lens_users -Atc \
    'SELECT version_id FROM goose_db_version ORDER BY id DESC LIMIT 1')
  [ "$users_version" = 6 ] || { printf 'Expected Goose 6 in lens_users, found %s.\n' "$users_version" >&2; exit 1; }
  target_compose up -d --wait --wait-timeout 180
  LENS_VERSION="$version" LENS_DEPLOY_DIR="$ROOT_DIR" "$ROOT_DIR/scripts/doctor.sh" --running
  # Keep the restored archive database for the maintenance report and rollback review.
  sed "s/^LENS_VERSION=.*/LENS_VERSION=$version/" "$ROOT_DIR/.env" > "$ROOT_DIR/.env.next"
  mv "$ROOT_DIR/.env.next" "$ROOT_DIR/.env"
  finished=true
  cleanup_capture=true
  printf 'Lens upgraded to %s; backup retained at %s\n' "$version" "$backup"
fi
