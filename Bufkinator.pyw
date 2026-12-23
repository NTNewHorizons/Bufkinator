"""Double-click to open the window. Needs Python 3.11+, nothing to install."""
import os
import sys


def prepare_package():
    """Make the packaged program get along with the Linux or macOS it runs on."""
    if sys.platform == "linux":
        # Programs we start (git, gh, packwiz, the browser) need their own libraries, not the bundled ones.
        original = os.environ.pop("LD_LIBRARY_PATH_ORIG", None)
        os.environ.pop("LD_LIBRARY_PATH", None)
        if original:
            os.environ["LD_LIBRARY_PATH"] = original
    else:
        # Finder starts apps without the folders of Homebrew, where gh and packwiz usually are.
        os.environ["PATH"] = os.pathsep.join([os.environ.get("PATH", os.defpath), "/opt/homebrew/bin", "/usr/local/bin"])
    # The bundled OpenSSL does not know where this system keeps its certificates.
    for path in (
        "/etc/ssl/certs/ca-certificates.crt",  # Debian, Ubuntu, Arch
        "/etc/pki/ca-trust/extracted/pem/tls-ca-bundle.pem",  # Fedora, RHEL
        "/etc/ssl/ca-bundle.pem",  # openSUSE
        "/etc/ssl/cert.pem",  # macOS
    ):
        if os.path.isfile(path):
            os.environ.setdefault("SSL_CERT_FILE", path)
            break


if getattr(sys, "frozen", False) and os.name != "nt":
    prepare_package()

from bufkinator.cli import main

sys.exit(main())
