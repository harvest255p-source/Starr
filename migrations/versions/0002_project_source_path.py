"""Add source archive path for uploaded user projects."""
from alembic import op
import sqlalchemy as sa

revision = "0002_project_source_path"
down_revision = "0001_initial"
branch_labels = None
depends_on = None

def upgrade():
    bind = op.get_bind()
    columns = {column["name"] for column in sa.inspect(bind).get_columns("projects")}
    if "source_path" not in columns:
        with op.batch_alter_table("projects") as batch:
            batch.add_column(sa.Column("source_path", sa.Text(), nullable=True))

def downgrade():
    bind = op.get_bind()
    columns = {column["name"] for column in sa.inspect(bind).get_columns("projects")}
    if "source_path" in columns:
        with op.batch_alter_table("projects") as batch:
            batch.drop_column("source_path")
