import pytest

from golden.generate import generate


@pytest.fixture(scope="session")
def small_dataset(tmp_path_factory):
    root = tmp_path_factory.mktemp("golden")
    return root, generate(seed=11, loans_per_family=10, out=root)
