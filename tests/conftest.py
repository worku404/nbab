import os
import tempfile
import pytest
from app import create_app

@pytest.fixture
def temp_db_file():
    db_fd, db_path = tempfile.mkstemp()
    yield db_path
    os.close(db_fd)
    if os.path.exists(db_path):
        os.unlink(db_path)

@pytest.fixture
def app(temp_db_file):
    # Initialize the app with test configs overriding standard instance folders
    app = create_app({
        'TESTING': True,
        'DATABASE_PATH': temp_db_file,
        'SECRET_KEY': 'test-secret-key'
    })
    yield app

@pytest.fixture
def client(app):
    return app.test_client()
