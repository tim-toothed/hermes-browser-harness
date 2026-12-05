"""Compatibility entrypoint for existing installers."""
import runpy
from pathlib import Path
runpy.run_path(str(Path(__file__).resolve().parents[2] / "web-domain/install.py"), run_name="__main__")
