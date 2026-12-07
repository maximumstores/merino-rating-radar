# merino-rating-radar
rating

## Google Cloud (после переезда с GitHub Actions, Heroku и Streamlit Cloud)

Один образ (`Dockerfile`), выкат — `cloudbuild.yaml` по push в `main` (триггер `rr-main`):

| Что | Где | Команда |
|---|---|---|
| Дашборд | сервис Cloud Run `rating-radar` (всегда 1 копия включена) | `streamlit run app.py` |
| Сбор | задание `rr-collect`, 10 задач | `cloudrun.py collect` |
| Автосбор по времени из дашборда | задание `rr-tick`, Cloud Scheduler каждые 30 мин | `cloudrun.py tick` |
| После сбора | задание `rr-finish` | `cloudrun.py finish` |
| Команды ботов | задание `rr-bot`, каждые 10 мин | `cloudrun.py bot` |

Секреты (Secret Manager): `rr-database-url`, `SCRAPINGDOG_API_KEY`, `rr-env` (токены ботов, строки `ИМЯ=значение`),
`rr-streamlit-secrets` (файл `secrets.toml` дашборда: секция `[auth]` и ключи вроде `ANTHROPIC_API_KEY`).
Кнопки «Собрать» в дашборде запускают `rr-collect` (`gcp_run.py`); без `RUNNER=cloudrun` — как раньше, GitHub Actions.
