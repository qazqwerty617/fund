# ═══════════════════════════════════════════════════════════
#  Exchanges — Работа с биржами через CCXT + прямые API
# ═══════════════════════════════════════════════════════════

import ccxt
import logging
import time
import requests
from typing import Optional

logger = logging.getLogger(__name__)


def create_exchange(exchange_id: str) -> ccxt.Exchange:
    """Создать CCXT-клиент для биржи."""
    exchange_class = getattr(ccxt, exchange_id)
    
    config = {
        'enableRateLimit': True,
        'options': {
            'defaultType': 'swap',
        }
    }
    
    # OKX требует явного указания hostname
    if exchange_id == 'okx':
        config['hostname'] = 'www.okx.com'
    
    exchange = exchange_class(config)
    return exchange


def load_markets_safe(exchange: ccxt.Exchange) -> bool:
    """Загрузить рынки с обработкой ошибок."""
    try:
        exchange.load_markets()
        return True
    except Exception as e:
        logger.error(f"[{exchange.id}] Ошибка загрузки рынков: {e}")
        return False


# ═══════════════════════════════════════════════════════════
#  Прямые API-вызовы для batch funding rates
# ═══════════════════════════════════════════════════════════

def _fetch_binance_funding_rates() -> list:
    """Binance — batch через REST API."""
    try:
        url = "https://fapi.binance.com/fapi/v1/premiumIndex"
        resp = requests.get(url, timeout=10)
        data = resp.json()
        results = []
        for item in data:
            symbol_raw = item.get('symbol', '')
            rate = item.get('lastFundingRate')
            next_time = item.get('nextFundingTime')
            if rate is None:
                continue
            rate = float(rate)
            # Конвертируем символ в CCXT формат
            # BTCUSDT -> BTC/USDT:USDT
            base = symbol_raw.replace('USDT', '')
            ccxt_symbol = f"{base}/USDT:USDT"
            results.append({
                'symbol': ccxt_symbol,
                'symbol_raw': symbol_raw,
                'funding_rate': rate,
                'funding_rate_pct': abs(rate) * 100,
                'funding_rate_raw': rate,
                'next_funding_time': next_time,
                'next_funding_datetime': None,
            })
        logger.info(f"[BINANCE] Получено {len(results)} funding rates (REST)")
        return results
    except Exception as e:
        logger.error(f"[BINANCE] Ошибка REST API: {e}")
        return []


def _fetch_bybit_funding_rates() -> list:
    """Bybit — batch через REST API."""
    try:
        url = "https://api.bybit.com/v5/market/tickers"
        params = {"category": "linear"}
        resp = requests.get(url, params=params, timeout=10)
        data = resp.json()
        results = []
        ticker_list = data.get('result', {}).get('list', [])
        if not ticker_list:
            logger.warning("[BYBIT] Пустой ответ от API")
            return []
            
        for item in ticker_list:
            symbol_raw = item.get('symbol', '')
            rate_str = item.get('fundingRate', '')
            next_time_str = item.get('nextFundingTime', '')
            
            if not rate_str:
                continue
                
            try:
                rate = float(rate_str)
                next_ts = int(next_time_str) if next_time_str else None
            except (ValueError, TypeError):
                continue
                
            if not symbol_raw.endswith('USDT'):
                continue
                
            base = symbol_raw.replace('USDT', '')
            ccxt_symbol = f"{base}/USDT:USDT"
            
            results.append({
                'symbol': ccxt_symbol,
                'symbol_raw': symbol_raw,
                'funding_rate': rate,
                'funding_rate_pct': abs(rate) * 100,
                'funding_rate_raw': rate,
                'next_funding_time': next_ts,
                'next_funding_datetime': None,
            })
        logger.info(f"[BYBIT] Получено {len(results)} funding rates (REST)")
        return results
    except Exception as e:
        logger.error(f"[BYBIT] Ошибка REST API: {e}")
        return []


def _fetch_okx_funding_rates() -> list:
    """OKX — через прямой REST API (поштучно для SWAP)."""
    try:
        # 1. Получаем список всех ТИКЕРОВ (чтобы найти активные пары)
        url_tickers = "https://www.okx.com/api/v5/public/tickers"
        resp_t = requests.get(url_tickers, params={"instType": "SWAP"}, timeout=10)
        tickers = resp_t.json().get('data', [])
        
        # Фильтруем только USDT пары (например BTC-USDT-SWAP)
        usdt_pairs = [t['instId'] for t in tickers if '-USDT-SWAP' in t.get('instId', '')]
        
        headers = {"User-Agent": "Mozilla/5.0"}
        
        if not usdt_pairs:
            logger.warning(f"[OKX] Не найдено USDT-SWAP пар. Всего тикеров: {len(tickers)}")
            # Пробуем альтернативный способ через instruments
            try:
                url_ins = "https://www.okx.com/api/v5/public/instruments"
                resp_i = requests.get(url_ins, params={"instType": "SWAP"}, headers=headers, timeout=10)
                ins_data = resp_i.json().get('data', [])
                usdt_pairs = [i['instId'] for i in ins_data if i.get('settleCcy') == 'USDT']
            except Exception:
                pass
                
        url_fr = "https://www.okx.com/api/v5/public/funding-rate"
        results = []
        
        # В продакшене для OKX можно сканировать больше, но OKX медленный
        scan_limit = 100 
        
        for inst_id in usdt_pairs[:scan_limit]:
            try:
                resp = requests.get(url_fr, params={"instId": inst_id}, headers=headers, timeout=5)
                fr_data = resp.json().get('data', [])
                if not fr_data:
                    continue
                    
                item = fr_data[0]
                rate_str = item.get('fundingRate', '')
                next_time_str = item.get('nextFundingTime', '')
                
                if not rate_str:
                    continue
                    
                rate = float(rate_str)
                next_ts = int(next_time_str) if next_time_str else None
                
                base = inst_id.split('-USDT-SWAP')[0]
                ccxt_symbol = f"{base}/USDT:USDT"
                
                results.append({
                    'symbol': ccxt_symbol,
                    'symbol_raw': inst_id,
                    'funding_rate': rate,
                    'funding_rate_pct': abs(rate) * 100,
                    'funding_rate_raw': rate,
                    'next_funding_time': next_ts,
                    'next_funding_datetime': None,
                })
                # Небольшая пауза чтобы OKX не банил
                time.sleep(0.1)
            except Exception:
                continue
                
        logger.info(f"[OKX] Получено {len(results)} funding rates (REST)")
        return results
    except Exception as e:
        logger.error(f"[OKX] Ошибка REST API: {e}")
        return []


