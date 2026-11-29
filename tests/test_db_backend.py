"""Chọn CSDL theo VSUB_DATABASE_URL: PostgreSQL khi triển khai, SQLite khi chạy một máy."""

from __future__ import annotations

import os
import sqlite3

import pytest
from sqlalchemy import create_engine

from backend import db as db_mod
from backend.db import Base, Film, Member, dialect_types


def test_khong_dat_bien_thi_dung_sqlite_trong_thu_muc_du_lieu(monkeypatch, workdir):
    monkeypatch.setattr(db_mod, "DATABASE_URL", "")
    monkeypatch.setattr(db_mod, "DB_PATH", workdir / "vsub.db")
    assert db_mod.database_url() == f"sqlite:///{workdir / 'vsub.db'}"


def test_dat_bien_thi_dung_dung_url_do(monkeypatch):
    monkeypatch.setattr(db_mod, "DATABASE_URL", "postgresql+psycopg://vidub:x@db:5432/vidub")
    assert db_mod.database_url() == "postgresql+psycopg://vidub:x@db:5432/vidub"


def test_ddl_nang_cap_doi_tu_vung_theo_csdl():
    assert dialect_types("postgresql") == {"blob": "BYTEA", "true": "TRUE"}
    assert dialect_types("sqlite") == {"blob": "BLOB", "true": "1"}
    ddl = "BOOLEAN NOT NULL DEFAULT {true}, {blob}"
    assert ddl.format(**dialect_types("postgresql")) == "BOOLEAN NOT NULL DEFAULT TRUE, BYTEA"


def test_engine_sqlite_bat_khoa_ngoai_va_wal(monkeypatch, workdir):
    monkeypatch.setattr(db_mod, "DATABASE_URL", "")
    monkeypatch.setattr(db_mod, "DB_PATH", workdir / "a.db")
    engine = db_mod._make_engine()
    try:
        with engine.connect() as conn:
            assert conn.exec_driver_sql("PRAGMA foreign_keys").scalar() == 1
            assert conn.exec_driver_sql("PRAGMA journal_mode").scalar() == "wal"
    finally:
        engine.dispose()


def test_engine_postgres_khong_chay_pragma_va_co_pre_ping(monkeypatch):
    # Không cần máy chủ thật: chỉ kiểm tra cách dựng engine
    monkeypatch.setattr(db_mod, "DATABASE_URL", "postgresql+psycopg://vidub:x@127.0.0.1:1/vidub")
    engine = db_mod._make_engine()
    try:
        assert engine.dialect.name == "postgresql"
        assert engine.pool._pre_ping is True
    finally:
        engine.dispose()


def test_khoa_ghi_dung_cau_lenh_theo_csdl():
    from backend.api import collaboration
    from backend.store import films

    class _Db:
        def __init__(self, name):
            self.name, self.sql = name, []

        def get_bind(self):
            return type("B", (), {"dialect": type("D", (), {"name": self.name})()})()

        def execute(self, stmt):
            self.sql.append(str(stmt))

    lite, pg = _Db("sqlite"), _Db("postgresql")
    collaboration.write_lock(lite)
    collaboration.write_lock(pg)
    assert lite.sql == ["BEGIN IMMEDIATE"]
    assert pg.sql == ["SELECT pg_advisory_xact_lock(7102026)"]
    # gắn video vào tập dùng cùng một khoá
    assert films.write_lock is db_mod.write_lock


# ------------------------------------------------------------ chép từ SQLite


