"""Shared test fixtures."""

import os
from pathlib import Path

import pytest

from ontology.db import Database

PROJECT_ROOT = Path(__file__).parent.parent
DATA_DIR = PROJECT_ROOT / "data" / "synthetic"


@pytest.fixture
def tmp_db(tmp_path):
    """Create a temporary database for testing."""
    db_path = str(tmp_path / "test.db")
    db = Database(db_path)
    yield db
    db.close()


@pytest.fixture(autouse=True)
def clean_default_db():
    """Ensure tests don't use the default DB."""
    yield
    if os.path.exists("test_ontology.db"):
        os.unlink("test_ontology.db")
