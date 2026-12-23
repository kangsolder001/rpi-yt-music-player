import re
import time
import logging
import requests
from typing import Optional, List, Dict, Any, Tuple

logger = logging.getLogger(__name__)

# Cache TTL: 30 minutes
CACHE_TTL = 1800

class LyricsLine:
    """Represents a single timestamped lyric line."""
    def __init__(self, time_sec: float, text: str):
        self.time_sec = time_sec
        self.text = text


class LyricsService:
    """
    Fetches synchronized (LRC) and plain lyrics from lrclib.net.
    Results are cached in-memory to avoid repeated network calls.
    """

    BASE_URL = "https://lrclib.net/api"
    TIMEOUT = 8  # seconds

    def __init__(self):
        # Cache: key -> (timestamp, data)
        self._cache: Dict[str, Tuple[float, Any]] = {}

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def get_lyrics(
        self,
        title: str,
        artist: str,
        duration: Optional[float] = None
    ) -> Dict[str, Any]:
        """
        Fetch lyrics for a song.
        Returns a dict with:
          - synced: list of {time_sec, text} if LRC available, else []
          - plain: plain text lyrics (fallback)
          - has_synced: bool
          - source: 'lrclib' | 'none'
        """
        cache_key = self._make_key(title, artist)
        cached = self._get_cache(cache_key)
        if cached is not None:
            return cached

        result = self._fetch_from_lrclib(title, artist, duration)
        self._set_cache(cache_key, result)
        return result

    def get_current_line_index(
        self,
        synced_lines: List[Dict[str, Any]],
        current_time: float
    ) -> int:
        """
        Binary-search for the active lyric line at current_time (seconds).
        Returns index of the current active line, or -1 if before first line.
        """
        if not synced_lines:
            return -1

        lo, hi = 0, len(synced_lines) - 1
        result = -1
        while lo <= hi:
            mid = (lo + hi) // 2
            if synced_lines[mid]["time_sec"] <= current_time:
                result = mid
                lo = mid + 1
            else:
                hi = mid - 1
        return result

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _fetch_from_lrclib(
        self,
        title: str,
        artist: str,
        duration: Optional[float]
    ) -> Dict[str, Any]:
        """Try lrclib.net API — first with duration match, then without."""
        empty = {"synced": [], "plain": "", "has_synced": False, "source": "none"}

        # Clean title/artist for better matching
        clean_title = self._clean_query(title)
        clean_artist = self._clean_query(artist)

        if not clean_title:
            return empty

        # Build params
        params: Dict[str, Any] = {
            "track_name": clean_title,
            "artist_name": clean_artist,
        }
        if duration and duration > 0:
            params["duration"] = int(duration)

        try:
            resp = requests.get(
                f"{self.BASE_URL}/get",
                params=params,
                timeout=self.TIMEOUT,
                headers={"User-Agent": "RPi-YT-Music-Player/1.0"}
            )

            if resp.status_code == 200:
                data = resp.json()
                return self._parse_lrclib_response(data)

            # Retry without duration if first attempt failed
            if resp.status_code == 404 and duration:
                params.pop("duration", None)
                resp2 = requests.get(
                    f"{self.BASE_URL}/get",
                    params=params,
                    timeout=self.TIMEOUT,
                    headers={"User-Agent": "RPi-YT-Music-Player/1.0"}
                )
                if resp2.status_code == 200:
                    return self._parse_lrclib_response(resp2.json())

            # Last resort: search endpoint
            search_result = self._search_lrclib(clean_title, clean_artist)
            if search_result:
                return search_result

        except requests.Timeout:
            logger.warning("lrclib.net timed out for '%s - %s'", artist, title)
        except requests.RequestException as e:
            logger.warning("lrclib.net request error: %s", e)
        except Exception as e:
            logger.error("Unexpected error fetching lyrics: %s", e)

        return empty

    def _search_lrclib(self, title: str, artist: str) -> Optional[Dict[str, Any]]:
        """Use lrclib /api/search as fallback when /api/get returns 404."""
        try:
            params = {"q": f"{artist} {title}".strip()}
            resp = requests.get(
                f"{self.BASE_URL}/search",
                params=params,
                timeout=self.TIMEOUT,
                headers={"User-Agent": "RPi-YT-Music-Player/1.0"}
            )
            if resp.status_code == 200:
                results = resp.json()
                if isinstance(results, list) and results:
                    return self._parse_lrclib_response(results[0])
        except Exception as e:
            logger.debug("lrclib search fallback failed: %s", e)
        return None

    def _parse_lrclib_response(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """Parse a single lrclib API result into our internal format."""
        synced_lrc: Optional[str] = data.get("syncedLyrics")
        plain_text: Optional[str] = data.get("plainLyrics") or ""

        if synced_lrc:
            synced_lines = self._parse_lrc(synced_lrc)
            if synced_lines:
                return {
                    "synced": [{"time_sec": l.time_sec, "text": l.text} for l in synced_lines],
                    "plain": plain_text,
                    "has_synced": True,
                    "source": "lrclib",
                }

        if plain_text:
            return {
                "synced": [],
                "plain": plain_text,
                "has_synced": False,
                "source": "lrclib",
            }

        return {"synced": [], "plain": "", "has_synced": False, "source": "none"}

    @staticmethod
    def _parse_lrc(lrc_text: str) -> List[LyricsLine]:
        """
        Parse LRC format into timestamped lines.
        Format: [MM:SS.xx] lyric text
        """
        pattern = re.compile(r"\[(\d{1,3}):(\d{2})\.(\d{2,3})\](.*)")
        lines: List[LyricsLine] = []

        for raw_line in lrc_text.splitlines():
            raw_line = raw_line.strip()
            match = pattern.match(raw_line)
            if not match:
                continue
            minutes = int(match.group(1))
            seconds = int(match.group(2))
            centisec_str = match.group(3)
            # Normalize to milliseconds
            if len(centisec_str) == 2:
                ms = int(centisec_str) * 10
            else:
                ms = int(centisec_str)
            text = match.group(4).strip()

            time_sec = minutes * 60 + seconds + ms / 1000.0
            lines.append(LyricsLine(time_sec, text))

        # Sort by time (normally already sorted, but ensure correctness)
        lines.sort(key=lambda l: l.time_sec)

        # Filter out metadata-only lines with empty text
        lines = [l for l in lines if l.text]

        return lines

    @staticmethod
    def _clean_query(text: str) -> str:
        """Remove common junk from title/artist strings before querying."""
        if not text:
            return ""
        # Remove content in parentheses: (Official MV), (Audio), [Lyric Video], etc.
        text = re.sub(r"\s*[\(\[][^\)\]]{0,40}[\)\]]", "", text)
        # Remove common suffixes
        text = re.sub(
            r"\s*(official|audio|video|mv|hd|hq|lyrics?|lyric video|music video|feat\.?.*|ft\.?.*)$",
            "",
            text,
            flags=re.IGNORECASE
        )
        return text.strip()

    @staticmethod
    def _make_key(title: str, artist: str) -> str:
        return f"{artist.lower().strip()}::{title.lower().strip()}"

    def _get_cache(self, key: str) -> Optional[Any]:
        entry = self._cache.get(key)
        if entry is None:
            return None
        ts, data = entry
        if time.time() - ts > CACHE_TTL:
            del self._cache[key]
            return None
        return data

    def _set_cache(self, key: str, data: Any):
        self._cache[key] = (time.time(), data)


lyrics_service = LyricsService()
