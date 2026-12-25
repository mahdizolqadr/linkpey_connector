"""Small client for the LinkPey public API (https://linkpey.com/api/public/)."""
import logging

import requests

_logger = logging.getLogger(__name__)

DEFAULT_API_BASE = "https://linkpey.com/api/public/"
USER_AGENT = "LinkPey-Odoo/19.0.1.1.0"
PLATFORM_ALIASES = {"eitaa": "eita", "eit": "eita"}


class LinkPeyError(Exception):
    """transport=True: LinkPey could not be reached (worth retrying later)."""

    def __init__(self, message, transport=False, status=None):
        super().__init__(message)
        self.message = message
        self.transport = transport
        self.status = status


def normalize_platform(value):
    key = (value or "").strip().lower()
    return PLATFORM_ALIASES.get(key, key)


class LinkPeyClient:
    def __init__(self, token, base_url=None, session=None, env=None):
        self.token = (token or "").strip()
        # messages are shown to the user (notifications, send log): translate them when we can
        self._ = env._ if env is not None else (lambda text, *args, **kw: (text % (args or kw)) if (args or kw) else text)
        base = (base_url or DEFAULT_API_BASE).strip() or DEFAULT_API_BASE
        self.base_url = base if base.endswith("/") else base + "/"
        self.session = session or requests

    @classmethod
    def from_env(cls, env):
        params = env["ir.config_parameter"].sudo()
        return cls(params.get_param("linkpey.api_token"), params.get_param("linkpey.api_base_url"), env=env)

    def _headers(self):
        return {
            "API-Token": self.token,
            "Accept": "application/json",
            "Content-Type": "application/json",
            "User-Agent": USER_AGENT,
        }

    def _request(self, method, endpoint, payload=None, timeout=30):
        if not self.token:
            raise LinkPeyError(self._("The LinkPey API token is not set (Settings → LinkPey)."))
        url = self.base_url + endpoint
        try:
            response = self.session.request(
                method, url, json=payload, headers=self._headers(), timeout=timeout, allow_redirects=False
            )
        except requests.exceptions.ReadTimeout as err:
            _logger.warning("LinkPey: %s %s timed out: %s", method, url, err)
            # LinkPey may have accepted the message: an automatic retry could post it twice
            raise LinkPeyError(
                self._("LinkPey did not answer in time. The message may have been sent: check the channel before sending again."),
                transport=method == "GET") from err
        except requests.exceptions.RequestException as err:
            _logger.warning("LinkPey: %s %s failed: %s", method, url, err)
            raise LinkPeyError(self._("Could not connect to LinkPey (%s).", err.__class__.__name__), transport=True) from err

        try:
            data = response.json()
        except ValueError:
            data = None

        if response.status_code >= 500:
            raise LinkPeyError(self._("LinkPey server error (HTTP %s).", response.status_code), transport=True,
                               status=response.status_code)
        if response.status_code >= 400:
            message = data.get("error") if isinstance(data, dict) else None
            raise LinkPeyError(message or self._("LinkPey returned HTTP %s.", response.status_code),
                               status=response.status_code)
        if data is None:
            raise LinkPeyError(self._("LinkPey did not return JSON. Check the API address in the settings."))
        return data

    def get_channels(self):
        data = self._request("GET", "channels/")
        if not isinstance(data, list) or any(
            not isinstance(item, dict) or "entity_id" not in item or "platform" not in item for item in data
        ):
            raise LinkPeyError(self._("The answer of channels/ does not look like the LinkPey API."))
        return data

    def send_to_channel(self, platform, chat_id, message, media_files=None):
        payload = {
            "platform": normalize_platform(platform),
            "chat_id": str(chat_id),
            "message": message or "",
        }
        if media_files:
            payload["media_files"] = list(media_files)
        data = self._request("POST", "send_to_channel/", payload, timeout=120 if media_files else 30)
        if not isinstance(data, dict):
            raise LinkPeyError(self._("Unexpected answer from LinkPey."))
        return data
