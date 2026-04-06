from fastapi import APIRouter, Query, HTTPException
from typing import List, Dict
import pandas as pd
import yfinance as yf
from datetime import date, timedelta
import logging

from app.data.data_manager import OptionsDataManager
from app.services.strategy_recommender import StrategyRecommender

router = APIRouter(
    prefix="/options/recommend",
    tags=["Options Recommender"]
)

# Instanciamos el data manager
data_manager = OptionsDataManager()
logger = logging.getLogger(__name__)

def _ibkr_chain_to_dataframe(chain_data: dict, expiration: str) -> pd.DataFrame:
    """Convierte la respuesta de IBKR option_chain a DataFrame compatible con StrategyRecommender."""
    rows = []
    for contract in chain_data.get("calls", []):
        rows.append({
            "strike": contract["strike"],
            "optionType": "call",
            "expiration": expiration,
            "bid": contract.get("bid", 0.0),
            "ask": contract.get("ask", 0.0),
            "lastPrice": contract.get("lastPrice", 0.0),
            "impliedVolatility": contract.get("impliedVolatility", 0.0),
            "delta": contract.get("delta", 0.0),
            "gamma": contract.get("gamma", 0.0),
            "theta": contract.get("theta", 0.0),
            "vega": contract.get("vega", 0.0),
            "volume": contract.get("volume", 0),
            "openInterest": contract.get("openInterest", 0),
        })
    for contract in chain_data.get("puts", []):
        rows.append({
            "strike": contract["strike"],
            "optionType": "put",
            "expiration": expiration,
            "bid": contract.get("bid", 0.0),
            "ask": contract.get("ask", 0.0),
            "lastPrice": contract.get("lastPrice", 0.0),
            "impliedVolatility": contract.get("impliedVolatility", 0.0),
            "delta": contract.get("delta", 0.0),
            "gamma": contract.get("gamma", 0.0),
            "theta": contract.get("theta", 0.0),
            "vega": contract.get("vega", 0.0),
            "volume": contract.get("volume", 0),
            "openInterest": contract.get("openInterest", 0),
        })
    
    if not rows:
        return pd.DataFrame()
    
    df = pd.DataFrame(rows)
    df["bid"] = df["bid"].fillna(0.0)
    df["ask"] = df["ask"].fillna(0.0)
    df["volume"] = df["volume"].fillna(0)
    df["openInterest"] = df["openInterest"].fillna(0)
    return df


async def _get_chain_from_ibkr(ticker: str, expiration: str) -> pd.DataFrame:
    """Intenta obtener cadena desde IBKR (aprovechando caché de 5 min)."""
    try:
        from app.services.ibkr_service import ibkr_client
        if not ibkr_client.connected:
            return pd.DataFrame()
        
        chain_data = await ibkr_client.get_option_chain(ticker, expiration)
        
        # Verificar que hay precios reales
        all_contracts = chain_data.get("calls", []) + chain_data.get("puts", [])
        has_data = any(
            c.get("bid", 0) > 0 or c.get("ask", 0) > 0 or c.get("lastPrice", 0) > 0
            for c in all_contracts
        )
        
        if not has_data:
            logger.info(f"IBKR devolvió datos sin precios para {ticker}/{expiration}. Fallback a yfinance.")
            return pd.DataFrame()
        
        df = _ibkr_chain_to_dataframe(chain_data, expiration)
        logger.info(f"Recommender usando IBKR (caché) para {ticker}/{expiration}: {len(df)} contratos")
        return df
    except Exception as e:
        logger.warning(f"Error obteniendo IBKR chain para recommender: {e}")
        return pd.DataFrame()


def _get_chain_from_yfinance(ticker_obj, expiration: str) -> pd.DataFrame:
    """Obtiene cadena desde yfinance como fallback."""
    try:
        opt = ticker_obj.option_chain(expiration)
        calls = opt.calls.copy()
        puts = opt.puts.copy()
        
        calls['optionType'] = 'call'
        puts['optionType'] = 'put'
        calls['expiration'] = expiration
        puts['expiration'] = expiration
        
        return pd.concat([calls, puts], ignore_index=True)
    except Exception as e:
        logger.warning(f"Error descargando yfinance chain {expiration}: {e}")
        return pd.DataFrame()


