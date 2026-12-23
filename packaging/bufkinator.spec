import sys

# PyInstaller: one program that is both the window and the command line. A single
# file on Windows and Linux, Bufkinator.app on macOS.
#
# On Windows it is a console program, so that a terminal waits for it and shows its output.
# Started from Explorer it must not open a console of its own: Windows 11 24H2
# and newer read that from the manifest, older versions hide it at startup.
MANIFEST = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<assembly xmlns="urn:schemas-microsoft-com:asm.v1" manifestVersion="1.0">
  <compatibility xmlns="urn:schemas-microsoft-com:compatibility.v1">
    <application>
      <supportedOS Id="{8e0f7a12-bfb3-4fe8-b9a5-48fd50a15a9a}"/>
    </application>
  </compatibility>
  <application xmlns="urn:schemas-microsoft-com:asm.v3">
    <windowsSettings>
      <longPathAware xmlns="http://schemas.microsoft.com/SMI/2016/WindowsSettings">true</longPathAware>
      <consoleAllocationPolicy xmlns="http://schemas.microsoft.com/SMI/2024/WindowsSettings">detached</consoleAllocationPolicy>
    </windowsSettings>
  </application>
</assembly>
"""

code = Analysis(["../Bufkinator.pyw"], pathex=[".."])
if sys.platform == "darwin":
    sys.path.insert(0, SPECPATH + "/..")
    from bufkinator import __version__

    exe = EXE(
        PYZ(code.pure), code.scripts, exclude_binaries=True, name="Bufkinator", console=False,
        target_arch="universal2", upx=False,  # Apple Silicon and Intel
    )
    BUNDLE(
        COLLECT(exe, code.binaries, code.datas, name="Bufkinator", upx=False),
        name="Bufkinator.app", icon=SPECPATH + "/linux/bufkinator.png", version=__version__,
        bundle_identifier="com.ntnewhorizons.bufkinator", info_plist={"NSHighResolutionCapable": True},
    )
else:
    EXE(
        PYZ(code.pure), code.scripts, code.binaries, code.datas,
        name="Bufkinator", console=True, hide_console="hide-early", manifest=MANIFEST, upx=False,
    )
