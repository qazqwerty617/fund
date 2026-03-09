# ═══════════════════════════════════════════════════════════
#  Notifier — Уведомления в Telegram
# ═══════════════════════════════════════════════════════════

import logging
import asyncio
import time
from telegram import Bot
from telegram.constants import ParseMode
from telegram.error import RetryAfter
from datetime import datetime, timezone

logger = logging.getLogger(__name__)


# Максимум сигналов за один скан (защита от Telegram flood)
MAX_SIGNALS_PER_SCAN = 10


class TelegramNotifier:
    """Отправка сигналов в Telegram с дедупликацией."""
    
    def __init__(self, bot_token: str, chat_id: str):
        self.bot = Bot(token=bot_token)
        self.chat_id = chat_id
        self.sent_alerts: set = set()  # {(exchange, symbol, funding_timestamp)}
        self.signals_this_scan = 0
    
    def _make_alert_key(self, exchange_id: str, symbol: str, funding_time: int) -> tuple:
        """Создать уникальный ключ алерта для дедупликации."""
        return (exchange_id, symbol, funding_time)
    
    def is_already_sent(self, exchange_id: str, symbol: str, funding_time: int) -> bool:
        """Проверить, был ли уже отправлен алерт."""
        key = self._make_alert_key(exchange_id, symbol, funding_time)
        return key in self.sent_alerts
    
    def mark_sent(self, exchange_id: str, symbol: str, funding_time: int):
        """Отметить алерт как отправленный."""
        key = self._make_alert_key(exchange_id, symbol, funding_time)
        self.sent_alerts.add(key)
    
    def cleanup_old_alerts(self):
        """Очистить старые алерты (где funding_time уже прошёл)."""
        now = int(datetime.now(timezone.utc).timestamp() * 1000)
        old_keys = {key for key in self.sent_alerts if key[2] and key[2] < now}
        self.sent_alerts -= old_keys
        if old_keys:
            logger.debug(f"Очищено {len(old_keys)} старых алертов")
    
    def format_signal(self, signal: dict) -> str:
        """
        Форматирование сигнала в красивое сообщение.
        
        signal = {
            'exchange': 'binance',
            'symbol': 'BTC/USDT:USDT',
            'funding_rate_raw': -0.0234,
            'funding_rate_pct': 2.34,
            'max_leverage': 125,
            'next_funding_time': 1709913600000,
            'next_funding_datetime': '2026-03-09T16:00:00.000Z',
            'minutes_until': 8.5,
        }
        """
        rate = signal['funding_rate_raw']
        rate_pct = signal['funding_rate_pct']
        exchange = signal['exchange'].upper()
        symbol = signal['symbol'].replace(':USDT', '').replace('/USDT', '')
        leverage = signal['max_leverage']
        minutes = signal.get('minutes_until', 0)
        
        # Определяем направление
        if rate > 0:
            direction = "ЛОНГИ платят ШОРТАМ"
            action = "SHORT сигнал"
        else:
            direction = "ШОРТЫ платят ЛОНГАМ"
            action = "LONG сигнал"
        
        # Время расчёта
        if signal.get('next_funding_datetime'):
            try:
                dt = datetime.fromisoformat(signal['next_funding_datetime'].replace('Z', '+00:00'))
                time_str = dt.strftime('%H:%M UTC')
            except:
                time_str = "N/A"
        else:
            time_str = "N/A"
        
        msg = (
            f"<b>{action}</b>\n"
            f"Биржа: <b>{exchange}</b>\n"
            f"Монета: <b>{symbol}</b>\n"
            f"Фандинг: <code>{rate_pct:.4f}%</code>\n"
            f"Направление: {direction}\n"
            f"Плечо: <b>{leverage}x</b>\n"
            f"Расчёт: через <b>{minutes:.0f} мин</b> ({time_str})"
        )
        
        return msg
    
    def reset_scan_counter(self):
        """Сбросить счётчик сигналов за скан."""
        self.signals_this_scan = 0
    
    async def send_signal(self, signal: dict) -> bool:
        """Отправить сигнал в Telegram. Возвращает True если надо остановить отправку."""
        exchange_id = signal['exchange']
        symbol = signal['symbol']
        funding_time = signal.get('next_funding_time')
        
        # Лимит сигналов за скан
        if self.signals_this_scan >= MAX_SIGNALS_PER_SCAN:
            return True  # Лимит
        
        # Дедупликация
        if self.is_already_sent(exchange_id, symbol, funding_time):
            logger.debug(f"Алерт уже отправлен: {exchange_id} {symbol}")
            return False
        
        # Считаем попытку ДО отправки
        self.signals_this_scan += 1
        
        message = self.format_signal(signal)
        
        try:
            await self.bot.send_message(
                chat_id=self.chat_id,
                text=message,
                parse_mode=ParseMode.HTML
            )
            self.mark_sent(exchange_id, symbol, funding_time)
            logger.info(f"✅ Сигнал отправлен: {exchange_id} {symbol} ({signal['funding_rate_pct']:.4f}%)")
            await asyncio.sleep(1)  # Пауза между сообщениями
        except RetryAfter as e:
            logger.warning(f"⏳ Telegram flood control, ждём {e.retry_after} сек...")
            return True  # Стоп — не пытаемся дальше
        except Exception as e:
            logger.error(f"❌ Ошибка отправки в Telegram: {e}")
            if "Flood control" in str(e):
                return True  # Стоп при флуде
        
        return False
    
    async def send_startup_message(self):
        """Отправить сообщение о запуске бота."""
        from config import EXCHANGES, MIN_FUNDING_RATE, MIN_LEVERAGE, ALERT_MINUTES_BEFORE
        
        msg = (
            f"🚀 <b>Funding Rate Scanner запущен!</b>\n"
            f"\n"
            f"📋 <b>Настройки:</b>\n"
            f"• Биржи: {', '.join(e.upper() for e in EXCHANGES)}\n"
            f"• Мин. фандинг: ±{MIN_FUNDING_RATE * 100}%\n"
            f"• Мин. плечо: {MIN_LEVERAGE}x\n"
            f"• Оповещение за: {ALERT_MINUTES_BEFORE} мин\n"
            f"\n"
            f"⏳ Сканирование начато..."
        )
        
        try:
            await self.bot.send_message(
                chat_id=self.chat_id,
                text=msg,
                parse_mode=ParseMode.HTML
            )
            logger.info("Стартовое сообщение отправлено")
        except Exception as e:
            logger.error(f"Ошибка отправки стартового сообщения: {e}")
