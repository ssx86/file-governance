from __future__ import annotations

import pytest

from file_governance.config import AppConfig
from file_governance.data.db import Database


@pytest.fixture
def db(tmp_path):
    config = AppConfig.resolve(tmp_path / "app-data")
    database = Database(config)
    database.initialize()
    yield database
