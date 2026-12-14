"""兼容旧命令，将历史 M1 数据库升级到当前 Alembic 版本。

新部署请直接运行 ``alembic upgrade head``。保留此入口是为了兼容以前的
操作说明，它现在委托给版本化迁移，不再维护另一套 DDL。
"""
import pathlib
import sys

# 直接 python app/scripts/migrate_m1.py 时，sys.path[0] 是 app/scripts，
# 项目根在 parents[2]，不插进去 import app.xxx 会失败
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))

def main() -> None:
    from alembic import command
    from alembic.config import Config

    project_root = pathlib.Path(__file__).resolve().parents[2]
    command.upgrade(Config(str(project_root / "alembic.ini")), "head")


if __name__ == "__main__":
    main()