@router.get("/{ticker}", response_model=Dict)
async def get_strategy_recommendations(
    ticker: str,
    bias: str = Query("neutral", pattern="^(bullish|neutral|bearish)$", description="Dirección del mercado"),
    risk_profile: str = Query("balanced", pattern="^(conservative|balanced|aggressive)$", description="Perfil de Riesgo (POP vs Credito)"),
    min_dte: int = Query(30, ge=1, description="Mínimo días de expiración de las patas a vender"),
    max_dte: int = Query(60, le=180, description="Días máximos a vencimiento"),
    provider: str = Query("auto", description="Proveedor: 'auto' (IBKR primero), 'ibkr', 'yfinance'")
):
    """
    Ruta que recomienda estrategias estructuradas utilizando la algoritmia de Theta Gang.
    1. Descarga la cadena de opciones (IBKR caché → YFinance fallback).
    2. Calcula las griegas inyectadas por BSM.
    3. Construye spreads estadísticamente ventajosos según tu sesgo.
    """
    ticker = ticker.upper()
    try:
        # 1. Obtener precio spot actual
        spot = data_manager.get_spot_price(ticker)
        if spot <= 0:
            raise HTTPException(status_code=400, detail=f"No se pudo recuperar precio Spot para {ticker}")

        # 2. Obtener fechas de expiración disponibles
        ticker_obj = yf.Ticker(ticker)
        all_expirations = ticker_obj.options
        if not all_expirations:
            raise HTTPException(status_code=404, detail="No se encontraron fechas de expiración")
            
        # 3. Filtrar por ventana DTE (Days to Expiration)
        today = date.today()
        valid_dates = []
        for exp in all_expirations:
            dte = (date.fromisoformat(exp) - today).days
            if min_dte <= dte <= max_dte:
                valid_dates.append(exp)
        
        # Fallback: si ninguna coincide con la ventana, escogemos la opción DTE ~ 45
        if not valid_dates:
            closest_45 = min(all_expirations, key=lambda x: abs((date.fromisoformat(x) - today).days - 45))
            valid_dates = [closest_45]
        
        # IMPORTANTE: Usar UNA SOLA expiración para forzar consistencia
        best_exp = min(valid_dates, key=lambda x: abs((date.fromisoformat(x) - today).days - 45))
        valid_dates = [best_exp]
            
        # 4. Obtener cadena de opciones (IBKR con caché → YFinance fallback)
        full_chain = pd.DataFrame()
        used_provider = "yfinance"
        
        for exp in valid_dates:
            df_exp = pd.DataFrame()
            
            # Intentar IBKR primero si provider es "auto" o "ibkr"
            if provider in ("auto", "ibkr"):
                df_exp = await _get_chain_from_ibkr(ticker, exp)
                if not df_exp.empty:
                    used_provider = "ibkr"
            
            # Fallback a yfinance si IBKR no devolvió datos
            if df_exp.empty and provider in ("auto", "yfinance"):
                df_exp = _get_chain_from_yfinance(ticker_obj, exp)
                used_provider = "yfinance"
            
            if not df_exp.empty:
                if 'expiration' not in df_exp.columns:
                    df_exp['expiration'] = exp
                full_chain = pd.concat([full_chain, df_exp], ignore_index=True)

        if full_chain.empty:
            raise HTTPException(status_code=500, detail="Error compilando cadena de opciones")

        # 5. Limpiar datos nulos
        full_chain['bid'] = full_chain['bid'].fillna(0.0)
        full_chain['ask'] = full_chain['ask'].fillna(0.0)
        full_chain['volume'] = full_chain['volume'].fillna(0)
        full_chain['openInterest'] = full_chain['openInterest'].fillna(0)
        
        # 6. Filtro de liquidez ADAPTATIVO
        #    Si es IBKR (fuera de horario), los datos de volume/OI pueden ser 0
        #    pero los precios (lastPrice, bid, ask) son válidos → relajar filtros
        total_before_filter = len(full_chain)
        
        if used_provider == "ibkr":
            # IBKR: filtrar solo por precio > 0 (volume/OI pueden no estar)
            full_chain = full_chain[
                (full_chain['bid'] > 0) | (full_chain['ask'] > 0) | (full_chain['lastPrice'] > 0)
            ]
            logger.info(f"Filtro IBKR (precio > 0): {total_before_filter} → {len(full_chain)} contratos")
        else:
            # YFinance: filtro progresivo de liquidez
            min_oi = 50 if risk_profile != "aggressive" else 20
            min_vol = 10 if risk_profile != "aggressive" else 5
            
            strict_chain = full_chain[(full_chain['openInterest'] >= min_oi) & (full_chain['volume'] >= min_vol)]
            
            if len(strict_chain) >= 10:
                # Suficientes contratos con liquidez estricta
                full_chain = strict_chain
                logger.info(f"Filtro estricto (OI>={min_oi}, Vol>={min_vol}): {total_before_filter} → {len(full_chain)}")
            else:
                # Relajar a OI >= 10 y Vol >= 1
                relaxed_chain = full_chain[(full_chain['openInterest'] >= 10) & (full_chain['volume'] >= 1)]
                if len(relaxed_chain) >= 10:
                    full_chain = relaxed_chain
                    logger.info(f"Filtro relajado (OI>=10, Vol>=1): {total_before_filter} → {len(full_chain)}")
                else:
                    # Último recurso: solo contratos con precio
                    full_chain = full_chain[
                        (full_chain['bid'] > 0) | (full_chain['ask'] > 0) | (full_chain['lastPrice'] > 0)
                    ]
                    logger.info(f"Filtro mínimo (algún precio > 0): {total_before_filter} → {len(full_chain)}")
        
        if full_chain.empty:
            raise HTTPException(
                status_code=400, 
                detail=f"No hay contratos con datos de precio disponibles en la fecha {valid_dates[0]}."
            )

        # 7. Calcular mid_price
        def calc_mid(row):
            if row.get('bid', 0.0) > 0 or row.get('ask', 0.0) > 0:
                return (row['bid'] + row['ask']) / 2.0
            last_p = row.get('lastPrice', 0.0)
            return float(last_p) if not pd.isna(last_p) else 0.0

        full_chain['mid_price'] = full_chain.apply(calc_mid, axis=1)

        # 8. Calcular/Verificar griegas
        #    Si IBKR ya trajo griegas, usarlas. Si no, calcular con BSM.
        need_greeks = ('delta' not in full_chain.columns 
                       or full_chain['delta'].isna().all() 
                       or (full_chain['delta'] == 0).all())
        
        if need_greeks:
            from app.core.black_scholes import bsm_greeks
            risk_free = data_manager.get_risk_free_rate()
            
            deltas, gammas, thetas, vegas = [], [], [], []
            for _, row in full_chain.iterrows():
                T_years = max((date.fromisoformat(row['expiration']) - today).days / 365.25, 0.001)
                iv = row['impliedVolatility'] if row['impliedVolatility'] > 0 else 0.30
                g = bsm_greeks(S=spot, K=row['strike'], T=T_years, r=risk_free, sigma=iv, kind=row['optionType'])
                deltas.append(g['delta'])
                gammas.append(g['gamma'])
                thetas.append(g['theta'])
                vegas.append(g['vega'])
            
            full_chain['delta'] = deltas
            full_chain['gamma'] = gammas
            full_chain['theta'] = thetas
            full_chain['vega'] = vegas
            logger.info("Griegas calculadas con BSM (no venían de IBKR o eran 0)")
        else:
            logger.info(f"Griegas de IBKR utilizadas directamente ({len(full_chain)} contratos)")

        # 9. Generar recomendaciones
        recommendations = StrategyRecommender.recommend(full_chain, spot, bias, risk_profile)
        
        logger.info(f"Recommender: {ticker} bias={bias} risk={risk_profile} → {len(recommendations)} estrategias (provider={used_provider})")
        
        return {
            "status": "success",
            "ticker": ticker,
            "bias": bias,
            "risk_profile": risk_profile,
            "spot": spot,
            "provider": used_provider,
            "recommendations": recommendations,
            "analyzed_expirations": valid_dates,
            "contracts_analyzed": len(full_chain)
        }

    except HTTPException:
        raise
    except Exception as e:
        logging.error(f"Recommender Endpoint Crash: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))
