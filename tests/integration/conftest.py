def pytest_configure(config):
    config.addinivalue_line("markers", "track(letter): scenario owned by implementation track A..K (track L e2e)")
