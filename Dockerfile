# Rating Radar для Cloud Run: задания сбора, «после сбора» и ботов (cloudrun.py). Дашборд Streamlit сюда не входит.
FROM python:3.12-slim
WORKDIR /app
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
COPY requirements.txt ./
RUN pip install -r requirements.txt
COPY *.py ./
RUN useradd -m app && chown -R app /app
USER app
CMD ["python", "cloudrun.py", "collect"]