def _fetch_bitget_funding_rates() -> list:
    """Bitget — batch через REST API."""
    try:
        url = "https://api.bitget.com/api/v2/mix/market/tickers"
        params = {"productType": "USDT-FUTURES"}
        resp = requests.get(url, params=params, timeout=10)
        data = resp.json()
        results = []
        for item in data.get('data', []):
            symbol_raw = item.get('symbol', '')
            rate = item.get('fundingRate')
            next_time = item.get('nextFundingTime')
            if rate is None:
                continue
            rate = float(rate)
            # BTCUSDT -> BTC/USDT:USDT
            base = symbol_raw.replace('USDT', '')
            ccxt_symbol = f"{base}/USDT:USDT"
            next_ts = int(next_time) if next_time else None
            results.append({
                'symbol': ccxt_symbol,
                'symbol_raw': symbol_raw,
                'funding_rate': rate,
                'funding_rate_pct': abs(rate) * 100,
                'funding_rate_raw': rate,
                'next_funding_time': next_ts,
                'next_funding_datetime': None,
            })
        logger.info(f"[BITGET] Получено {len(results)} funding rates (REST)")
        return results
    except Exception as e:
        logger.error(f"[BITGET] Ошибка REST API: {e}")
        return []


def _fetch_mexc_funding_rates() -> list:
    """MEXC — batch через REST API."""
    try:
        url = "https://contract.mexc.com/api/v1/contract/funding_rate"
        resp = requests.get(url, timeout=10)
        data = resp.json()
        results = []
        for item in data.get('data', []):
            symbol_raw = item.get('symbol', '')
            rate = item.get('fundingRate')
            next_time = item.get('nextSettleTime')
            if rate is None:
                continue
            rate = float(rate)
            # BTC_USDT -> BTC/USDT:USDT
            base = symbol_raw.replace('_USDT', '')
            ccxt_symbol = f"{base}/USDT:USDT"
            next_ts = int(next_time) if next_time else None
            results.append({
                'symbol': ccxt_symbol,
                'symbol_raw': symbol_raw,
                'funding_rate': rate,
                'funding_rate_pct': abs(rate) * 100,
                'funding_rate_raw': rate,
                'next_funding_time': next_ts,
                'next_funding_datetime': None,
            })
        logger.info(f"[MEXC] Получено {len(results)} funding rates (REST)")
        return results
    except Exception as e:
        logger.error(f"[MEXC] Ошибка REST API: {e}")
        return []


# Маппинг бирж -> функций
FUNDING_FETCHERS = {
    'binance': _fetch_binance_funding_rates,
    'bybit': _fetch_bybit_funding_rates,
    'okx': _fetch_okx_funding_rates,
    'bitget': _fetch_bitget_funding_rates,
    'mexc': _fetch_mexc_funding_rates,
}


def get_all_funding_rates_fast(exchange_id: str) -> list:
    """Получить все funding rates через прямой REST API (быстрый метод)."""
    fetcher = FUNDING_FETCHERS.get(exchange_id)
    if fetcher:
        return fetcher()
    return []


def get_max_leverage(exchange: ccxt.Exchange, symbol: str) -> Optional[int]:
    """Получить максимальное доступное плечо для символа."""
    try:
        # Способ 1: Из рыночных данных
        market = exchange.markets.get(symbol)
        if market and market.get('limits', {}).get('leverage', {}).get('max'):
            max_lev = market['limits']['leverage']['max']
            if max_lev and max_lev > 0:
                return int(max_lev)
        
        # Способ 2: fetch_leverage_tiers
        try:
            tiers = exchange.fetch_leverage_tiers([symbol])
            if symbol in tiers and tiers[symbol]:
                max_lev = max(tier.get('maxLeverage', 0) for tier in tiers[symbol])
                if max_lev > 0:
                    return int(max_lev)
        except (ccxt.NotSupported, ccxt.BadRequest, AttributeError):
            pass
        
        # Способ 3: fetch_market_leverage_tiers
        try:
            tiers = exchange.fetch_market_leverage_tiers(symbol)
            if tiers:
                max_lev = max(tier.get('maxLeverage', 0) for tier in tiers)
                if max_lev > 0:
                    return int(max_lev)
        except (ccxt.NotSupported, ccxt.BadRequest, AttributeError):
            pass
        
        return None
        
    except Exception as e:
        logger.debug(f"[{exchange.id}] Ошибка leverage для {symbol}: {e}")
        return None
