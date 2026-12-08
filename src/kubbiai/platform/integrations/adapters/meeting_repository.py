"""SQLAlchemy repository for Google Workspace OAuth accounts, meeting ingestion settings,
ingested meetings, and extracted video frames (Fernet-encrypted credentials).
"""

from __future__ import annotations

import time

from sqlalchemy import delete, insert, select, update

from kubbiai.platform.integrations.adapters.tables import (
    google_accounts,
    meeting_frames,
    meeting_settings,
    meetings,
)
from kubbiai.platform.integrations.domain.meetings import DEFAULT_CONCURRENCY, DEFAULT_KEYFRAMES
from kubbiai.platform.shared.adapters.db import Database


class SqlMeetingRepository:
    def __init__(self, db: Database):
        self.db = db

    # Google OAuth accounts ---------------------------------------------------------------

    def google_account(self, subject: str, *, include_secrets: bool = False) -> dict | None:
        with self.db.read() as connection:
            row = (
                connection.execute(select(google_accounts).where(google_accounts.c.subject == subject))
                .mappings()
                .first()
            )
        if row is None:
            return None
        data = dict(row)
        if include_secrets:
            data["access_token"] = self.db.decrypt(data["access_token"])
            data["refresh_token"] = (
                self.db.decrypt(data["refresh_token"]) if data.get("refresh_token") else None
            )
        else:
            data.pop("access_token", None)
            data.pop("refresh_token", None)
        return data

    def upsert_google_account(
        self,
        tx,
        *,
        subject: str,
        email: str,
        display_name: str,
        access_token: str,
        refresh_token: str | None,
        expires_at: float | None,
        scopes: str,
    ):
        now = time.time()
        existing = tx.execute(
            select(google_accounts.c.subject, google_accounts.c.refresh_token).where(
                google_accounts.c.subject == subject
            )
        ).first()
        enc_access = self.db.encrypt(access_token)
        enc_refresh = (
            self.db.encrypt(refresh_token)
            if refresh_token
            else (existing.refresh_token if existing else None)
        )
        if existing:
            tx.execute(
                update(google_accounts)
                .where(google_accounts.c.subject == subject)
                .values(
                    email=email,
                    display_name=display_name,
                    access_token=enc_access,
                    refresh_token=enc_refresh,
                    expires_at=expires_at,
                    scopes=scopes,
                    updated_at=now,
                )
            )
        else:
            tx.execute(
                insert(google_accounts).values(
                    subject=subject,
                    email=email,
                    display_name=display_name,
                    access_token=enc_access,
                    refresh_token=enc_refresh,
                    expires_at=expires_at,
                    scopes=scopes,
                    connected_at=now,
                    updated_at=now,
                )
            )

    def update_google_access_token(self, tx, subject: str, access_token: str, expires_at: float | None):
        tx.execute(
            update(google_accounts)
            .where(google_accounts.c.subject == subject)
            .values(access_token=self.db.encrypt(access_token), expires_at=expires_at, updated_at=time.time())
        )

    def delete_google_account(self, tx, subject: str):
        tx.execute(delete(google_accounts).where(google_accounts.c.subject == subject))

    # Meeting & BYO Transcription settings ------------------------------------------------

    def settings(self, *, include_secret: bool = False) -> dict:
        with self.db.read() as connection:
            row = (
                connection.execute(select(meeting_settings).where(meeting_settings.c.id == 1))
                .mappings()
                .first()
            )
        if row is None:
            data = {
                "transcription_enabled": False,
                "transcription_base_url": "",
                "transcription_model": "",
                "transcription_language": "",
                "has_transcription_api_key": False,
                "video_mode": "ffmpeg_keyframes",
                "max_keyframes": DEFAULT_KEYFRAMES,
                "max_concurrency": DEFAULT_CONCURRENCY,
                "updated_by": None,
                "updated_at": None,
            }
            if include_secret:
                data["transcription_api_key"] = None
            return data
        raw = dict(row)
        secret_cipher = raw.pop("transcription_api_key", None)
        raw["has_transcription_api_key"] = bool(secret_cipher)
        if include_secret:
            raw["transcription_api_key"] = self.db.decrypt(secret_cipher) if secret_cipher else None
        raw.pop("id", None)
        return raw

    def save_settings(
        self,
        tx,
        values: dict,
        *,
        api_key: str | None = None,
        clear_api_key: bool = False,
        updated_by: str,
    ):
        now = time.time()
        existing = tx.execute(
            select(meeting_settings.c.id, meeting_settings.c.transcription_api_key).where(
                meeting_settings.c.id == 1
            )
        ).first()
        if clear_api_key:
            enc_key = None
        elif api_key is not None:
            enc_key = self.db.encrypt(api_key) if api_key else None
        else:
            enc_key = existing.transcription_api_key if existing else None

        payload = {
            **values,
            "transcription_api_key": enc_key,
            "updated_by": updated_by,
            "updated_at": now,
        }
        if existing:
            tx.execute(update(meeting_settings).where(meeting_settings.c.id == 1).values(**payload))
        else:
            tx.execute(insert(meeting_settings).values(id=1, **payload))

    # Meetings ----------------------------------------------------------------------------

    def insert_meeting(self, tx, values: dict) -> int:
        now = time.time()
        result = tx.execute(
            insert(meetings).values(
                **values,
                created_at=now,
                updated_at=now,
            )
        )
        return int(result.inserted_primary_key[0])

    def update_meeting(self, tx, meeting_id: int, values: dict):
        tx.execute(
            update(meetings).where(meetings.c.id == meeting_id).values(**values, updated_at=time.time())
        )

    def meeting(self, meeting_id: int) -> dict | None:
        with self.db.read() as connection:
            row = connection.execute(select(meetings).where(meetings.c.id == meeting_id)).mappings().first()
        return dict(row) if row is not None else None

    def meetings_list(self) -> list[dict]:
        with self.db.read() as connection:
            rows = (
                connection.execute(
                    select(meetings).order_by(meetings.c.created_at.desc(), meetings.c.id.desc())
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def delete_meeting(self, tx, meeting_id: int):
        tx.execute(delete(meeting_frames).where(meeting_frames.c.meeting_id == meeting_id))
        tx.execute(delete(meetings).where(meetings.c.id == meeting_id))

    # Frames ------------------------------------------------------------------------------

    def insert_frame(self, tx, values: dict) -> int:
        result = tx.execute(insert(meeting_frames).values(**values, created_at=time.time()))
        return int(result.inserted_primary_key[0])

    def frames(self, meeting_id: int) -> list[dict]:
        with self.db.read() as connection:
            rows = (
                connection.execute(
                    select(meeting_frames)
                    .where(meeting_frames.c.meeting_id == meeting_id)
                    .order_by(meeting_frames.c.timestamp_sec.asc(), meeting_frames.c.id.asc())
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def frame(self, meeting_id: int, frame_id: int) -> dict | None:
        with self.db.read() as connection:
            row = (
                connection.execute(
                    select(meeting_frames).where(
                        meeting_frames.c.meeting_id == meeting_id,
                        meeting_frames.c.id == frame_id,
                    )
                )
                .mappings()
                .first()
            )
        return dict(row) if row is not None else None

    def frame_counts(self, meeting_ids: list[int]) -> dict[int, int]:
        if not meeting_ids:
            return {}
        with self.db.read() as connection:
            rows = connection.execute(
                select(meeting_frames.c.meeting_id).where(meeting_frames.c.meeting_id.in_(meeting_ids))
            ).all()
        counts: dict[int, int] = {}
        for (mid,) in rows:
            counts[mid] = counts.get(mid, 0) + 1
        return counts
