# Rating Radar для Cloud Run. Один образ на всё:
#   задания сбора, «после сбора» и ботов — python cloudrun.py collect|finish|bot;
#   дашборд (сервис rating-radar) — streamlit run app.py (команда задаётся в cloudbuild.yaml).
FROM python:3.12-slim
WORKDIR /app
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 RUNNER=cloudrun
COPY requirements.txt ./
RUN pip install -r requirements.txt
COPY *.py ./
COPY tests ./tests
COPY .streamlit/config.toml ./.streamlit/config.toml
RUN useradd -m app && chown -R app /app
USER app
CMD ["python", "cloudrun.py", "collect"]
