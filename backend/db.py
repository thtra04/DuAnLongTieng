"""Cơ sở dữ liệu quan hệ qua SQLAlchemy (HP-7): PostgreSQL khi triển khai, SQLite khi chạy một máy.

Chọn CSDL bằng biến môi trường `VSUB_DATABASE_URL`:
    postgresql+psycopg://vidub:mat_khau@localhost:5432/vidub   # PostgreSQL (khuyến nghị, nhiều người dùng)
    (bỏ trống)                                                  # SQLite tại <VSUB_DATA_DIR>/vsub.db

Bảng chính:
    Film       — bộ phim do người dùng tạo
    Episode    — tập phim, thuộc một Film
    Character  — nhân vật được phân đoạn (HP-1), thuộc một dự án/job
    Voice      — ánh xạ nhân vật → giọng TTS (HP-2)

Khởi tạo:
    from backend.db import get_db, init_db
    init_db()                        # tạo bảng + migrate JSON cũ
    with get_db() as db: ...         # dùng session
"""

from __future__ import annotations

import json
import logging
import os
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    Float,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    create_engine,
    event,
    inspect,
    text,
)
from sqlalchemy.orm import (
    DeclarativeBase,
    Session,
    column_property,
    declared_attr,
    mapped_column,
    relationship,
    sessionmaker,
)

from .config import DATA_DIR

log = logging.getLogger(__name__)

DB_PATH = DATA_DIR / "vsub.db"
# PostgreSQL (hoặc CSDL khác SQLAlchemy hỗ trợ) khi đặt biến này; bỏ trống thì dùng SQLite một tệp.
DATABASE_URL = os.environ.get("VSUB_DATABASE_URL", "").strip()

_engine = None
_SessionLocal = None


class Base(DeclarativeBase):
    pass


# ------------------------------------------------------------------ models


class CoverFields:
    # Listing a library should read a boolean, never all its JPEGs.
    cover_jpeg = mapped_column(LargeBinary, nullable=True, deferred=True)

    @declared_attr
    def has_cover(cls):
        return column_property(cls.cover_jpeg.is_not(None))


class Film(CoverFields, Base):
    __tablename__ = "films"

    id = Column(String(8), primary_key=True)
    name = Column(String(160), nullable=False)
    url = Column(Text, default="")
    created = Column(Float, nullable=False)
    owner_id = Column(Integer, ForeignKey("studio_members.id"))
    team_id = Column(String(16), ForeignKey("teams.id"))
    # 30/11/2026: mô tả tự do (nội dung, nguồn, ghi chú) cho bộ phim và từng tập
    description = Column(Text, default="")

    episodes = relationship(
        "Episode",
        back_populates="film",
        cascade="all, delete-orphan",
        order_by="Episode.no",
    )

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "url": self.url or "",
            "description": self.description or "",
            "team_id": self.team_id,
            "legacy": self.owner_id is None,
            "created": self.created,
            **({"has_cover": True} if self.has_cover else {}),
            "episodes": [ep.to_dict() for ep in self.episodes],
        }


