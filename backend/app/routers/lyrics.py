from fastapi import APIRouter, Query
from typing import Optional
from backend.app.services.lyrics import lyrics_service

router = APIRouter(prefix="/api/lyrics", tags=["lyrics"])


@router.get("")
def get_lyrics(
    title: str = Query(..., description="Judul lagu"),
    artist: str = Query("", description="Nama artis"),
    duration: Optional[float] = Query(None, description="Durasi lagu dalam detik"),
):
    """
    Fetch synchronized (LRC) or plain lyrics for a given song.

    Response:
    - **has_synced**: true jika lirik tersedia dalam format LRC tersinkronisasi
    - **synced**: list of `{time_sec, text}` — sorted by time
    - **plain**: plain-text lirik tanpa timestamp (fallback)
    - **source**: 'lrclib' or 'none'
    """
    return lyrics_service.get_lyrics(
        title=title,
        artist=artist,
        duration=duration,
    )
