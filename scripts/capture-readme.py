"""README images come from the documentation site. See capture-documentation.py --help."""
from pathlib import Path
import runpy


if __name__ == "__main__":
    runpy.run_path(str(Path(__file__).with_name("capture-documentation.py")), run_name="__main__")