class Episode(CoverFields, Base):
    __tablename__ = "episodes"
    __table_args__ = (Index("uq_episode_number", "film_id", "no", unique=True),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    film_id = Column(String(8), ForeignKey("films.id", ondelete="CASCADE"), nullable=False)
    no = Column(Integer, nullable=False)
    title = Column(String(160), default="")
    duration = Column(Float, default=0.0)
    job = Column(String(32), nullable=True)
    description = Column(Text, default="")

    film = relationship("Film", back_populates="episodes")

    def to_dict(self) -> dict:
        return {
            "no": self.no,
            "title": self.title or "",
            "description": self.description or "",
            "duration": self.duration or 0.0,
            "job": self.job,
            **({"has_cover": True} if self.has_cover else {}),
        }


class Character(Base):
    """Nhân vật được phân đoạn người nói gán cho một dự án (HP-1)."""
    __tablename__ = "characters"
    __table_args__ = (Index("uq_character_label", "job_id", "speaker_label", unique=True),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    job_id = Column(String(32), nullable=False, index=True)
    speaker_label = Column(String(16), nullable=False)
    name = Column(String(160), default="")
    total_speech = Column(Float, default=0.0)
    # "M" | "F" | "" — đoán từ cao độ giọng (core/gender.py), người dùng sửa được
    gender = Column(String(1), default="")
    # Cao độ giọng gốc (Hz, trung vị) — để chọn giọng dựng sẵn gần giọng gốc nhất
    f0 = Column(Float, default=0.0)
    # "C" trẻ em | "A" người lớn | "E" cao tuổi | "" chưa rõ — trẻ em đoán từ cao độ, còn lại chọn tay
    age = Column(String(1), default="")

    voice = relationship(
        "Voice",
        back_populates="character",
        uselist=False,
        cascade="all, delete-orphan",
    )


class Voice(Base):
    """Ánh xạ nhân vật → giọng TTS (HP-2)."""
    __tablename__ = "voices"
    __table_args__ = (Index("uq_character_voice", "character_id", unique=True),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    character_id = Column(Integer, ForeignKey("characters.id", ondelete="CASCADE"), nullable=False)
    voice_id = Column(String(64), nullable=False)
    style = Column(String(32), default="tu_nhien")
    ref_path = Column(Text, nullable=True)

    character = relationship("Character", back_populates="voice")


class TranslationMemory(Base):
    """Bộ nhớ dịch: cặp câu (gốc → bản dịch) người dùng đã sửa tay và duyệt khi xuất."""
    __tablename__ = "translation_memory"

    id = Column(Integer, primary_key=True, autoincrement=True)
    # câu gốc đã chuẩn hoá (thường, gọn khoảng trắng, bỏ dấu câu cuối) — khoá tra cứu
    source_key = Column(String(400), nullable=False, index=True)
    source = Column(Text, nullable=False)
    target = Column(Text, nullable=False)
    source_lang = Column(String(12), default="")
    target_lang = Column(String(12), default="", index=True)
    job_id = Column(String(32), default="")
    scope = Column(String(96), nullable=False, server_default="")
    hits = Column(Integer, default=0)
    updated = Column(Float, default=0.0)


class Member(Base):
    __tablename__ = "studio_members"
    id = Column(Integer, primary_key=True)
    username = Column(String(48), nullable=False, unique=True)
    display_name = Column(String(80), nullable=False, server_default="")
    contact_email = Column(String(254), nullable=False, server_default="")
    crew_role = Column(String(80), nullable=False, server_default="")
    bio = Column(Text, nullable=False, server_default="")
    role = Column(String(12), nullable=False, server_default="member")
    active = Column(Boolean, nullable=False, server_default="1")
    password_hash = Column(String(200), nullable=False)
    created = Column(Float, nullable=False)
    # Diện mạo, tuỳ chọn dịch, việc đang chạy dở — JSON, để điện thoại và máy tính dùng chung
    settings = Column(Text, nullable=False, server_default="")


class LoginSession(Base):
    __tablename__ = "login_sessions"
    digest = Column(String(64), primary_key=True)
    member_id = Column(Integer, ForeignKey("studio_members.id", ondelete="CASCADE"), nullable=False, index=True)
    expires = Column(Float, nullable=False, index=True)


class StudioInvite(Base):
    __tablename__ = "studio_invites"
    digest = Column(String(64), primary_key=True)
    expires = Column(Float, nullable=False, index=True)


class Team(Base):
    __tablename__ = "teams"
    id = Column(String(16), primary_key=True)
    name = Column(String(100), nullable=False)
    owner_id = Column(Integer, ForeignKey("studio_members.id"), nullable=False)


class TeamSeat(Base):
    __tablename__ = "team_members"
    team_id = Column(String(16), ForeignKey("teams.id", ondelete="CASCADE"), primary_key=True)
    member_id = Column(Integer, ForeignKey("studio_members.id", ondelete="CASCADE"), primary_key=True)


class FilmSeat(Base):
    __tablename__ = "film_members"
    __table_args__ = (CheckConstraint("role IN ('viewer','editor')"),)
    film_id = Column(String(8), ForeignKey("films.id", ondelete="CASCADE"), primary_key=True)
    member_id = Column(Integer, ForeignKey("studio_members.id", ondelete="CASCADE"), primary_key=True)
    role = Column(String(12), nullable=False)


class CollaborationInvite(Base):
    __tablename__ = "collaboration_invites"
    __table_args__ = (CheckConstraint("(film_id IS NULL) <> (team_id IS NULL)"),)
    id = Column(String(16), primary_key=True)
    digest = Column(String(64), nullable=False, unique=True)
    team_id = Column(String(16), ForeignKey("teams.id", ondelete="CASCADE"))
    film_id = Column(String(8), ForeignKey("films.id", ondelete="CASCADE"))
    role = Column(String(12), nullable=False)
    expires = Column(Float, nullable=False)
    issuer_id = Column(Integer, ForeignKey("studio_members.id"), nullable=False)


class JobScope(CoverFields, Base):
    """Children (render/retranslate) follow the current rights of the root analysis."""
    __tablename__ = "job_scopes"
    id = Column(String(64), primary_key=True)
    owner_id = Column(Integer, ForeignKey("studio_members.id"))
    film_id = Column(String(8), ForeignKey("films.id", ondelete="SET NULL"), index=True)
    parent_id = Column(String(64), index=True)


class UploadOwner(Base):
    __tablename__ = "upload_owners"
    id = Column(String(64), primary_key=True)
    member_id = Column(Integer, ForeignKey("studio_members.id"), nullable=False)


# ------------------------------------------------------------------ engine


def database_url() -> str:
    return DATABASE_URL or f"sqlite:///{DB_PATH}"


def _make_engine():
    url = database_url()
    if url.startswith("sqlite"):
        engine = create_engine(url, echo=False, future=True)

        @event.listens_for(engine, "connect")
        def _set_pragmas(dbapi_conn, _rec):
            cursor = dbapi_conn.cursor()
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

        return engine
    # PostgreSQL: pool_pre_ping để kết nối chết (máy chủ cloud ngủ, mạng rớt) được mở lại thay vì báo lỗi.
    return create_engine(url, echo=False, future=True, pool_pre_ping=True, pool_recycle=1800)


def _get_engine():
    global _engine, _SessionLocal
    if _engine is None:
        _engine = _make_engine()
        _SessionLocal = sessionmaker(bind=_engine, expire_on_commit=False)
    return _engine


def write_lock(db: Session) -> None:
    """Khoá ghi cho một giao dịch kiểm tra-rồi-ghi (nhận mã mời, gắn video vào tập...).

    SQLite: BEGIN IMMEDIATE giữ khoá ghi cả tệp. PostgreSQL: một khoá tư vấn chung cho studio,
    tự nhả khi giao dịch kết thúc — các giao dịch chỉ đọc vẫn chạy song song.
    """
    if db.get_bind().dialect.name == "sqlite":
        db.execute(text("BEGIN IMMEDIATE"))
    else:
        db.execute(text("SELECT pg_advisory_xact_lock(7102026)"))


@contextmanager
def get_db() -> Iterator[Session]:
    """Context manager cho một database session."""
    engine = _get_engine()
    session = _SessionLocal()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


# ------------------------------------------------------------------ init


def init_db() -> None:
    """Tạo bảng nếu chưa có và migrate dữ liệu JSON cũ."""
    engine = _get_engine()
    Base.metadata.create_all(engine)
    _add_missing_columns(engine)
    _migrate_json(engine)
    with engine.begin() as conn:
        # create_all skips indexes on existing tables. Never delete old duplicate rows to migrate.
        for model in (Episode, Character, Voice):
            for index in model.__table__.indexes:
                if index.unique:
                    index.create(conn, checkfirst=True)


def _add_missing_columns(engine) -> None:
    """Thêm cột mới vào bảng đã có từ bản trước (create_all không tự thêm cột).

    Kiểu dữ liệu viết theo tên chung rồi đổi theo CSDL: SQLite có BLOB và đúng/sai là 1/0,
    PostgreSQL dùng BYTEA và TRUE/FALSE.
    """
    wanted = {
        "characters": {"gender": "VARCHAR(1) DEFAULT ''", "f0": "FLOAT DEFAULT 0",
                       "age": "VARCHAR(1) DEFAULT ''"},
        "studio_members": {"display_name": "VARCHAR(80) NOT NULL DEFAULT ''",
                           "contact_email": "VARCHAR(254) NOT NULL DEFAULT ''",
                           "crew_role": "VARCHAR(80) NOT NULL DEFAULT ''", "bio": "TEXT NOT NULL DEFAULT ''",
                           "role": "VARCHAR(12) NOT NULL DEFAULT 'member'", "active": "BOOLEAN NOT NULL DEFAULT {true}",
                           "settings": "TEXT NOT NULL DEFAULT ''"},
        "films": {"owner_id": "INTEGER REFERENCES studio_members(id)", "team_id": "VARCHAR(16) REFERENCES teams(id)",
                  "cover_jpeg": "{blob}", "description": "TEXT NOT NULL DEFAULT ''"},
        "episodes": {"cover_jpeg": "{blob}", "description": "TEXT NOT NULL DEFAULT ''"},
        "job_scopes": {"cover_jpeg": "{blob}"},
        "translation_memory": {"scope": "VARCHAR(96) NOT NULL DEFAULT ''"},
    }
    dialect = dialect_types(engine.dialect.name)
    with engine.begin() as conn:
        for table, cols in wanted.items():
            have = {c["name"] for c in inspect(conn).get_columns(table)}
            for name, ddl in cols.items():
                if name not in have:
                    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {ddl.format(**dialect)}"))


def dialect_types(name: str) -> dict:
    """Từ vựng DDL khác nhau giữa các CSDL cho câu ALTER TABLE nâng cấp."""
    if name == "postgresql":
        return {"blob": "BYTEA", "true": "TRUE"}
    return {"blob": "BLOB", "true": "1"}


def _migrate_json(engine) -> None:
    """Nhập dữ liệu từ films.json nếu DB chưa có film nào."""
    json_path = DATA_DIR / "films.json"
    if not json_path.is_file():
        return

    Session = sessionmaker(bind=engine)
    session = Session()
    try:
        count = session.query(Film).count()
        if count > 0:
            return

        try:
            data = json.loads(json_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        films_data = data.get("films") or []
        if not films_data:
            return

        for f in films_data:
            if not isinstance(f, dict) or not f.get("id"):
                continue
            film = Film(
                id=f["id"],
                name=f.get("name") or "(chưa đặt tên)",
                url=f.get("url") or "",
                created=float(f.get("created") or 0.0),
            )
            for ep in f.get("episodes") or []:
                if not isinstance(ep, dict):
                    continue
                film.episodes.append(Episode(
                    no=int(ep.get("no") or 0),
                    title=ep.get("title") or "",
                    duration=float(ep.get("duration") or 0.0),
                    job=ep.get("job"),
                ))
            session.add(film)

        session.commit()
        migrated = session.query(Film).count()
        log.info("Migrated %d films from films.json to SQLite", migrated)

        backup = json_path.with_suffix(".json.bak")
        json_path.rename(backup)
        log.info("Renamed films.json -> films.json.bak")
    except Exception:
        session.rollback()
        log.exception("Failed to migrate films.json")
    finally:
        session.close()


# ------------------------------------------------------------------ chuyển từ SQLite


def copy_from_sqlite(sqlite_path, engine=None) -> dict:
    """Chép toàn bộ dữ liệu từ tệp SQLite cũ sang CSDL đang cấu hình (thường là PostgreSQL).

    Chỉ chạy khi CSDL đích chưa có thành viên hay phim nào, để không nhân đôi dữ liệu.
    Trả về số dòng đã chép theo bảng. Thứ tự bảng theo khoá ngoại; khoá tự tăng của
    PostgreSQL được đặt lại sau dòng lớn nhất để tài khoản mới không trùng id cũ.
    """
    src_path = Path(sqlite_path)
    if not src_path.is_file():
        raise FileNotFoundError(f"Không thấy tệp SQLite: {src_path}")
    engine = engine or _get_engine()
    if engine.dialect.name == "sqlite" and Path(engine.url.database or "").resolve() == src_path.resolve():
        raise ValueError("CSDL đích chính là tệp SQLite nguồn; hãy đặt VSUB_DATABASE_URL trỏ sang PostgreSQL.")
    source = create_engine(f"sqlite:///{src_path}", future=True)
    Base.metadata.create_all(engine)
    _add_missing_columns(engine)
    ordered = [Member, StudioInvite, LoginSession, Team, TeamSeat, Film, Episode, FilmSeat,
               CollaborationInvite, Character, Voice, TranslationMemory, JobScope, UploadOwner]
    copied = {}
    with source.connect() as src, engine.begin() as dst:
        if dst.execute(Member.__table__.select().limit(1)).first() or dst.execute(Film.__table__.select().limit(1)).first():
            raise ValueError("CSDL đích đã có dữ liệu; chỉ chép vào CSDL trống.")
        have = set(inspect(src).get_table_names())
        for model in ordered:
            table = model.__table__
            if table.name not in have:
                continue
            src_cols = {c["name"] for c in inspect(src).get_columns(table.name)}
            cols = [c for c in table.columns if c.name in src_cols]
            rows = [dict(r._mapping) for r in src.execute(text(
                f"SELECT {', '.join(c.name for c in cols)} FROM {table.name}"))]
            for row in rows:
                for c in cols:
                    if isinstance(c.type, Boolean) and row[c.name] is not None:
                        row[c.name] = bool(row[c.name])
            if rows:
                dst.execute(table.insert(), rows)
            copied[table.name] = len(rows)
            if engine.dialect.name == "postgresql":
                for c in table.columns:
                    if c.primary_key and c.autoincrement is not False and isinstance(c.type, Integer)                             and len(table.primary_key.columns) == 1:
                        dst.execute(text(
                            f"SELECT setval(pg_get_serial_sequence('{table.name}', '{c.name}'), "
                            f"COALESCE((SELECT MAX({c.name}) FROM {table.name}), 0) + 1, false)"))
    source.dispose()
    return copied
