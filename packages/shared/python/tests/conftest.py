import pytest


# Nothing in this package's tests needs a server or the network: they run against stand-ins.
def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    for item in items:
        if not any(item.get_closest_marker(name) for name in ("unit", "integration", "e2e")):
            item.add_marker(pytest.mark.unit)
