#!/usr/bin/env bash
# Delete test users created by manual real-stack checks, and everything that
# belongs to them, from the local dev database. Dry run by default: prints
# what would be deleted and rolls back. --apply deletes, in one transaction.
#
#   bash services/juris-api/scripts/bash/cleanup-test-users.sh                 # dry run
#   bash services/juris-api/scripts/bash/cleanup-test-users.sh --apply         # delete
#   bash services/juris-api/scripts/bash/cleanup-test-users.sh --pattern 'x-%@example.com' [--apply]
#   ... --database juris_ai_db_test           # another database than the dev one
#   ... --expect 'users=3,conversations=5'    # roll back unless the counts are exactly these
#
# Default patterns: debugmode-%@example.com and rtsettings-%@example.com
# (the real-stack checks' users). Deletes, in foreign-key order: approvals,
# agent actions, messages, conversations (library rows cascade), then the
# users (refresh tokens, token usage, quota and rate counters, and memories
# cascade), and the saved agent state of their runs (agent_runs and LangGraph's
# checkpoint tables; a run without an agent_runs row is matched by its request
# ID, and left when that ID also belongs to a user who stays). Settings-audit
# rows are kept, with their user cleared, and so are
# compliance_log rows, which are append-only by design.
#
# --expect takes the names and counts a dry run printed, without the notes in
# brackets. A name left out must be 0. A different count rolls the whole
# transaction back.
# Runs as the schema owner inside the juris_ai_postgres container.

set -euo pipefail

apply=false
expect=""
database=""
patterns=()
while [[ $# -gt 0 ]]; do
  case "$1" in
    --apply) apply=true ;;
    --pattern) patterns+=("$2"); shift ;;
    --expect) expect="$2"; shift ;;
    --database) database="$2"; shift ;;
    -h|--help) sed -n '2,/^$/p' "$0"; exit 0 ;;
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

if [[ -n "$expect" && ! "$expect" =~ ^[a-z_]+=[0-9]+(,[a-z_]+=[0-9]+)*$ ]]; then
  echo "Refusing --expect '$expect': use name=count,name=count." >&2
  exit 2
fi

if [[ -n "$database" && ! "$database" =~ ^[a-z0-9_]+$ ]]; then
  echo "Refusing database name '$database'." >&2
  exit 2
fi
database="${database:-$(docker exec juris_ai_postgres printenv POSTGRES_DB)}"

where=""
for pattern in "${patterns[@]}"; do
  where+="${where:+ or }email like '${pattern}'"
done

end=$([[ "$apply" == true ]] && echo "commit" || echo "rollback")

check=""
if [[ -n "$expect" ]]; then
  check="do \$\$
declare differences text;
begin
  with expected as (
    select split_part(item, '=', 1) as name, split_part(item, '=', 2)::bigint as n
    from unnest(string_to_array('${expect}', ',')) as item
  )
  select string_agg(
    format('%s: expected %s, found %s', name, coalesce(e.n, 0), coalesce(f.n::text, 'no such name')), '; '
  )
  into differences
  from expected e full join found f using (name)
  where f.n is distinct from coalesce(e.n, 0);
  if differences is not null then
    raise exception 'counts differ, rolled back: %', differences;
  end if;
end \$\$;"
fi

