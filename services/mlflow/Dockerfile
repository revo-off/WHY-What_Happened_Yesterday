FROM python:3.12-slim
WORKDIR /app
RUN pip install --no-cache-dir mlflow==3.18.0 psycopg2-binary==2.9.10
COPY demarrer.py .
# tâches de fond du serveur (évaluation de modèles génératifs) désactivées : inutiles ici et gourmandes en mémoire
ENV PYTHONUNBUFFERED=1 MLFLOW_DISABLE_TELEMETRY=true MLFLOW_SERVER_ENABLE_JOB_EXECUTION=false
CMD ["python", "demarrer.py"]
