# Maintainer: workonfire <kolucki62@gmail.com>

_pkgname=stackslib
pkgname=python-stackslib
pkgver=1.2.1
pkgrel=1
pkgdesc="UNO card game engine and multiplayer server"
arch=('any')
url="https://github.com/workonfire/stackslib"
license=('GPL-3.0-or-later')
depends=('python' 'python-websockets')
makedepends=('meson')
source=("${_pkgname}-${pkgver}.tar.gz::${url}/archive/refs/tags/${pkgver}.tar.gz")
sha256sums=('SKIP')

build() {
	arch-meson "${_pkgname}-${pkgver}" build
	meson compile -C build
}

check() {
	meson test -C build --print-errorlogs
}

package() {
	meson install -C build --destdir "$pkgdir"
	install -Dm644 "${_pkgname}-${pkgver}/LICENSE" "$pkgdir/usr/share/licenses/${pkgname}/LICENSE"
}
