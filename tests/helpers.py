import tempfile
from pathlib import Path


def temporary_directory():
    root = Path(__file__).resolve().parents[1] / '.test-tmp'
    root.mkdir(exist_ok=True)
    return tempfile.TemporaryDirectory(dir=root)
