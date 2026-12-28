"""Authenticated read-only diagnostics endpoint for WMM."""

from urllib.parse import urlparse

from wm_diagnostics import permitted, scan_runtime


def install(impl):
    if getattr(impl, "_WMM_DIAGNOSTICS_V1", False):
        return
    original = impl._WmmHandler.do_GET

    def diagnostics_get(self):
        if urlparse(self.path).path != "/api/v1/diagnostics":
            return original(self)
        if not self._require_pairing_key():
            return
        session = str(self.headers.get("X-WMM-Session") or "").strip()
        user = impl._touch_session(session) if session else None
        if not isinstance(user, dict):
            self._send(401, {"ok": False, "error": "Zaloguj się ponownie w WMM."})
            return
        if not permitted(user.get("role")):
            self._send(403, {"ok": False, "error": "Brak uprawnień do diagnostyki."})
            return
        try:
            self._send(200, {"ok": True, **scan_runtime()})
        except Exception:
            impl.logger.exception("[WMM API] diagnostyka nieukończona")
            self._send(500, {"ok": False, "error": "Diagnostyka nieukończona."})

    impl._WmmHandler.do_GET = diagnostics_get
    impl._WMM_DIAGNOSTICS_V1 = True
