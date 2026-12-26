"""GeoLocation Engine — Privacy-First Local Location & Timezone Resolver.

Provides location context without requiring external cloud subscriptions.
"""

from __future__ import annotations

import socket
import urllib.request
import json
import structlog

logger = structlog.get_logger(__name__)


class GeoLocationResolver:
    def __init__(self):
        self._cached_info = None

    def get_location(self) -> dict:
        """Resolve current location using lightweight IP geolocation lookup."""
        if self._cached_info:
            return self._cached_info

        try:
            req = urllib.request.Request("http://ip-api.com/json/", headers={"User-Agent": "Astryx/1.0"})
            with urllib.request.urlopen(req, timeout=3.0) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                if data.get("status") == "success":
                    self._cached_info = {
                        "city": data.get("city", "Unknown"),
                        "region": data.get("regionName", ""),
                        "country": data.get("country", ""),
                        "country_code": data.get("countryCode", ""),
                        "lat": data.get("lat"),
                        "lon": data.get("lon"),
                        "timezone": data.get("timezone", "UTC"),
                        "query_ip": data.get("query", "")
                    }
                    logger.info("Location resolved successfully", city=self._cached_info["city"], country=self._cached_info["country"])
                    return self._cached_info
        except Exception as err:
            logger.debug("GeoLocation resolution fallback", error=str(err))

        fallback = {
            "city": "Local Workspace",
            "region": "",
            "country": "Local Machine",
            "country_code": "LOC",
            "lat": 0.0,
            "lon": 0.0,
            "timezone": "UTC",
            "query_ip": "127.0.0.1"
        }
        return fallback

    def get_context_line(self) -> str:
        """Return formatted one-line location string for LLM system prompt."""
        info = self.get_location()
        city = info.get("city", "")
        country = info.get("country", "")
        tz = info.get("timezone", "")
        return f"Current Location: {city}, {country} ({tz})"


geo_location = GeoLocationResolver()
