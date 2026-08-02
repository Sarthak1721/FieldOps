"""${message}

Revision ID: ${up_revision}
Revises: ${down_revision | comma,n}
Create Date: ${create_date}

"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa
${imports if imports else ""}

# Revision identifiers, used by Alembic to build the migration graph.
revision: str = ${repr(up_revision)}
down_revision: str | None = ${repr(down_revision)}
branch_labels: str | Sequence[str] | None = ${repr(branch_labels)}
depends_on: str | Sequence[str] | None = ${repr(depends_on)}


def upgrade() -> None:
    """Apply this migration."""
    ${upgrades if upgrades else "pass"}


def downgrade() -> None:
    """Revert this migration.

    ALWAYS write this, even though you hope never to run it. A migration you
    cannot reverse is a deploy you cannot roll back, which turns a five
    minute incident into an hour.

    Be honest about what is irreversible: dropping a column destroys its
    data, and downgrade() can restore the SCHEMA but never the CONTENTS. Say
    so in a comment rather than pretending otherwise.
    """
    ${downgrades if downgrades else "pass"}
