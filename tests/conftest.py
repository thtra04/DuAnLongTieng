"""Cấu hình chung cho bộ kiểm thử."""

from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path

import pytest


@pytest.fixture
def workdir():
    """Thư mục tạm cho một test — thay cho `tmp_path` của pytest.

    Vì sao không dùng `tmp_path`: nó đi qua `make_numbered_dir_with_cleanup`,
    cơ chế đánh số + khoá + dọn thư mục cũ. Trên máy Windows này, mỗi lần lấy
    `tmp_path` mất **hơn 30 giây** trong khi `tempfile.mkdtemp()` thô chỉ mất
    dưới 1 ms (đo thật: 11 test dùng `tmp_path` ngốn ~350 giây, chính thân test
    chỉ chạy 0,03 giây). Bộ test mà chạy 6 phút thì không ai chạy nữa, nên ở
    đây tự tạo thư mục tạm và tự dọn.
    """
    path = Path(tempfile.mkdtemp(prefix="vsub-test-"))
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


@pytest.fixture
def studio_client():
    """Admin session for route tests that fabricate legacy jobs without an owner."""
    import secrets
    import time
    from fastapi.testclient import TestClient
    from backend.api.auth import COOKIE, digest
    from backend.db import LoginSession, Member, get_db
    from backend.main import app

    with TestClient(app, base_url="https://testserver") as client:
        token = secrets.token_urlsafe(32)
        with get_db() as db:
            member = Member(username="test-" + secrets.token_hex(8), password_hash="unused:unused", role="admin", created=0)
            db.add(member)
            db.flush()
            db.add(LoginSession(member_id=member.id, digest=digest(token), expires=time.time() + 3600))
        client.cookies.set(COOKIE, token)
        yield client


def postgres_url() -> str:
    """Đặt VSUB_TEST_DATABASE_URL=postgresql+psycopg://... để cả bộ test chạy trên PostgreSQL
    (CI có một việc riêng như vậy). Bỏ trống thì dùng SQLite tạm như trước."""
    return os.environ.get("VSUB_TEST_DATABASE_URL", "").strip()


def _lam_sach_postgres(engine):
    """Xoá sạch mọi bảng của CSDL thử, kể cả bảng test tạo bằng SQL tay ngoài metadata."""
    from sqlalchemy import text
    with engine.begin() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE"))
        conn.execute(text("CREATE SCHEMA public"))


@pytest.fixture(autouse=True, scope="session")
def _db_cach_ly():
    """Cả phiên test dùng DB tạm.

    Lifespan của app gọi `init_db()` — bất kỳ test nào mở `TestClient(app)` sẽ
    tạo bảng và migrate `films.json`. Không cách ly thì bộ test đụng thẳng vào
    `data/vsub.db` thật của người dùng.
    """
    from backend import db as db_mod

    path = Path(tempfile.mkdtemp(prefix="vsub-test-db-"))
    mp = pytest.MonkeyPatch()
    mp.setattr(db_mod, "DATA_DIR", path)
    mp.setattr(db_mod, "DB_PATH", path / "vsub.db")
    mp.setattr(db_mod, "DATABASE_URL", postgres_url())
    mp.setattr(db_mod, "_engine", None)
    mp.setattr(db_mod, "_SessionLocal", None)
    if postgres_url():
        _lam_sach_postgres(db_mod._get_engine())
    try:
        yield
    finally:
        if db_mod._engine is not None:
            db_mod._engine.dispose()
        mp.undo()
        shutil.rmtree(path, ignore_errors=True)


@pytest.fixture(autouse=True, scope="session")
def _hanviet_cach_ly():
    """Bộ thuật ngữ Hán Việt tự học ghi ra chỗ tạm: test dịch Trung → Việt có bộ thuật ngữ
    không được trộn thuật ngữ giả vào `data/hanviet_learned.json` thật của người dùng."""
    from backend.core import hanviet

    path = Path(tempfile.mkdtemp(prefix="vsub-test-hv-"))
    mp = pytest.MonkeyPatch()
    mp.setattr(hanviet, "LEARNED_PATH", path / "hanviet_learned.json")
    try:
        yield
    finally:
        mp.undo()
        shutil.rmtree(path, ignore_errors=True)


@pytest.fixture(autouse=True, scope="session")
def _job_cach_ly():
    """Cả phiên test tạo thư mục job trong chỗ tạm.

    `Job.dir` tạo thư mục ngay khi được đọc. Không cách ly thì mỗi lượt chạy test
    để lại vài thư mục rỗng trong `data/jobs` thật — đếm được 111 cái trên máy dev.
    """
    from backend.core import jobs as jobs_mod

    path = Path(tempfile.mkdtemp(prefix="vsub-test-jobs-"))
    mp = pytest.MonkeyPatch()
    mp.setattr(jobs_mod, "JOB_DIR", path)
    try:
        yield
    finally:
        mp.undo()
        shutil.rmtree(path, ignore_errors=True)


@pytest.fixture
def tmp_db(workdir, monkeypatch):
    """CSDL trống cho mỗi test — không đụng DB thật.

    SQLite: một tệp tạm trong workdir. PostgreSQL (VSUB_TEST_DATABASE_URL): xoá hết bảng rồi
    tạo lại trên cùng CSDL thử, nên mỗi test vẫn bắt đầu từ CSDL trống."""
    from sqlalchemy import create_engine, event
    from sqlalchemy.orm import sessionmaker

    from backend import db as db_mod
    from backend.db import Base

    if postgres_url():
        engine = db_mod._get_engine()
        _lam_sach_postgres(engine)
        Base.metadata.create_all(engine)
        monkeypatch.setattr(db_mod, "_SessionLocal", sessionmaker(bind=engine, expire_on_commit=False))
        yield engine
        return

    db_path = workdir / "test.db"
    engine = create_engine(f"sqlite:///{db_path}", echo=False, future=True)

    @event.listens_for(engine, "connect")
    def _fk(dbapi_conn, _rec):
        cursor = dbapi_conn.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, expire_on_commit=False)

    monkeypatch.setattr(db_mod, "_engine", engine)
    monkeypatch.setattr(db_mod, "_SessionLocal", session_factory)
    try:
        yield engine
    finally:
        # Windows không xoá được file .db còn mở -> thư mục tạm tích tụ, đầy đĩa.
        engine.dispose()
