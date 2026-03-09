# ═══════════════════════════════════════════════════════════
#  Main — Точка входа Funding Rate Scanner
# ═══════════════════════════════════════════════════════════

import asyncio
import logging
import sys
import os
from datetime import datetime, timezone

from config import (
    TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_IDS,
    SCAN_INTERVAL_SECONDS, LOG_LEVEL
)
from notifier import TelegramNotifier
from scanner import FundingScanner

# ─── Логирование ─────────────────────────────────────────

logging.basicConfig(
    level=getattr(logging, LOG_LEVEL),
    format='%(asctime)s │ %(levelname)-7s │ %(name)-12s │ %(message)s',
    datefmt='%H:%M:%S',
    handlers=[
        logging.StreamHandler(sys.stdout),
        logging.FileHandler('funding_scanner.log', encoding='utf-8'),
    ]
)
logger = logging.getLogger('main')

logging.getLogger('ccxt').setLevel(logging.WARNING)
logging.getLogger('httpx').setLevel(logging.WARNING)
logging.getLogger('httpcore').setLevel(logging.WARNING)
logging.getLogger('telegram').setLevel(logging.WARNING)


# ─── Баннер ──────────────────────────────────────────────

BANNER = """
╔══════════════════════════════════════════════════╗
║                                                  ║
║   💰  FUNDING RATE SCANNER  💰                  ║
║                                                  ║
║   Binance • Bybit • OKX • Bitget • MEXC         ║
║                                                  ║
╚══════════════════════════════════════════════════╝
"""


async def main():
    print(BANNER)
    logger.info("Запуск Funding Rate Scanner...")
    
    notifier = TelegramNotifier(TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_IDS)
    scanner = FundingScanner(notifier)
    
    logger.info("Загрузка бирж...")
    scanner.init_exchanges()
    
    logger.info(f"✅ Подключено бирж: {len(scanner.exchanges)}")
    
    await notifier.send_startup_message()
    
    logger.info(f"🔄 Сканирование каждые {SCAN_INTERVAL_SECONDS} сек. Ctrl+C для остановки.")
    
    try:
        while True:
            try:
                await scanner.run_scan()
            except Exception as e:
                logger.error(f"❌ Ошибка в цикле сканирования: {e}")
            
            await asyncio.sleep(SCAN_INTERVAL_SECONDS)
    except (KeyboardInterrupt, asyncio.CancelledError):
        logger.info("👋 Scanner остановлен.")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\n👋 Пока!")
        # Принудительный выход чтобы не зависать
        os._exit(0)
