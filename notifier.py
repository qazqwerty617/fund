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
    
    def __init__(self, bot_token: str, chat_ids: list):
        self.bot = Bot(token=bot_token)
        self.chat_ids = chat_ids if isinstance(chat_ids, list) else [chat_ids]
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
        """Отправить сигнал всем в Telegram. Возвращает True если надо остановить отправку из-за общего флуда."""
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
        overall_stop = False
        
        for chat_id in self.chat_ids:
            try:
                await self.bot.send_message(
                    chat_id=chat_id,
                    text=message,
                    parse_mode=ParseMode.HTML
                )
                await asyncio.sleep(0.5)  # Небольшая пауза между получателями
            except RetryAfter as e:
                logger.warning(f"⏳ Telegram flood control для {chat_id}, ждём {e.retry_after} сек...")
                overall_stop = True
                break
            except Exception as e:
                logger.error(f"❌ Ошибка отправки в {chat_id}: {e}")
                if "Flood control" in str(e):
                    overall_stop = True
                    break
        
        if not overall_stop:
            self.mark_sent(exchange_id, symbol, funding_time)
            logger.info(f"✅ Сигнал отправлен всем: {exchange_id} {symbol} ({signal['funding_rate_pct']:.4f}%)")
        
        return overall_stop
    
    async def send_startup_message(self):
        """Отправить сообщение о запуске бота всем получателям."""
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
        
        for chat_id in self.chat_ids:
            try:
                await self.bot.send_message(
                    chat_id=chat_id,
                    text=msg,
                    parse_mode=ParseMode.HTML
                )
                await asyncio.sleep(0.5)
            except Exception as e:
                logger.error(f"Ошибка отправки стартового сообщения в {chat_id}: {e}")
