import os
from pathlib import Path
from tempfile import TemporaryDirectory

# Keep test data and credentials isolated from any local application setup.
test_directory = TemporaryDirectory()
os.environ["DATABASE_URL"] = f"sqlite:///{Path(test_directory.name) / 'tests.db'}"
os.environ["PYTHON_DOTENV_DISABLED"] = "1"
