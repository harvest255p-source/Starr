from logging.config import fileConfig
from alembic import context
from sqlalchemy import engine_from_config, pool
from pathlib import Path
from app.config import settings
from app.models import Base
config=context.config
if config.config_file_name: fileConfig(config.config_file_name)
target_metadata=Base.metadata
# Convert async URL to sync driver for Alembic.
url=settings.database_url.replace("sqlite+aiosqlite://","sqlite://").replace("postgresql+asyncpg://","postgresql+psycopg://")
if url.startswith("sqlite:///"):
    db_path=url.split("///",1)[1]
    Path(db_path).parent.mkdir(parents=True,exist_ok=True)
config.set_main_option("sqlalchemy.url",url.replace("%","%%"))
def run_migrations_offline():
    context.configure(url=url,target_metadata=target_metadata,literal_binds=True,dialect_opts={"paramstyle":"named"},compare_type=True)
    with context.begin_transaction(): context.run_migrations()
def run_migrations_online():
    connectable=engine_from_config(config.get_section(config.config_ini_section),prefix="sqlalchemy.",poolclass=pool.NullPool)
    with connectable.connect() as connection:
        context.configure(connection=connection,target_metadata=target_metadata,compare_type=True)
        with context.begin_transaction(): context.run_migrations()
if context.is_offline_mode(): run_migrations_offline()
else: run_migrations_online()
