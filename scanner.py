# ═══════════════════════════════════════════════════════════
#  Scanner — Основной цикл сканирования фандинг-рейтов
# ═══════════════════════════════════════════════════════════

import logging
import time
import asyncio
from datetime import datetime, timezone
from typing import Optional

from config import (
    EXCHANGES, MIN_FUNDING_RATE, MIN_LEVERAGE,
    ALERT_MINUTES_BEFORE
)
from exchanges import create_exchange, load_markets_safe, get_all_funding_rates_fast, get_max_leverage
from notifier import TelegramNotifier

logger = logging.getLogger(__name__)


class FundingScanner:
    """Сканер фандинг-рейтов по всем биржам."""
    
    def __init__(self, notifier: TelegramNotifier):
        self.notifier = notifier
        self.exchanges: dict = {}
        self.leverage_cache: dict = {}  # {(exchange_id, symbol): max_leverage}
        self.cache_ttl: dict = {}       # {(exchange_id, symbol): timestamp}
        self.CACHE_DURATION = 3600      # Кэш плеча на 1 час
        self.scan_count = 0
    
    def init_exchanges(self):
        """Инициализировать все биржи (для проверки плеча)."""
        for exchange_id in EXCHANGES:
            try:
                exchange = create_exchange(exchange_id)
                if load_markets_safe(exchange):
                    swap_count = sum(1 for m in exchange.markets.values() 
                                   if m.get('swap') and m.get('linear'))
                    self.exchanges[exchange_id] = exchange
                    logger.info(f"✅ {exchange_id.upper()}: загружено {swap_count} SWAP пар")
                else:
                    logger.warning(f"⚠️ {exchange_id.upper()}: не удалось загрузить рынки (leverage недоступен)")
                    # Всё равно добавляем — funding rates получим через REST
                    self.exchanges[exchange_id] = exchange
            except Exception as e:
                logger.error(f"❌ {exchange_id.upper()}: ошибка инициализации — {e}")
    
    def _get_cached_leverage(self, exchange_id: str, symbol: str) -> Optional[int]:
        """Получить плечо из кэша."""
        key = (exchange_id, symbol)
        if key in self.leverage_cache:
            if time.time() - self.cache_ttl.get(key, 0) < self.CACHE_DURATION:
                return self.leverage_cache[key]
        return None
    
    def _cache_leverage(self, exchange_id: str, symbol: str, leverage: int):
        """Сохранить плечо в кэш."""
        key = (exchange_id, symbol)
        self.leverage_cache[key] = leverage
        self.cache_ttl[key] = time.time()
    
    def check_leverage(self, exchange_id: str, symbol: str) -> Optional[int]:
        """Проверить максимальное плечо (с кэшированием)."""
        # Проверяем кэш
        cached = self._get_cached_leverage(exchange_id, symbol)
        if cached is not None:
            return cached
        
        exchange = self.exchanges.get(exchange_id)
        if not exchange or not exchange.markets:
            return None
        
        max_lev = get_max_leverage(exchange, symbol)
        if max_lev:
            self._cache_leverage(exchange_id, symbol, max_lev)
        
        return max_lev
    
    async def scan_exchange(self, exchange_id: str):
        """Сканировать одну биржу."""
        try:
            # Получить все funding rates через быстрый REST API
            funding_data = get_all_funding_rates_fast(exchange_id)
            
            if not funding_data:
                logger.warning(f"[{exchange_id.upper()}] Нет данных по фандингу")
                return
            
            # Фильтр по порогу фандинга
            high_funding = [
                f for f in funding_data 
                if f['funding_rate_pct'] >= MIN_FUNDING_RATE * 100
            ]
            
            # Сортируем по фандингу (самый высокий первый)
            high_funding.sort(key=lambda x: x['funding_rate_pct'], reverse=True)
            
            if high_funding:
                logger.info(f"[{exchange_id.upper()}] Найдено {len(high_funding)} пар с фандингом >= {MIN_FUNDING_RATE * 100}%")
            
            now_ts = int(datetime.now(timezone.utc).timestamp() * 1000)
            
            signals_sent = 0
            for item in high_funding:
                symbol = item['symbol']
                next_funding_ts = item.get('next_funding_time')
                
                # Проверяем время до расчёта
                if next_funding_ts:
                    minutes_until = (next_funding_ts - now_ts) / 1000 / 60
                    
                    # Алерт только если расчёт через <= ALERT_MINUTES_BEFORE минут
                    # и ещё не произошёл (> 0)
                    if minutes_until > ALERT_MINUTES_BEFORE or minutes_until < 0:
                        continue
                else:
                    minutes_until = ALERT_MINUTES_BEFORE
                
                # Проверяем плечо
                max_lev = self.check_leverage(exchange_id, symbol)
                
                if max_lev is None:
                    logger.debug(f"[{exchange_id.upper()}] {symbol}: не удалось определить плечо, пропуск")
                    continue
                
                if max_lev < MIN_LEVERAGE:
                    logger.debug(f"[{exchange_id.upper()}] {symbol}: плечо {max_lev}x < {MIN_LEVERAGE}x, пропуск")
                    continue
                
                # Формируем сигнал
                signal = {
                    'exchange': exchange_id,
                    'symbol': symbol,
                    'funding_rate_raw': item['funding_rate_raw'],
                    'funding_rate_pct': item['funding_rate_pct'],
                    'max_leverage': max_lev,
                    'next_funding_time': next_funding_ts,
                    'next_funding_datetime': item.get('next_funding_datetime'),
                    'minutes_until': minutes_until,
                }
                
                logger.info(
                    f"🎯 СИГНАЛ: {exchange_id.upper()} | {symbol} | "
                    f"Фандинг: {item['funding_rate_pct']:.4f}% | "
                    f"Плечо: {max_lev}x | "
                    f"Через: {minutes_until:.0f} мин"
                )
                
                # Отправляем в Telegram
                limit_hit = await self.notifier.send_signal(signal)
                signals_sent += 1
                if limit_hit:
                    logger.info(f"[{exchange_id.upper()}] Достигнут лимит сигналов за скан")
                    break
            
            if signals_sent:
                logger.info(f"[{exchange_id.upper()}] Отправлено {signals_sent} сигналов")
                
        except Exception as e:
            logger.error(f"[{exchange_id.upper()}] Ошибка сканирования: {e}")
    
    async def run_scan(self):
        """Запустить полный цикл сканирования всех бирж."""
        self.scan_count += 1
        logger.info(f"{'═' * 50}")
        logger.info(f"🔍 Скан #{self.scan_count} — {datetime.now(timezone.utc).strftime('%H:%M:%S UTC')}")
        logger.info(f"{'═' * 50}")
        
        # Очистка старых алертов и сброс счётчика
        self.notifier.cleanup_old_alerts()
        self.notifier.reset_scan_counter()
        
        for exchange_id in EXCHANGES:
            await self.scan_exchange(exchange_id)
        
        logger.info(f"✅ Скан #{self.scan_count} завершён")
