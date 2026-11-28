"""Weathertop: current and historical AI provider rate cards behind one API."""

# Releases are git tags (vX.Y.Z). The image build writes the release into _version.py; a checkout is "dev".
try:
    from ._version import __version__
except ImportError:
    __version__ = "dev"
