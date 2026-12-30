"""
Autogenerate for a label added to a native Postgres enum, which Alembic doesn't
detect. env.py imports this, so `make alembic-revision` writes
op.add_enum_label() / op.drop_enum_label() into the revision.

Postgres can't drop a label, so the downgrade changes the rows that use it to
another label and rebuilds the type. The model says which one, on the column:
info={"downgrade_labels": {"NEW_LABEL": "OLD_LABEL"}}. A new label without it is
left out of the revision, with a warning.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from alembic import util
from alembic.autogenerate import comparators, renderers
from alembic.operations import MigrateOperation, Operations
from sqlalchemy import Enum, text


@Operations.register_operation("add_enum_label")
class AddEnumLabelOp(MigrateOperation):
    def __init__(self, enum: str, label: str, **undo: Any) -> None:
        self.enum = enum
        self.label = label
        self.undo = undo

    @classmethod
    def add_enum_label(cls, operations: Operations, enum: str, label: str) -> None:
        operations.invoke(cls(enum, label))

    def reverse(self) -> DropEnumLabelOp:
        return DropEnumLabelOp(self.enum, self.label, **self.undo)


@Operations.register_operation("drop_enum_label")
class DropEnumLabelOp(MigrateOperation):
    def __init__(
        self,
        enum: str,
        label: str,
        *,
        replace_with: str,
        remaining: Sequence[str],
        columns: Sequence[tuple[str, str]],
    ) -> None:
        self.enum = enum
        self.label = label
        self.replace_with = replace_with
        self.remaining = list(remaining)
        self.columns = list(columns)

    @classmethod
    def drop_enum_label(cls, operations: Operations, enum: str, label: str, **options: Any) -> None:
        operations.invoke(cls(enum, label, **options))

    def reverse(self) -> AddEnumLabelOp:
        return AddEnumLabelOp(self.enum, self.label)


@Operations.implementation_for(AddEnumLabelOp)
def _add(operations: Operations, operation: AddEnumLabelOp) -> None:
    # Allowed in a transaction since Postgres 12, as long as the same
    # transaction doesn't use the label.
    operations.execute(
        text(f"ALTER TYPE {operation.enum} ADD VALUE IF NOT EXISTS '{operation.label}'")
    )


@Operations.implementation_for(DropEnumLabelOp)
def _drop(operations: Operations, operation: DropEnumLabelOp) -> None:
    enum, old = operation.enum, f"{operation.enum}_old"
    for table, column in operation.columns:
        operations.execute(
            text(
                f"UPDATE {table} SET {column} = '{operation.replace_with}' "
                f"WHERE {column} = '{operation.label}'"
            )
        )
    labels = ", ".join(f"'{label}'" for label in operation.remaining)
    operations.execute(text(f"ALTER TYPE {enum} RENAME TO {old}"))
    operations.execute(text(f"CREATE TYPE {enum} AS ENUM ({labels})"))
    for table, column in operation.columns:
        operations.execute(
            text(
                f"ALTER TABLE {table} ALTER COLUMN {column} TYPE {enum} "
                f"USING {column}::text::{enum}"
            )
        )
    operations.execute(text(f"DROP TYPE {old}"))


@renderers.dispatch_for(AddEnumLabelOp)
def _render_add(autogen_context: Any, operation: AddEnumLabelOp) -> str:
    return f"op.add_enum_label({operation.enum!r}, {operation.label!r})"


@renderers.dispatch_for(DropEnumLabelOp)
def _render_drop(autogen_context: Any, operation: DropEnumLabelOp) -> str:
    return (
        f"op.drop_enum_label({operation.enum!r}, {operation.label!r}, "
        f"replace_with={operation.replace_with!r}, remaining={operation.remaining!r}, "
        f"columns={operation.columns!r})"
    )


@comparators.dispatch_for("schema")
def compare_enum_labels(autogen_context: Any, upgrade_ops: Any, schemas: Any) -> None:
    if autogen_context.dialect.name != "postgresql":
        return

    stored = {enum["name"]: enum["labels"] for enum in autogen_context.inspector.get_enums()}
    columns: dict[str, list[Any]] = {}
    for table in autogen_context.metadata.sorted_tables:
        for column in table.columns:
            if isinstance(column.type, Enum) and column.type.name in stored:
                columns.setdefault(str(column.type.name), []).append(column)

    for enum, users in columns.items():
        replacements = {
            label: replacement
            for column in users
            for label, replacement in column.info.get("downgrade_labels", {}).items()
        }
        for label in users[0].type.enums:
            if label in stored[enum]:
                continue
            if label not in replacements:
                util.warn(
                    f"{enum} has no label {label} in the database, and its column's "
                    '"downgrade_labels" doesn\'t name it: left out of the revision.'
                )
                continue
            upgrade_ops.ops.append(
                AddEnumLabelOp(
                    enum,
                    label,
                    replace_with=replacements[label],
                    remaining=stored[enum],
                    columns=[(column.table.name, column.name) for column in users],
                )
            )
