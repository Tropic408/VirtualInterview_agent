"""M1 迁移：给 interview_sessions 补 project_id / state_json 两列。

为什么写脚本而不是靠 init_models()：
create_all 只创建「不存在的表」，对已存在的表不做任何事。
如果直接跑 init_models，会得到「执行成功但列没加上」的假象，
排查起来非常费时间。这里先查 information_schema 再决定要不要 ALTER，
所以脚本可以反复执行。

回滚：
  ALTER TABLE interview_sessions DROP COLUMN state_json, DROP COLUMN project_id;
"""
import pathlib
import sys

# 直接 python app/scripts/migrate_m1.py 时，sys.path[0] 是 app/scripts，
# 项目根在 parents[2]，不插进去 import app.xxx 会失败
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))

from sqlalchemy import text

from app.core.db import engine

# 列名 -> DDL。AFTER 指定插入位置，纯粹为了 SHOW COLUMNS 时好读
WANTED = {
    "project_id": (
        "ALTER TABLE interview_sessions "
        "ADD COLUMN project_id VARCHAR(36) NULL AFTER position"
    ),
    "state_json": (
        "ALTER TABLE interview_sessions "
        "ADD COLUMN state_json TEXT NULL AFTER profile_json"
    ),
}


def main() -> None:
    with engine.begin() as conn:
        have = {
            r[0]
            for r in conn.execute(text(
                "SELECT COLUMN_NAME FROM information_schema.COLUMNS "
                "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'interview_sessions'"
            ))
        }
        for col, ddl in WANTED.items():
            if col in have:
                print(f"  {col} 已存在，跳过")
            else:
                conn.execute(text(ddl))
                print(f"  {col} 已添加")

        # 索引同样做幂等：information_schema.STATISTICS 里查得到就跳过
        exists = conn.execute(text(
            "SELECT COUNT(*) FROM information_schema.STATISTICS "
            "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'interview_sessions' "
            "AND INDEX_NAME = 'ix_interview_sessions_project_id'"
        )).scalar()
        if not exists:
            conn.execute(text(
                "CREATE INDEX ix_interview_sessions_project_id "
                "ON interview_sessions (project_id)"
            ))
            print("  索引 ix_interview_sessions_project_id 已创建")
        else:
            print("  索引已存在，跳过")

    print("迁移完成")


if __name__ == "__main__":
    main()