def _sqlite_cu(path):
    """Một tệp SQLite như bản 29/11 để lại: có thành viên, phim, tập, chưa có cột mới nào."""
    with sqlite3.connect(path) as con:
        con.executescript("""
            CREATE TABLE studio_members (id INTEGER PRIMARY KEY, username VARCHAR(48) UNIQUE NOT NULL,
                password_hash VARCHAR(200) NOT NULL, created FLOAT NOT NULL, role VARCHAR(12) DEFAULT 'member',
                active BOOLEAN NOT NULL DEFAULT 1);
            INSERT INTO studio_members VALUES (1, 'thanhtra', 'h:1', 1.0, 'admin', 1), (3, 'khach', 'h:2', 2.0, 'member', 0);
            CREATE TABLE films (id VARCHAR(8) PRIMARY KEY, name VARCHAR(160) NOT NULL, url TEXT, created FLOAT NOT NULL,
                owner_id INTEGER REFERENCES studio_members(id));
            INSERT INTO films VALUES ('f1', 'Liêu Trai', '', 3.0, 1);
            CREATE TABLE episodes (id INTEGER PRIMARY KEY AUTOINCREMENT, film_id VARCHAR(8) NOT NULL, no INTEGER NOT NULL,
                title VARCHAR(160), duration FLOAT, job VARCHAR(32));
            INSERT INTO episodes (film_id, no, title, duration, job) VALUES ('f1', 1, 'Tập 1', 60.5, 'job1');
        """)


def test_chep_tu_sqlite_sang_csdl_trong_giu_id_va_kieu_dung_sai(workdir):
    src = workdir / "cu.db"
    _sqlite_cu(src)
    dst = create_engine(f"sqlite:///{workdir / 'moi.db'}", future=True)
    try:
        copied = db_mod.copy_from_sqlite(src, engine=dst)
        assert copied["studio_members"] == 2 and copied["films"] == 1 and copied["episodes"] == 1
        with dst.connect() as conn:
            rows = conn.execute(Member.__table__.select().order_by(Member.id)).all()
            assert [(r.id, r.username, r.role, r.active) for r in rows] ==                 [(1, "thanhtra", "admin", True), (3, "khach", "member", False)]
            assert rows[0].display_name == ""  # cột mới của bản sau được tạo với mặc định
            film = conn.execute(Film.__table__.select()).one()
            assert (film.name, film.owner_id) == ("Liêu Trai", 1)
    finally:
        dst.dispose()


def test_khong_chep_de_len_csdl_da_co_du_lieu(workdir):
    src = workdir / "cu.db"
    _sqlite_cu(src)
    dst = create_engine(f"sqlite:///{workdir / 'moi.db'}", future=True)
    try:
        Base.metadata.create_all(dst)
        with dst.begin() as conn:
            conn.execute(Member.__table__.insert().values(id=9, username="co_san", password_hash="h", created=0.0))
        with pytest.raises(ValueError, match="đã có dữ liệu"):
            db_mod.copy_from_sqlite(src, engine=dst)
    finally:
        dst.dispose()


def test_bao_ro_khi_dich_chinh_la_tep_nguon(workdir):
    src = workdir / "cu.db"
    _sqlite_cu(src)
    same = create_engine(f"sqlite:///{src}", future=True)
    try:
        with pytest.raises(ValueError, match="VSUB_DATABASE_URL"):
            db_mod.copy_from_sqlite(src, engine=same)
    finally:
        same.dispose()


def test_thieu_tep_nguon_bao_loi_ro(workdir):
    with pytest.raises(FileNotFoundError):
        db_mod.copy_from_sqlite(workdir / "khong_co.db", engine=create_engine("sqlite://"))


@pytest.mark.skipif(not os.environ.get("VSUB_TEST_DATABASE_URL"), reason="cần PostgreSQL thử (VSUB_TEST_DATABASE_URL)")
def test_chep_sang_postgres_dat_lai_khoa_tu_tang(workdir, tmp_db):
    """Sau khi chép, tài khoản đăng ký mới trên PostgreSQL phải nhận id sau id lớn nhất đã chép."""
    src = workdir / "cu.db"
    _sqlite_cu(src)
    engine = tmp_db
    assert engine.dialect.name == "postgresql"
    Base.metadata.drop_all(engine)
    db_mod.copy_from_sqlite(src, engine=engine)
    with engine.begin() as conn:
        conn.execute(Member.__table__.insert().values(username="moi", password_hash="h", created=5.0))
        new_id = conn.execute(Member.__table__.select().where(Member.username == "moi")).one().id
    assert new_id == 4
