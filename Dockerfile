# ---- The server image ----
FROM python:3.12-slim AS app
WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY server.py db_setup.py ./
ENV PYTHONUNBUFFERED=1
CMD ["python", "server.py"]

# ---- The test image: the server image plus testing tools ----
FROM app AS test
COPY requirements-test.txt pytest.ini ./
RUN pip install --no-cache-dir -r requirements-test.txt
COPY tests ./tests
CMD ["pytest", "-v"]
