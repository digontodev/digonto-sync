"""Windows: packs the frozen program (PyInstaller --onedir folder) into an unsigned .msix for the Microsoft Store.
The Store signs it with the Digonto publisher certificate, so no code-signing certificate is needed here.

python packaging/msix.py --app-dir src/digonto-pdf --frozen <...>/dist/digonto-pdf --out dist --arch x64
"""
import argparse
import glob
import json
import os
import re
import shutil
import subprocess
import sys
from xml.sax.saxutils import escape

PUBLISHER = "CN=C9994985-48DB-4477-B918-5470629D4F30"   # Partner Center > Product identity (same for every Digonto app)
PUBLISHER_NAME = "Digonto"


def identity_name(app_name):
    # Partner Center gives "Digonto PDF" the identity name Digonto.DigontoPDF, "Digonto DTF RIP" Digonto.DigontoDTFRIP
    return "Digonto." + re.sub(r"[^A-Za-z0-9]", "", app_name)


def logos(app_dir, slug, dst):
    """Store tiles from the app icon (Qt is in every Digonto build)"""
    from PySide6.QtGui import QGuiApplication, QImage, QPainter
    from PySide6.QtCore import Qt
    QGuiApplication.instance() or QGuiApplication(["msix", "-platform", "offscreen"])
    src = None
    for cand in (f"{slug}-512.png", f"{slug}-256.png", "icon.png"):
        p = os.path.join(app_dir, "assets", cand)
        if os.path.isfile(p):
            src = QImage(p)
            break
    if src is None or src.isNull():
        raise SystemExit("no app icon png in assets/")
    os.makedirs(dst, exist_ok=True)

    edge = src.width() * 16 // 512      # the empty edge around our tile: other programs' icons fill their square
    full = src.copy(edge, edge, src.width() - 2 * edge, src.height() - 2 * edge)

    def square(name, size, pad=0.0, trim=False):
        img = QImage(size, size, QImage.Format_ARGB32)
        img.fill(Qt.transparent)
        inner = int(round(size * (1 - 2 * pad)))
        s = (full if trim else src).scaled(inner, inner, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        p = QPainter(img)
        p.drawImage((size - s.width()) // 2, (size - s.height()) // 2, s)
        p.end()
        img.save(os.path.join(dst, name))

    def wide(name, w, h):
        img = QImage(w, h, QImage.Format_ARGB32)
        img.fill(Qt.transparent)
        s = src.scaled(int(h * 0.8), int(h * 0.8), Qt.KeepAspectRatio, Qt.SmoothTransformation)
        p = QPainter(img)
        p.drawImage((w - s.width()) // 2, (h - s.height()) // 2, s)
        p.end()
        img.save(os.path.join(dst, name))

    square("StoreLogo.png", 50)
    square("Square44x44Logo.png", 44)
    # taskbar, Start list, Alt+Tab: exact sizes for every screen scaling, without the coloured plate behind the icon
    # (light and dark taskbar). Windows finds these files only through resources.pri, see index().
    for t in (16, 20, 24, 30, 32, 36, 40, 48, 60, 64, 72, 80, 96, 256):
        square(f"Square44x44Logo.targetsize-{t}.png", t, trim=True)
        square(f"Square44x44Logo.targetsize-{t}_altform-unplated.png", t, trim=True)
        square(f"Square44x44Logo.targetsize-{t}_altform-lightunplated.png", t, trim=True)
    square("Square71x71Logo.png", 71, 0.1)
    square("Square150x150Logo.png", 150, 0.15)
    square("Square310x310Logo.png", 310, 0.15)
    wide("Wide310x150Logo.png", 310, 150)


def manifest(app, arch, exe):
    name = app["name"]
    v = (app["version"].split(".") + ["0", "0", "0"])[:3]
    version = ".".join(str(int(x)) for x in v) + ".0"           # the Store wants the 4th number to be 0
    desc = escape(app.get("comment") or name)
    fta = ""
    exts = [e.lower() for e in app.get("extensions", []) if re.fullmatch(r"\.[a-z0-9]+", e.lower())]
    if exts:
        types = "".join(f"\n              <uap:FileType>{e}</uap:FileType>" for e in exts)
        fta = f"""
        <Extensions>
          <uap:Extension Category="windows.fileTypeAssociation">
            <uap:FileTypeAssociation Name="{re.sub(r'[^a-z0-9]', '', app['slug'].lower())}files">
              <uap:SupportedFileTypes>{types}
              </uap:SupportedFileTypes>
            </uap:FileTypeAssociation>
          </uap:Extension>
        </Extensions>"""
    return f"""<?xml version="1.0" encoding="utf-8"?>
<Package xmlns="http://schemas.microsoft.com/appx/manifest/foundation/windows10"
         xmlns:uap="http://schemas.microsoft.com/appx/manifest/uap/windows10"
         xmlns:rescap="http://schemas.microsoft.com/appx/manifest/foundation/windows10/restrictedcapabilities"
         IgnorableNamespaces="uap rescap">
  <Identity Name="{identity_name(name)}" Publisher="{PUBLISHER}" Version="{version}" ProcessorArchitecture="{arch}" />
  <Properties>
    <DisplayName>{escape(name)}</DisplayName>
    <PublisherDisplayName>{PUBLISHER_NAME}</PublisherDisplayName>
    <Logo>Assets\\StoreLogo.png</Logo>
  </Properties>
  <Dependencies>
    <TargetDeviceFamily Name="Windows.Desktop" MinVersion="10.0.17763.0" MaxVersionTested="10.0.26100.0" />
  </Dependencies>
  <Resources>
    <Resource Language="en-us" />
  </Resources>
  <Applications>
    <Application Id="App" Executable="{exe}" EntryPoint="Windows.FullTrustApplication">
      <uap:VisualElements DisplayName="{escape(name)}" Description="{desc}" BackgroundColor="transparent"
                          Square150x150Logo="Assets\\Square150x150Logo.png" Square44x44Logo="Assets\\Square44x44Logo.png">
        <uap:DefaultTile Wide310x150Logo="Assets\\Wide310x150Logo.png" Square71x71Logo="Assets\\Square71x71Logo.png"
                         Square310x310Logo="Assets\\Square310x310Logo.png" />
      </uap:VisualElements>{fta}
    </Application>
  </Applications>
  <Capabilities>
    <rescap:Capability Name="runFullTrust" />
  </Capabilities>
</Package>
"""


def sdk_tool(name):
    found = shutil.which(name)
    if found:
        return found
    kits = r"C:\Program Files (x86)\Windows Kits\10\bin"
    for sub in ("x64", "arm64", "x86"):
        c = sorted(glob.glob(os.path.join(kits, "10.*", sub, name + ".exe")))
        if c:
            return c[-1]
    raise SystemExit(name + ".exe not found (Windows SDK)")


PRI_CONFIG = """<?xml version="1.0" encoding="utf-8"?>
<resources targetOsVersion="10.0.0" majorVersion="1">
  <index root="\\" startIndexAt="\\">
    <default>
      <qualifier name="Language" value="en-US" />
      <qualifier name="Contrast" value="standard" />
      <qualifier name="Scale" value="100" />
      <qualifier name="HomeRegion" value="001" />
      <qualifier name="TargetSize" value="256" />
      <qualifier name="LayoutDirection" value="LTR" />
      <qualifier name="Theme" value="dark" />
      <qualifier name="AlternateForm" value="" />
      <qualifier name="DXFeatureLevel" value="DX9" />
      <qualifier name="Configuration" value="" />
      <qualifier name="DeviceFamily" value="Universal" />
      <qualifier name="Custom" value="" />
    </default>
    <indexer-config type="folder" foldernameAsQualifier="true" filenameAsQualifier="true" qualifierDelimiter="." />
  </index>
</resources>
"""


def index(stage):
    """resources.pri, the list of icon versions. Without it Windows knows only Square44x44Logo.png and puts it on a
    square in the accent colour (blue corners around our round tile on the taskbar, seen 2 Jan 2027)."""
    work = stage + "-pri"                     # only the icons: the program's own folders are not resources
    shutil.rmtree(work, ignore_errors=True)
    shutil.copytree(os.path.join(stage, "Assets"), os.path.join(work, "root", "Assets"))
    conf = os.path.join(work, "priconfig.xml")
    with open(conf, "w", encoding="utf-8") as f:
        f.write(PRI_CONFIG)
    pri = os.path.join(stage, "resources.pri")
    makepri = sdk_tool("makepri")
    subprocess.run([makepri, "new", "/pr", os.path.join(work, "root"), "/cf", conf,
                    "/mn", os.path.join(stage, "AppxManifest.xml"), "/of", pri, "/o"], check=True)
    dump = os.path.join(work, "dump.xml")
    subprocess.run([makepri, "dump", "/if", pri, "/of", dump, "/o"], check=True)
    raw = open(dump, "rb").read()
    text = raw.decode("utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8", "replace")
    n = len(re.findall(r"targetsize-\d+_altform-(?:light)?unplated\.png", text))
    if not n:
        raise SystemExit("resources.pri does not list the taskbar icons")
    print("taskbar icons in resources.pri:", n)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--app-dir", required=True)
    ap.add_argument("--frozen", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--arch", default="x64", choices=["x64", "arm64"])
    ap.add_argument("--manifest-only", action="store_true")
    a = ap.parse_args()
    app = json.load(open(os.path.join(a.app_dir, "digonto-app.json"), encoding="utf-8"))
    exe = app["slug"] + ".exe"
    if not os.path.isfile(os.path.join(a.frozen, exe)) and not a.manifest_only:
        raise SystemExit(f"{exe} missing in {a.frozen}")
    stage = os.path.join(os.path.dirname(os.path.abspath(a.frozen)), "msix")
    shutil.rmtree(stage, ignore_errors=True)
    if os.path.isdir(a.frozen):
        shutil.copytree(a.frozen, stage)
    else:
        os.makedirs(stage)
    with open(os.path.join(stage, "AppxManifest.xml"), "w", encoding="utf-8") as f:
        f.write(manifest(app, a.arch, exe))
    logos(a.app_dir, app["slug"], os.path.join(stage, "Assets"))
    if a.manifest_only:
        print(stage)
        return
    index(stage)
    os.makedirs(a.out, exist_ok=True)
    out = os.path.join(a.out, f"{app['slug']}-windows-{a.arch}.msix")
    subprocess.run([sdk_tool("makeappx"), "pack", "/d", stage, "/p", out, "/o"], check=True)
    print("MADE", out)


if __name__ == "__main__":
    main()
