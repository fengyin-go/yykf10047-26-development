"""Durable module records; a write transaction holds its snapshot through validation."""

from contextlib import closing, contextmanager
from contextvars import ContextVar
import json
import os
from pathlib import Path
import sqlite3

from app.seed import SEED_ROWS


class Store:
    def __init__(self):
        self.path = Path(os.environ.get("WORKBENCH_DB", "runtime/workbench.sqlite3"))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.active = ContextVar("workbench_transaction", default=None)
        with closing(self.connect()) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS modules (name TEXT PRIMARY KEY, records TEXT NOT NULL)"
            )
            db.executemany(
                "INSERT OR IGNORE INTO modules VALUES (?,?)",
                [
                    (name, json.dumps(rows, ensure_ascii=False))
                    for name, rows in SEED_ROWS.items()
                ],
            )

    def connect(self):
        return sqlite3.connect(self.path, timeout=10)

    @contextmanager
    def edit(self, module):
        """改写单个模块；保留旧入口，内部统一走多模块事务。"""
        with self.edit_many(module):
            yield

    @contextmanager
    def edit_many(self, *modules):
        """在一个写事务里原子改写多个模块。

        启用判定、证据签收和班组委托会同时读写 method / validation /
        enablement / commission。所有参与方都必须先进入同一个 BEGIN
        IMMEDIATE，才能避免“启用与证据批准同时提交”时各自看到旧快照，
        也避免中断重试把某一范围的证据算到另一个范围。
        """
        ordered = tuple(dict.fromkeys(modules))
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            records = {module: self.read(db, module) for module in ordered}
            token = self.active.set((db, records))
            try:
                yield records
                for module, module_records in records.items():
                    db.execute(
                        "UPDATE modules SET records=? WHERE name=?",
                        (json.dumps(module_records, ensure_ascii=False), module),
                    )
            finally:
                self.active.reset(token)

    @contextmanager
    def view(self, *modules):
        """在一个只读事务里读取多个模块的一致快照。"""
        ordered = tuple(dict.fromkeys(modules))
        with closing(self.connect()) as db:
            db.execute("BEGIN")
            records = {module: self.read(db, module) for module in ordered}
            token = self.active.set((db, records))
            try:
                yield records
            finally:
                self.active.reset(token)
                db.rollback()

    @staticmethod
    def read(db, module):
        row = db.execute(
            "SELECT records FROM modules WHERE name=?", (module,)
        ).fetchone()
        return json.loads(row[0]) if row else []

    def module_names(self):
        return sorted(SEED_ROWS)

    MODULE_ORDER = ("method", "validation", "enablement", "commission")

    def ordered_module_names(self):
        """把启用判定相关模块排在一起，其余模块保持稳定顺序。"""
        names = sorted(SEED_ROWS)
        head = [name for name in self.MODULE_ORDER if name in names]
        return head + [name for name in names if name not in head]

    def rows(self, module):
        active = self.active.get()
        if active:
            db, records = active
            return records[module] if module in records else self.read(db, module)
        with closing(self.connect()) as db:
            return self.read(db, module)

    def find(self, module, entry_id):
        return next((row for row in self.rows(module) if row["id"] == entry_id), None)

    def overview(self):
        with closing(self.connect()) as db:
            modules = []
            for key, encoded in db.execute(
                "SELECT name, records FROM modules"
            ):
                rows = json.loads(encoded)
                modules.append(
                    dict(
                        name=key,
                        created=len(rows),
                        pending=sum(bool(r.get("pending")) for r in rows),
                        abnormal=sum(bool(r.get("abnormal")) for r in rows),
                    )
                )
        order = {name: index for index, name in
                 enumerate(self.ordered_module_names())}
        modules.sort(key=lambda row: order.get(row["name"], len(order)))
        cards = [{"label": "业务模块", "value": len(modules)}]
        for field, label in [
            ("created", "记录总数"),
            ("pending", "待处理"),
            ("abnormal", "异常量"),
        ]:
            cards.append({"label": label, "value": sum(row[field] for row in modules)})
        return {"cards": cards, "modules": modules}


store = Store()
