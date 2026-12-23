"""Double-click to open the window. Needs Python 3.11+, nothing to install."""
import os
import sys


def prepare_linux_package():
    """Make the packaged Linux program get along with the system it runs on."""
    # Programs we start (git, gh, packwiz, the browser) need their own libraries, not the bundled ones.
    original = os.environ.pop("LD_LIBRARY_PATH_ORIG", None)
    os.environ.pop("LD_LIBRARY_PATH", None)
    if original:
        os.environ["LD_LIBRARY_PATH"] = original
    # The bundled OpenSSL only knows where Ubuntu keeps its certificates.
    for path in (
        "/etc/ssl/certs/ca-certificates.crt",  # Debian, Ubuntu, Arch
        "/etc/pki/ca-trust/extracted/pem/tls-ca-bundle.pem",  # Fedora, RHEL
        "/etc/ssl/ca-bundle.pem",  # openSUSE
    ):
        if os.path.isfile(path):
            os.environ.setdefault("SSL_CERT_FILE", path)
            break


if getattr(sys, "frozen", False) and sys.platform == "linux":
    prepare_linux_package()

from bufkinator.cli import main

sys.exit(main())
