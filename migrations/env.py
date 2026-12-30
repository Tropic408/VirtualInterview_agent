from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool

from app.core.config import settings
from app.models.base import Base
import app.models.interview  # noqa: F401  register model metadata

config = context.config
config.set_main_option("sqlalchemy.url", settings.mysql_dsn.replace("%", "%%"))
if config.config_file_name is not None:
    # disable_existing_loggers=False：Alembic 初始化日志配置时不要禁用应用
    # 已创建的 logger，否则同进程内后续测试的 caplog 会捕获不到业务日志。
    fileConfig(config.config_file_name, disable_existing_loggers=False)

target_metadata = Base.metadata


def include_object(obj, name, type_, reflected, compare_to):
    """忽略库里存在、但 ORM 模型里没有的历史表（如 documents）。

    documents 是早期入库脚本建的表，现在没有对应模型；不忽略的话
    autogenerate 会生成 drop_table，一次误迁移就会把历史数据删掉。
    """
    if type_ == "table" and reflected and compare_to is None:
        return False
    return True


def run_migrations_offline() -> None:
    context.configure(
        url=settings.mysql_dsn,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
        include_object=include_object,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
            include_object=include_object,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
