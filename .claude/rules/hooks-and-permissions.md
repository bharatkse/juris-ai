# What hooks and permissions stop, and what to do instead

- **Destructive SQL words in a Bash command** are refused, also inside a heredoc
  that only writes a file. Create such a file with the Write tool.
- **`git add`, `commit`, `push`, `merge`, `reset`** are the user's. Hand over a
  commit script, saved outside `/tmp`, which can be run again after a failed
  commit. Then stop.
- **`.env*` and `migrations/versions/`** can't be edited. Name the `.env` change
  for the user to make; generate revisions with `make alembic-revision`.
- **A formatter runs after each Write and Edit.** Read the lines again before
  another edit there.
- **A refused call is not tried another way.** Do the rest, then say what is
  blocked and what it was for.
