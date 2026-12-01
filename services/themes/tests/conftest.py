"""MLflow jetable pour les tests : base SQLite et artefacts dans un dossier temporaire, aucun serveur."""
import os

os.environ.setdefault("MLFLOW_DISABLE_TELEMETRY", "true")
os.environ.setdefault("MLFLOW_DISABLE_AGENT_HINT", "1")

import mlflow  # noqa: E402 - après les variables d'environnement
import pytest  # noqa: E402


@pytest.fixture
def suivi_mlflow(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)  # sans serveur, les artefacts vont dans ./mlruns
    mlflow.set_tracking_uri(f"sqlite:///{(tmp_path / 'mlflow.db').as_posix()}")
    yield
    mlflow.set_tracking_uri(None)
