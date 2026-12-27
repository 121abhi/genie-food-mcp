"""constrain dish spice level

Revision ID: 9468ea6eca29
Revises: 8ea4b2a1e782
Create Date: 2026-12-25 22:13:22.576737

"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "9468ea6eca29"
down_revision: str | Sequence[str] | None = "8ea4b2a1e782"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table("dishes") as batch_op:
        batch_op.create_check_constraint(
            "ck_dishes_spice_level",
            "spice_level BETWEEN 0 AND 5",
        )


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table("dishes") as batch_op:
        batch_op.drop_constraint("ck_dishes_spice_level", type_="check")
