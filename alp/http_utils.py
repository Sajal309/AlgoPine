from __future__ import annotations

import json
import ssl
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .config import DhanConfig


class HttpTransportError(RuntimeError):
    pass


class HttpApiError(RuntimeError):
    pass


def json_request(
    request: Request,
    *,
    timeout: int,
    dhan_config: DhanConfig,
) -> dict:
    context = build_ssl_context(dhan_config)
    try:
        with urlopen(request, timeout=timeout, context=context) as response:
            return json.load(response)
    except HTTPError as error:
        body = ""
        try:
            raw = error.read()
            body = raw.decode("utf-8", errors="replace").strip()
        except Exception:
            body = ""
        detail = f"HTTP {error.code} for {request.full_url}"
        if body:
            detail = f"{detail}: {body}"
        raise HttpApiError(detail) from error
    except URLError as error:
        reason = getattr(error, "reason", None)
        if isinstance(reason, ssl.SSLCertVerificationError):
            raise HttpTransportError(_ssl_help_message(dhan_config)) from error
        raise


def build_ssl_context(dhan_config: DhanConfig) -> ssl.SSLContext:
    if dhan_config.allow_insecure_ssl:
        return ssl._create_unverified_context()
    if dhan_config.ca_bundle_path:
        return ssl.create_default_context(cafile=str(dhan_config.ca_bundle_path))
    try:
        import certifi
    except ModuleNotFoundError:
        return ssl.create_default_context()
    return ssl.create_default_context(cafile=certifi.where())


def _ssl_help_message(dhan_config: DhanConfig) -> str:
    return (
        "TLS certificate verification failed while calling Dhan. "
        "On macOS with the python.org installer, run the bundled "
        "'Install Certificates.command' once, then retry. "
        "If needed, set dhan.ca_bundle_path to a valid CA bundle file. "
        "Use dhan.allow_insecure_ssl = true only as a temporary local workaround."
    )
