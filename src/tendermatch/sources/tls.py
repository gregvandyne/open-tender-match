"""Work around servers that don't send their intermediate certificate.

Some portals (Public Contracts Scotland, Sell2Wales) send only their own
certificate. Browsers fetch the missing intermediate from the address in
the certificate's Authority Information Access field; Python's TLS stack
doesn't, so verification fails with "unable to get local issuer
certificate".

``session_for(host)`` does what browsers do: it reads the server's
certificate, downloads the issuer it points to, and returns a requests
session whose CA bundle is certifi's roots plus that intermediate.
Verification still has to chain to a trusted root, so a bad download can
only make the connection fail, never make an untrusted server pass.
"""

from __future__ import annotations

import logging
import os
import ssl
import tempfile
import threading

import certifi
import requests

log = logging.getLogger("tendermatch")
_lock = threading.Lock()
_bundles: dict[str, str] = {}


def _intermediate_pem(host: str, timeout: float) -> bytes:
    from cryptography import x509
    from cryptography.hazmat.primitives.serialization import Encoding
    from cryptography.x509.oid import AuthorityInformationAccessOID

    leaf = x509.load_pem_x509_certificate(ssl.get_server_certificate((host, 443), timeout=timeout).encode())
    aia = leaf.extensions.get_extension_for_class(x509.AuthorityInformationAccess).value
    urls = [d.access_location.value for d in aia
            if d.access_method == AuthorityInformationAccessOID.CA_ISSUERS]
    if not urls:
        raise ValueError(f"{host}: certificate names no issuer to download")
    resp = requests.get(urls[0], timeout=timeout)
    resp.raise_for_status()
    data = resp.content
    if b"-----BEGIN CERTIFICATE-----" in data:
        issuer = x509.load_pem_x509_certificate(data)
    elif data[:1] == b"\x30":
        try:
            issuer = x509.load_der_x509_certificate(data)
        except ValueError:  # PKCS#7 bundle (.p7c)
            from cryptography.hazmat.primitives.serialization import pkcs7
            issuer = pkcs7.load_der_pkcs7_certificates(data)[0]
    else:
        raise ValueError(f"{host}: unexpected issuer certificate format from {urls[0]}")
    return issuer.public_bytes(Encoding.PEM)


def bundle_for(host: str, timeout: float = 20.0) -> str:
    with _lock:
        if host in _bundles:
            return _bundles[host]
    pem = _intermediate_pem(host, timeout)
    fd, path = tempfile.mkstemp(prefix="tendermatch-ca-", suffix=".pem")
    with os.fdopen(fd, "wb") as f:
        f.write(open(certifi.where(), "rb").read())
        f.write(b"\n")
        f.write(pem)
    with _lock:
        _bundles[host] = path
    log.info("%s: added its missing intermediate certificate to the CA bundle", host)
    return path


def get(session: requests.Session, url: str, **kwargs) -> requests.Response:
    """``session.get`` that recovers from a missing intermediate certificate once per host."""
    host = requests.utils.urlparse(url).hostname or ""
    if host in _bundles:
        kwargs.setdefault("verify", _bundles[host])
    try:
        return session.get(url, **kwargs)
    except requests.exceptions.SSLError as exc:
        if "unable to get local issuer certificate" not in str(exc) or "verify" in kwargs:
            raise
        kwargs["verify"] = bundle_for(host)
        return session.get(url, **kwargs)
