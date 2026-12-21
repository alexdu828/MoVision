"""迁移链结构 smoke 测试（评审补齐：迁移从未真正执行过的覆盖缺口）。

本机/CI 无 Postgres 时的替代验证：SQLAlchemy mock engine（PG 方言，只编译不执行）
按序跑全部 upgrade()/downgrade()，断言：
1. 每个迁移在 PG 方言下可编译（捕获语法/参数级错误）；
2. 0016 的关键 DDL 语义：template_id 放开 NOT NULL、外键 SET NULL、复合索引、下线键清理；
3. downgrade 可编译（可逆性静态验证）。

目录查询（pg_constraint / information_schema）返回桩行，走「存在旧结构」分支，
使条件清理路径也被编译覆盖。

有真实 PG 时（PATROL_TEST_PG_URL 指向空库）追加真跑 upgrade head → downgrade base
→ upgrade head 的往返 smoke；默认跳过。
"""

import importlib.util
import os
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

VERSIONS = Path(__file__).resolve().parents[1] / "migrations" / "versions"


class _Result:
    def __init__(self, rows):
        self._rows = rows

    def first(self):
        return self._rows[0] if self._rows else None

    def scalar(self):
        row = self.first()
        return row[0] if row else None

    def fetchall(self):
        return self._rows

    def __iter__(self):
        return iter(self._rows)


def _run(fname: str, direction: str) -> str:
    """在 PG 方言 mock engine 上编译执行一个迁移，返回全部 SQL 文本。"""
    dialect = sa.dialects.postgresql.dialect()
    lines: list[str] = []

    def executor(sql, *a, **k):
        text = str(sql.compile(dialect=dialect))
        lines.append(text)
        # 目录探测桩：旧外键/旧列/旧表均视为存在，覆盖条件清理分支
        if "pg_constraint" in text:
            return _Result([("fk_patrol_inspection_tasks_template_id",)])
        if "information_schema" in text:
            return _Result([("fk_legacy_config_id",)])
        return _Result([])

    engine = sa.create_mock_engine("postgresql://", executor)
    ctx = MigrationContext.configure(connection=engine)
    f = VERSIONS / fname
    spec = importlib.util.spec_from_file_location(f.stem, f)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    with Operations.context(ctx):
        getattr(mod, direction)()
    return "\n".join(lines)


def test_all_migrations_compile_pg_dialect():
    files = sorted(VERSIONS.glob("0*.py"))
    assert len(files) >= 17
    for f in files:
        stmts = _run(f.name, "upgrade")
        assert stmts.strip(), f"{f.name} upgrade 未产生任何 SQL"


def test_all_downgrades_compile_pg_dialect():
    for f in sorted(VERSIONS.glob("0*.py")):
        _run(f.name, "downgrade")  # 可编译即可逆性静态验证（0001 downgrade 允许空操作）


def test_0016_semantics():
    stmts = _run("0016_review_hardening.py", "upgrade")
    assert "ON DELETE SET NULL" in stmts
    assert "ix_patrol_tasks_status_finished" in stmts
    assert "DROP NOT NULL" in stmts
    assert "digest_daily_time" in stmts  # 下线键清理


def test_0016_downgrade_restores_cascade():
    stmts = _run("0016_review_hardening.py", "downgrade")
    assert "ON DELETE CASCADE" in stmts
    assert "DROP INDEX" in stmts


# 链头哨兵：新增迁移文件后，必须同步把 head 断言推进到新的最大 revision
# （另见 test_report_plans.py::test_migration_chain_head_0033 与 docs/生产部署手册.md §6）
def test_chain_linear_head_0033():
    prev = None
    for f in sorted(VERSIONS.glob("0*.py")):
        spec = importlib.util.spec_from_file_location(f.stem, f)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        assert mod.down_revision == prev, f"{f.name} 链断裂"
        prev = mod.revision
    assert prev == "0033", "迁移链头已变化：新增迁移后请同步更新本哨兵（含 test_report_plans.py 同名哨兵）"


def test_0031_settings_value_text():
    stmts = _run("0031_settings_value_text.py", "upgrade")
    assert "ALTER TABLE public.patrol_settings ALTER COLUMN value TYPE TEXT" in stmts


def test_0032_plan_detail_excel_columns():
    stmts = _run("0032_plan_detail_excel.py", "upgrade")
    assert "patrol_report_plans ADD COLUMN attach_detail_excel" in stmts
    assert "patrol_digest_reports ADD COLUMN detail_task_id" in stmts


def test_0017_biz_date_not_null():
    stmts = _run("0017_digest_biz_date_not_null.py", "upgrade")
    assert "SET NOT NULL" in stmts
    assert "biz_date IS NULL" in stmts  # 兜底回填


def test_0026_template_business_group_column():
    stmts = _run("0026_template_business_group.py", "upgrade")
    assert "ALTER TABLE public.patrol_inspection_templates ADD COLUMN business_group" in stmts
    assert "NOT NULL" in stmts


@pytest.mark.skipif(not os.getenv("PATROL_TEST_PG_URL"),
                    reason="需真实空库：PATROL_TEST_PG_URL=postgresql://…（真跑往返 smoke）")
def test_real_pg_roundtrip():
    from alembic.config import Config
    from alembic import command
    url = os.environ["PATROL_TEST_PG_URL"]
    cfg = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    cfg.set_main_option("sqlalchemy.url", url)
    os.environ.pop("PATROL_DB_HOST", None)  # 避免 env 覆盖测试 URL
    command.upgrade(cfg, "head")
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")