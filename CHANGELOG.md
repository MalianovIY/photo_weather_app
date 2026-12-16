# photo_weather_app v2.0.0-openmeteo (2026-12-14)

## Что изменено по сравнению с v1 (`/opt/photo_weather_app_v1`)
1. **Бесплатный источник погоды и качества воздуха без ключей и блокировок (`python/weather_provider.py` + `bin/curl`):**
   - Заменён заблокированный `Vercel Security Checkpoint` эндпоинт `iqair.com/api/getClusters.data` и `website-api.airvisual.com`.
   - Основной источник: **Open-Meteo Forecast API** (температура, код погоды WMO, влажность, атмосферное давление в мм рт. ст., скорость и направление ветра `0..359°`) + **Open-Meteo Air Quality API** (`US AQI` и `PM2.5 µg/m³`) по координатам `APP_WEATHER_TARGET_PLACE` из `.env`.
   - Резервный источник: **MET Norway (`api.met.no`)** + расчёт `US AQI` по таблице EPA из `PM2.5`.
   - Локальный кэш `cache/last_station_response.json` (до 6 часов) на случай кратковременного обрыва Wi-Fi.
2. **Улучшен запуск и жизненный цикл (`run.sh` и `photo_weather_app.service`):**
   - Исправлен цикл зависимостей `systemd` (`WantedBy=graphical.target` вместо `multi-user.target` при `After=graphical.target`), из-за которого `systemd` удалял автозапуск фоторамки при старте ОС.
   - Добавлено ожидание готовности X11-сокета `/tmp/.X11-unix/X0` и `XAUTHORITY=/home/ivan/.Xauthority`.
   - Добавлен `trap` для гарантированной остановки фонового HTTPS-сервера (`server.py` на порту `443`) при перезапуске сервиса.