sql=$(cat <<SQL
\\set ON_ERROR_STOP on
begin isolation level repeatable read;
create temp table doomed_users on commit drop as select id, email from users where ${where};
create temp table doomed_conversations on commit drop as
  select id from conversations where user_id in (select id from doomed_users);
create temp table doomed_messages on commit drop as
  select id from messages where conversation_id in (select id from doomed_conversations);
create temp table doomed_actions on commit drop as
  select id from agent_actions
  where user_id in (select id from doomed_users)
     or message_id in (select id from doomed_messages);
-- Their runs: recorded ones, and older ones by the request ID in the thread ID.
create temp table request_owners on commit drop as
  select m.request_id::text as request_id, c.user_id
    from messages m join conversations c on c.id = m.conversation_id
  union select l.request_id::text, l.user_id from compliance_log l where l.request_id is not null;
create temp table doomed_requests on commit drop as
  select request_id from request_owners group by request_id
  having bool_and(coalesce(user_id in (select id from doomed_users), false));
create temp table doomed_threads on commit drop as
  select thread_id from agent_runs where user_id in (select id from doomed_users)
  union
  select s.thread_id from (
    select thread_id from checkpoints union select thread_id from checkpoint_blobs
    union select thread_id from checkpoint_writes
  ) s
  where split_part(s.thread_id, ':', 1) in (select request_id from doomed_requests)
    and s.thread_id ~ '^[0-9a-f-]{36}(:guardrail-retry-[0-9]+)?\$'
    and not exists (select 1 from agent_runs r where r.thread_id = s.thread_id);

create temp table audit_total on commit drop as select count(*) as n from system_settings_audit;
create temp table found on commit drop as
select 1 as line, 'users' as name, '' as note, count(*) as n from doomed_users
union all select 2, 'conversations', '', count(*) from doomed_conversations
union all select 3, 'messages', '', count(*) from doomed_messages
union all select 4, 'agent_actions', '', count(*) from doomed_actions
union all select 5, 'approvals', '', count(*) from approvals
  where agent_action_id in (select id from doomed_actions)
     or requested_by in (select id from doomed_users) or approved_by in (select id from doomed_users)
union all select 6, 'system_settings_audit', 'kept, user cleared', count(*) from system_settings_audit
  where changed_by in (select id from doomed_users)
union all select 7, 'refresh_tokens', 'cascade', count(*) from refresh_tokens where user_id in (select id from doomed_users)
union all select 8, 'llm_call_token_usage', 'cascade', count(*) from llm_call_token_usage where user_id in (select id from doomed_users)
union all select 9, 'user_token_quota_usage', 'cascade', count(*) from user_token_quota_usage where user_id in (select id from doomed_users)
union all select 10, 'user_request_rate_counters', 'cascade', count(*) from user_request_rate_counters where user_id in (select id from doomed_users)
union all select 11, 'user_memories', 'cascade', count(*) from user_memories where user_id in (select id from doomed_users)
union all select 12, 'agent_runs', '', count(*) from agent_runs where thread_id in (select thread_id from doomed_threads)
union all select 13, 'checkpoints', '', count(*) from checkpoints where thread_id in (select thread_id from doomed_threads)
union all select 14, 'checkpoint_blobs', '', count(*) from checkpoint_blobs where thread_id in (select thread_id from doomed_threads)
union all select 15, 'checkpoint_writes', '', count(*) from checkpoint_writes where thread_id in (select thread_id from doomed_threads);

\\echo '== Before'
select name || case when note = '' then '' else ' (' || note || ')' end as table_name, n as count
from found order by line;
${check}
delete from checkpoint_writes where thread_id in (select thread_id from doomed_threads);
delete from checkpoint_blobs where thread_id in (select thread_id from doomed_threads);
delete from checkpoints where thread_id in (select thread_id from doomed_threads);
delete from agent_runs where thread_id in (select thread_id from doomed_threads);
delete from approvals
  where agent_action_id in (select id from doomed_actions)
     or requested_by in (select id from doomed_users) or approved_by in (select id from doomed_users);
delete from agent_actions where id in (select id from doomed_actions);
delete from messages where id in (select id from doomed_messages);
delete from conversations where id in (select id from doomed_conversations);
delete from users where id in (select id from doomed_users);

\\echo '== After (inside the transaction)'
select 'users matching' as table_name, count(*) from users where ${where};
do \$\$
begin
  if (select count(*) from system_settings_audit) <> (select n from audit_total) then
    raise exception 'settings-audit rows were lost; rolled back';
  end if;
end \$\$;

${end};
SQL
)

echo "Mode: $([[ "$apply" == true ]] && echo APPLY || echo 'DRY RUN (rolled back)')"
echo "Database: $database"
echo "Patterns: ${patterns[*]}"
docker exec -i juris_ai_postgres sh -c 'psql -q -U "$POSTGRES_USER" -d "$1"' sh "$database" <<<"$sql"

echo "== After (committed state)"
docker exec juris_ai_postgres sh -c "psql -U \"\$POSTGRES_USER\" -d $database -tAc \"select count(*) from users where ${where}\"" \
  | sed 's/^/users matching: /'
