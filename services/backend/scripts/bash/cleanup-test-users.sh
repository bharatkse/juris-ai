#!/usr/bin/env bash
# Delete test users created by manual real-stack checks, and everything that
# belongs to them, from the local dev database. Dry run by default: prints
# what would be deleted and rolls back. --apply deletes, in one transaction.
#
#   bash services/backend/scripts/bash/cleanup-test-users.sh                 # dry run
#   bash services/backend/scripts/bash/cleanup-test-users.sh --apply         # delete
#   bash services/backend/scripts/bash/cleanup-test-users.sh --pattern 'x-%@example.com' [--apply]
#
# Default patterns: debugmode-%@example.com and rtsettings-%@example.com
# (the real-stack checks' users). Deletes, in foreign-key order: approvals,
# agent actions, conversation events, conversations (library rows cascade),
# their settings-audit rows, then the users (usage records and memories
# cascade). compliance_log rows are append-only by design and are kept.
# Runs as the schema owner inside the juris_ai_postgres container.

set -euo pipefail

apply=false
patterns=()
while [[ $# -gt 0 ]]; do
  case "$1" in
    --apply) apply=true ;;
    --pattern) patterns+=("$2"); shift ;;
    -h|--help) sed -n '2,16p' "$0"; exit 0 ;;
    *) echo "Unknown argument: $1" >&2; exit 2 ;;
  esac
  shift
done
if [[ ${#patterns[@]} -eq 0 ]]; then
  patterns=('debugmode-%@example.com' 'rtsettings-%@example.com')
fi

for pattern in "${patterns[@]}"; do
  if [[ ! "$pattern" =~ ^[A-Za-z0-9._%+-]+@example\.com$ ]]; then
    echo "Refusing pattern '$pattern': only test addresses at example.com." >&2
    exit 2
  fi
done

where=""
for pattern in "${patterns[@]}"; do
  where+="${where:+ or }email like '${pattern}'"
done

end=$([[ "$apply" == true ]] && echo "commit" || echo "rollback")

sql=$(cat <<SQL
\\set ON_ERROR_STOP on
begin;
create temp table doomed_users on commit drop as select id, email from users where ${where};
create temp table doomed_conversations on commit drop as
  select id from conversations where user_id in (select id from doomed_users);
create temp table doomed_events on commit drop as
  select id from conversation_events where conversation_id in (select id from doomed_conversations);
create temp table doomed_actions on commit drop as
  select id from agent_actions
  where user_id in (select id from doomed_users)
     or conversation_event_id in (select id from doomed_events);

\\echo '== Before'
select 'users' as table_name, count(*) from doomed_users
union all select 'conversations', count(*) from doomed_conversations
union all select 'conversation_events', count(*) from doomed_events
union all select 'agent_actions', count(*) from doomed_actions
union all select 'approvals', count(*) from approvals
  where agent_action_id in (select id from doomed_actions)
     or requested_by in (select id from doomed_users) or approved_by in (select id from doomed_users)
union all select 'system_settings_audit', count(*) from system_settings_audit
  where changed_by in (select id from doomed_users)
union all select 'usage_records (cascade)', count(*) from usage_records where user_id in (select id from doomed_users)
union all select 'user_memories (cascade)', count(*) from user_memories where user_id in (select id from doomed_users);

delete from approvals
  where agent_action_id in (select id from doomed_actions)
     or requested_by in (select id from doomed_users) or approved_by in (select id from doomed_users);
delete from agent_actions where id in (select id from doomed_actions);
delete from conversation_events where id in (select id from doomed_events);
delete from conversations where id in (select id from doomed_conversations);
delete from system_settings_audit where changed_by in (select id from doomed_users);
delete from users where id in (select id from doomed_users);

\\echo '== After (inside the transaction)'
select 'users matching' as table_name, count(*) from users where ${where};

${end};
SQL
)

echo "Mode: $([[ "$apply" == true ]] && echo APPLY || echo 'DRY RUN (rolled back)')"
echo "Patterns: ${patterns[*]}"
docker exec -i juris_ai_postgres sh -c 'psql -q -U "$POSTGRES_USER" -d "$POSTGRES_DB"' <<<"$sql"

echo "== After (committed state)"
docker exec juris_ai_postgres sh -c "psql -U \"\$POSTGRES_USER\" -d \"\$POSTGRES_DB\" -tAc \"select count(*) from users where ${where}\"" \
  | sed 's/^/users matching: /'
