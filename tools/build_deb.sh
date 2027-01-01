#!/bin/sh
# Copyright (C) 2026 Enrico Miot (EndrX)
# Licensed under GNU GPL v3 or later — see the LICENSE file or <https://www.gnu.org/licenses/>
# SPDX-License-Identifier: GPL-3.0-or-later
# Build dist/skai-manager_<version>_all.deb (Skorpion OS / Debian 13).
set -eu
umask 022
cd "$(dirname "$0")/.."
PKG=skai-manager
VERSION=$(cat VERSION)
STAGE="$PWD/build/deb/${PKG}_${VERSION}_all"
rm -rf "$STAGE"
APP="$STAGE/usr/share/skorpion/skai-manager"
mkdir -p "$APP" "$STAGE/usr/bin" "$STAGE/usr/share/applications" "$STAGE/etc/xdg/autostart"
install -m 644 skai_*.py skcommon.py wizard.py "$APP/"
install -m 644 skorpion-skai-manager.desktop "$STAGE/usr/share/applications/"
install -m 644 packaging/skai-setup-wizard.desktop "$STAGE/etc/xdg/autostart/"
cat > "$STAGE/usr/bin/skai-manager" <<'SH'
#!/bin/sh
exec /usr/bin/python3 /usr/share/skorpion/skai-manager/skai_manager.py "$@"
SH
cat > "$STAGE/usr/bin/skai-setup-wizard" <<'SH'
#!/bin/sh
exec /usr/bin/python3 /usr/share/skorpion/skai-manager/wizard.py "$@"
SH
install -m 755 packaging/skorpion-use-packages "$STAGE/usr/bin/"
chmod 755 "$STAGE"/usr/bin/*

install -D -m 644 README.md "$STAGE/usr/share/doc/$PKG/README.md"
cat > "$STAGE/usr/share/doc/$PKG/copyright" <<TXT
Format: https://www.debian.org/doc/packaging-manuals/copyright-format/1.0/
Upstream-Name: skai_manager
Upstream-Contact: Enrico Miot (EndrX)

Files: *
Copyright: 2026 Enrico Miot
License: GPL-3.0-or-later
 On Debian systems the full text is in /usr/share/common-licenses/GPL-3.
TXT
mkdir -p "$STAGE/DEBIAN"
cat > "$STAGE/DEBIAN/control" <<CTL
Package: $PKG
Version: $VERSION
Section: utils
Priority: optional
Architecture: all
Installed-Size: $(du -sk "$STAGE/usr" | cut -f1)
Depends: python3, python3-pyside6.qtcore, python3-pyside6.qtgui, python3-pyside6.qtnetwork, python3-pyside6.qtwidgets, python3-requests, sudo
Recommends: network-manager, iputils-ping
Suggests: sk-notes, sk-images, skaifox-memory
Maintainer: Enrico Miot (EndrX) <maintainer@localhost>
Homepage: https://github.com/Endrx2008/skai_manager
Description: SKAI setup wizard and SKAI Manager
 Installs and manages the local AI of Skorpion OS: the Colibrì engine, its
 models, the AI of another PC, and which model each SKAI app uses. The wizard
 opens once for each user, at the first login.
CTL
echo /etc/xdg/autostart/skai-setup-wizard.desktop > "$STAGE/DEBIAN/conffiles"
# byte-compile at install time (faster start), clean up before the files go
cat > "$STAGE/DEBIAN/postinst" <<'SH'
#!/bin/sh
set -e
if [ "$1" = configure ]; then
    python3 -m compileall -q /usr/share/skorpion/skai-manager >/dev/null 2>&1 || true
fi
SH
cat > "$STAGE/DEBIAN/prerm" <<'SH'
#!/bin/sh
set -e
find /usr/share/skorpion/skai-manager -name __pycache__ -type d -prune -exec rm -rf {} + 2>/dev/null || true
SH
chmod 755 "$STAGE/DEBIAN/postinst" "$STAGE/DEBIAN/prerm"
find "$STAGE" -type d -exec chmod 755 {} +
mkdir -p dist
fakeroot dpkg-deb --build -Zxz "$STAGE" "dist/${PKG}_${VERSION}_all.deb" >/dev/null
echo "built dist/${PKG}_${VERSION}_all.deb"
