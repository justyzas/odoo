"""Minimal client for the UniFi Access developer API (port 12445).

Only the calls the attendance module needs: users, doors and the
``door_openings`` system log. Ported from the Node.js prototype in
``Desktop/unifi-api-test``.
"""
import logging
import re
import warnings

import requests

_logger = logging.getLogger(__name__)

DEFAULT_PORT = 12445
PAGE_SIZE = 200
TIMEOUT = 30


class UnifiApiError(Exception):
    pass


def normalize_host(host):
    """Accept a bare IP/hostname or a full URL; default to https and port 12445."""
    url = (host or "").strip().rstrip("/")
    if not url:
        raise UnifiApiError("UniFi host is not configured.")
    if not re.match(r"^https?://", url, re.IGNORECASE):
        url = f"https://{url}"
    if not re.search(r":\d+$", url):
        url = f"{url}:{DEFAULT_PORT}"
    return url


class UnifiClient:
    def __init__(self, host, token, verify_ssl=False, timeout=TIMEOUT):
        if not token:
            raise UnifiApiError("UniFi API token is not configured.")
        self.base_url = normalize_host(host)
        self.token = token
        # UniFi Access serves a self-signed certificate by default.
        self.verify_ssl = verify_ssl
        self.timeout = timeout

    def _request(self, method, path, params=None, body=None):
        url = f"{self.base_url}{path}"
        headers = {
            "Authorization": f"Bearer {self.token}",
            "Accept": "application/json",
        }
        with warnings.catch_warnings():
            if not self.verify_ssl:
                warnings.simplefilter("ignore", requests.packages.urllib3.exceptions.InsecureRequestWarning)
            try:
                response = requests.request(
                    method, url, headers=headers, params=params, json=body,
                    verify=self.verify_ssl, timeout=self.timeout,
                )
            except requests.RequestException as e:
                raise UnifiApiError(f"Cannot reach UniFi at {self.base_url}: {e}") from e
        try:
            payload = response.json()
        except ValueError as e:
            raise UnifiApiError(
                f"Invalid response from {path} (HTTP {response.status_code}): {response.text[:200]}"
            ) from e
        if payload.get("code") != "SUCCESS":
            raise UnifiApiError(
                f"UniFi API error ({method} {path}, HTTP {response.status_code}): "
                f"{payload.get('code')} - {payload.get('msg')}"
            )
        return payload

    def get_users(self):
        users = []
        page = 1
        while True:
            payload = self._request(
                "GET", "/api/v1/developer/users",
                params={"page_num": page, "page_size": PAGE_SIZE},
            )
            batch = payload.get("data") or []
            users.extend(batch)
            total = (payload.get("pagination") or {}).get("total")
            if not batch or len(batch) < PAGE_SIZE or (total is not None and len(users) >= total):
                break
            page += 1
        return users

    def get_doors(self):
        return self._request("GET", "/api/v1/developer/doors").get("data") or []

    def get_door_openings(self, since, until):
        """Return all ``door_openings`` log hits between two epoch seconds."""
        hits = []
        page = 1
        while True:
            payload = self._request(
                "POST", "/api/v1/developer/system/logs",
                params={"page_num": page, "page_size": PAGE_SIZE},
                body={"topic": "door_openings", "since": int(since), "until": int(until)},
            )
            batch = (payload.get("data") or {}).get("hits") or []
            hits.extend(batch)
            total = payload.get("total")
            if not batch or (total is not None and len(hits) >= total):
                break
            page += 1
        _logger.info("UniFi: fetched %s door_openings hits (%s..%s)", len(hits), since, until)
        return hits
