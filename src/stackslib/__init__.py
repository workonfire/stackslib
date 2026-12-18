from importlib.metadata import PackageNotFoundError, version as _package_version
from pathlib import Path
import re


def _read_version_from_meson() -> str | None:
    parents = Path(__file__).resolve().parents
    if len(parents) <= 2:
        return None
    meson_build = parents[2] / 'meson.build'
    if not meson_build.is_file():
        return None
    content = meson_build.read_text(encoding='utf-8')
    project_match = re.search(r'project\s*\(([^)]*)\)', content, re.DOTALL)
    if project_match is None:
        return None
    version_match = re.search(
        r"(?:^|[\s,])version\s*:\s*['\"]([^'\"]+)['\"]",
        project_match.group(1),
    )
    return version_match.group(1) if version_match is not None else None


def _resolve_version() -> str:
    try:
        from stackslib._version import __version__ as built_version
        return built_version
    except ImportError:
        pass

    meson_version = _read_version_from_meson()
    if meson_version is not None:
        return meson_version

    try:
        return _package_version('stackslib')
    except PackageNotFoundError:
        return 'unknown'


__version__: str = _resolve_version()

__all__ = ['__version__']
