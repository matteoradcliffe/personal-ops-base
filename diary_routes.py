"""Local voice memo routes."""

from __future__ import annotations

import re
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Form, HTTPException, Path, Request, Response
from fastapi.responses import RedirectResponse
from starlette.concurrency import run_in_threadpool

from diary import AUDIO_MEDIA_TYPES, MAX_AUDIO_BYTES, MOOD_OPTIONS, VoiceDiary
from diary_mood import suggest_diary_mood
from diary_transcription import LocalDiaryTranscriber, diary_model_path
from owner_profile import MOOD_OPTIONS as PROFILE_MOOD_OPTIONS


EntryID = Annotated[int, Path(gt=0, le=2**63 - 1)]
_PROFILE_MOODS = dict(PROFILE_MOOD_OPTIONS)


def create_diary_router(directory, templates, session_csrf, authorize, profile, demo):
    diary = VoiceDiary(directory / "diary.sqlite3")
    transcriber = None if demo else LocalDiaryTranscriber(diary_model_path(directory))
    router = APIRouter()
    if demo:
        diary.seed_demo()

    def entry_audio(entry_id):
        try:
            return diary.read_audio(entry_id)
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from None

    @router.get("/diary")
    def diary_page(request: Request):
        token = session_csrf(request)
        if token is None:
            return RedirectResponse("/login", status_code=303)
        notices = {"saved": "Memo saved.", "updated": "Changes saved.", "deleted": "Memo deleted.", "mood": "Today's mood updated."}
        return templates.TemplateResponse(
            request=request,
            name="diary.html",
            context={
                "profile": profile.get(),
                "token": token,
                "entries": diary.list_entries(),
                "mood_options": MOOD_OPTIONS,
                "profile_moods": _PROFILE_MOODS,
                "transcription_available": transcriber is not None and transcriber.available,
                "notice": notices.get(request.query_params.get("saved")),
                "error": request.query_params.get("saved") == "no-mood" and "Save a dashboard mood on the entry first.",
            },
        )

    @router.post("/diary/entries", status_code=201)
    async def create_entry(request: Request):
        authorize(request, request.headers.get("X-CSRF-Token", ""))
        media_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
        if media_type not in AUDIO_MEDIA_TYPES:
            raise HTTPException(415, "Record in a supported format such as WebM, MP4, or Ogg.")
        raw_key = request.headers.get("Idempotency-Key")
        try:
            recording_key = str(UUID(raw_key)) if raw_key is not None else None
        except ValueError:
            raise HTTPException(400, "Invalid recording ID. Try again.") from None

        length = request.headers.get("content-length")
        if length is not None:
            try:
                declared_bytes = int(length)
            except ValueError:
                raise HTTPException(400, "Invalid recording size.") from None
            if declared_bytes < 0:
                raise HTTPException(400, "Invalid recording size.")
            if declared_bytes > MAX_AUDIO_BYTES:
                raise HTTPException(413, "The recording exceeds the 10 MB limit.")

        audio = bytearray()
        async for chunk in request.stream():
            if len(audio) + len(chunk) > MAX_AUDIO_BYTES:
                raise HTTPException(413, "The recording exceeds the 10 MB limit.")
            audio.extend(chunk)
        try:
            entry_id = await run_in_threadpool(diary.record, media_type, bytes(audio), recording_key)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None
        return {"id": entry_id}

    @router.post("/diary/entries/{entry_id}/transcribe")
    def transcribe_entry(entry_id: EntryID, request: Request):
        authorize(request, request.headers.get("X-CSRF-Token", ""))
        if transcriber is None or not transcriber.available:
            raise HTTPException(503, "Local transcription isn’t set up on this computer yet.")
        media_type, audio = entry_audio(entry_id)
        try:
            transcript = transcriber.transcribe(media_type, audio).strip()
        except BlockingIOError as exc:
            raise HTTPException(409, str(exc)) from None
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        except (ImportError, OSError, RuntimeError):
            raise HTTPException(503, "Local transcription couldn’t start. Check the model setup.") from None
        if not transcript:
            raise HTTPException(422, "No clear speech was detected in this memo.")
        suggestion = suggest_diary_mood(transcript)
        return {"transcript": transcript, "mood": {"emoji": suggestion[0], "label": suggestion[1]} if suggestion else None}

    @router.post("/diary/entries/{entry_id}/edit")
    def edit_entry(entry_id: EntryID, request: Request, csrf: str = Form(), transcript: str = Form(""), mood: str = Form("")):
        authorize(request, csrf)
        try:
            diary.edit(entry_id, transcript, mood)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from None
        return RedirectResponse(f"/diary?saved=updated#entry-{entry_id}", status_code=303)

    @router.post("/diary/entries/{entry_id}/delete")
    def delete_entry(entry_id: EntryID, request: Request, csrf: str = Form()):
        authorize(request, csrf)
        try:
            diary.delete(entry_id)
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from None
        return RedirectResponse("/diary?saved=deleted", status_code=303)

    @router.post("/diary/entries/{entry_id}/today-mood")
    def use_today_mood(entry_id: EntryID, request: Request, csrf: str = Form()):
        authorize(request, csrf)
        try:
            mood = diary.read_mood(entry_id)
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from None
        if mood not in _PROFILE_MOODS:
            return RedirectResponse(f"/diary?saved=no-mood#entry-{entry_id}", status_code=303)
        profile.set_mood(mood)
        return RedirectResponse(f"/diary?saved=mood#entry-{entry_id}", status_code=303)

    @router.get("/diary/entries/{entry_id}/audio")
    def play_entry(entry_id: EntryID, request: Request):
        if session_csrf(request) is None:
            raise HTTPException(401, "Sign in to your dashboard.")
        media_type, audio = entry_audio(entry_id)
        headers = {"Accept-Ranges": "bytes"}
        requested_range = request.headers.get("range")
        if requested_range is None or "if-range" in request.headers:
            return Response(audio, headers=headers, media_type=media_type)

        total = len(audio)
        bounds = _range_bounds(requested_range, total)
        if bounds is None:
            headers["Content-Range"] = f"bytes */{total}"
            return Response(status_code=416, headers=headers)
        first, last = bounds
        headers["Content-Range"] = f"bytes {first}-{last}/{total}"
        return Response(audio[first : last + 1], 206, headers=headers, media_type=media_type)

    return router


def _range_bounds(header: str, size: int) -> tuple[int, int] | None:
    if len(header) > 128:
        return None
    match = re.fullmatch(r"bytes=([0-9]*)-([0-9]*)", header.strip(), re.IGNORECASE)
    if match is None:
        return None
    start, end = match.groups()
    if start:
        first = int(start)
        last = min(int(end), size - 1) if end else size - 1
        return (first, last) if first <= last else None
    if end and int(end) > 0 and size:
        return max(0, size - int(end)), size - 1
    return None
