# ═══════════════════════════════════════════════════════════
#  Funding Rate Scanner — Конфигурация
# ═══════════════════════════════════════════════════════════

# Telegram
TELEGRAM_BOT_TOKEN = "8723111415:AAFZyVT8cX8CjNepXtl1acpY-zjy8xZLs24"
TELEGRAM_CHAT_IDS = ["8460086736", "897994728"]

# Биржи для сканирования
EXCHANGES = ["binance", "bybit", "okx", "bitget", "mexc"]

# Пороговые значения
MIN_FUNDING_RATE = 0.015       # 1.5% (абсолютное значение)
MIN_LEVERAGE = 50              # Минимальное плечо (x)

# Тайминг
ALERT_MINUTES_BEFORE = 10      # За сколько минут до расчёта оповещать
SCAN_INTERVAL_SECONDS = 30     # Интервал сканирования (сек)

# Логирование
LOG_LEVEL = "INFO"
