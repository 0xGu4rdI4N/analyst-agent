import pytest

from analyst_agent.warehouse import build_warehouse


@pytest.fixture(scope="session")
def db_path(tmp_path_factory):
    return build_warehouse(str(tmp_path_factory.mktemp("wh") / "warehouse.db"))
