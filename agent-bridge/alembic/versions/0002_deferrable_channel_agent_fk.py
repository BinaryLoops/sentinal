"""Make the channel<->agent circular FK deferrable

Revision ID: 0002_deferrable_channel_agent_fk
Revises: 0001_bridge_initial
Create Date: 2027-01-01

`channels.agent_key` and `agents.channel_key` reference each other with NOT
NULL columns, so the pair can only be inserted in one transaction when the
check is deferred to commit. Registration (ensure_agents) needs exactly that.
"""

from alembic import op

revision = "0002_deferrable_channel_agent_fk"
down_revision = "0001_bridge_initial"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint("fk_channels_agent_key", "channels", type_="foreignkey")
    op.create_foreign_key(
        "fk_channels_agent_key",
        "channels",
        "agents",
        ["agent_key"],
        ["agent_key"],
        deferrable=True,
        initially="deferred",
    )


def downgrade() -> None:
    op.drop_constraint("fk_channels_agent_key", "channels", type_="foreignkey")
    op.create_foreign_key(
        "fk_channels_agent_key",
        "channels",
        "agents",
        ["agent_key"],
        ["agent_key"],
    )
