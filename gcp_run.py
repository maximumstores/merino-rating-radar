"""Запуск заданий Cloud Run из кода (дашборд — кнопка «Собрать», задание rr-tick — автосбор по времени из настроек).

Токен и проект берутся у сервера метаданных Google — ключей нет. Учётке нужна роль
roles/run.jobsExecutorWithOverrides на задание rr-collect.
"""
import json
import os

import requests

REGION = os.environ.get("RR_REGION", "europe-west1")
COLLECT_JOB = os.environ.get("RR_COLLECT_JOB", "rr-collect")
SCOPES = {"all": "весь список", "child": "чайлды", "parent": "паренты", "competitor": "конкуренты",
          "catalog": "каталог наших ASIN"}


def _meta(path):
    r = requests.get(f"http://metadata.google.internal/computeMetadata/v1/{path}",
                     headers={"Metadata-Flavor": "Google"}, timeout=5)
    r.raise_for_status()
    return r.text


def run_collect(scope="all", force=True, tasks=None, workers=None, timeout=None):
    """Запускает rr-collect (по умолчанию 10 задач) со срезом scope. Возвращает (ok, сообщение).
    tasks, workers, timeout — только для этого запуска: число задач, потоков в задаче и срок задачи («21600s»)."""
    try:
        token = json.loads(_meta("instance/service-accounts/default/token"))["access_token"]
        project = _meta("project/project-id")
        env = [{"name": "RADAR_SCOPE", "value": scope}, {"name": "RADAR_FORCE", "value": "1" if force else "0"}]
        if workers:
            env.append({"name": "RADAR_WORKERS", "value": str(workers)})
        over = {"containerOverrides": [{"env": env}]}
        if tasks:
            over["taskCount"] = int(tasks)
        if timeout:
            over["timeout"] = timeout
        r = requests.post(
            f"https://run.googleapis.com/v2/projects/{project}/locations/{REGION}/jobs/{COLLECT_JOB}:run",
            headers={"Authorization": f"Bearer {token}"},
            json={"overrides": over}, timeout=30)
        if r.status_code in (200, 202):
            return True, f"Запущено в Google Cloud: {SCOPES.get(scope, scope)}"
        return False, f"Cloud Run ответил {r.status_code}: {r.text[:200]}"
    except Exception as e:
        return False, str(e)
