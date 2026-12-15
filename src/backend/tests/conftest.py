"""Configuração comum dos testes.

Com AURORA_REQUIRE_INTEGRATION=1 (CI de integração), falta de serviço vira erro em vez
de teste pulado: assim o workflow não passa "verde" sem ter testado nada.
"""

import os

import pytest

INTEGRATION_VARIABLES = (
    "AURORA_TEST_MONGODB_URI",
    "AURORA_TEST_CHROMA_URL",
    "AURORA_TEST_EMBEDDING_MODEL_DIR",
)


def pytest_configure(config: pytest.Config) -> None:
    if os.environ.get("AURORA_REQUIRE_INTEGRATION") != "1":
        return
    missing = [name for name in INTEGRATION_VARIABLES if not os.environ.get(name)]
    if missing:
        raise pytest.UsageError(f"AURORA_REQUIRE_INTEGRATION=1, mas faltam: {missing}")
