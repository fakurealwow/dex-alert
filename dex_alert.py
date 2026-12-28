#!/usr/bin/env python3
"""Alertas de volumen DEX por chain (DefiLlama) hacia Telegram.

Uso:
  python dex_alert.py               revisa y envia alertas
  python dex_alert.py --dry-run     muestra los datos y alertas sin enviar nada
  python dex_alert.py --test        manda un mensaje de prueba a Telegram
  python dex_alert.py --list-chains lista las chains disponibles
"""
import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

import requests

API = "https://api.llama.fi/overview/dexs"
PARAMS = {"excludeTotalDataChart": "true", "excludeTotalDataChartBreakdown": "true"}
BASE = Path(__file__).resolve().parent
CONFIG = BASE / "config.json"
STATE = BASE / "state.json"


def obtener(chain=None):
    url = f"{API}/{quote(chain)}" if chain else API
    r = requests.get(url, params=PARAMS, timeout=30)
    r.raise_for_status()
    return r.json()


def usd(v):
    for limite, sufijo in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if abs(v) >= limite:
            return f"${v / limite:.2f}{sufijo}"
    return f"${v:.0f}"


def variacion(actual, base):
    if actual is None or not base:
        return None
    return (actual - base) / base * 100


def pedir(chain=None):
    """obtener() con reintentos si DefiLlama limita la cantidad de pedidos."""
    for intento in range(4):
        try:
            return obtener(chain)
        except requests.HTTPError as e:
            if e.response.status_code != 429 or intento == 3:
                raise
            time.sleep(15 * (intento + 1))


def enviar_telegram(texto):
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    chat_id = os.environ.get("TELEGRAM_CHAT_ID")
    if not token or not chat_id:
        sys.exit("Faltan las variables TELEGRAM_BOT_TOKEN y/o TELEGRAM_CHAT_ID")
    try:
        r = requests.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            json={"chat_id": chat_id, "text": texto},
            timeout=30,
        )
    except requests.RequestException as e:
        # No imprimir la excepcion completa: la URL contiene el token
        raise RuntimeError(f"no se pudo conectar con Telegram ({type(e).__name__})") from None
    if not r.ok:
        raise RuntimeError(f"Telegram respondió {r.status_code}: {r.text}")


def cargar_estado():
    try:
        return json.loads(STATE.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--test", action="store_true")
    p.add_argument("--list-chains", action="store_true")
    args = p.parse_args()

    if args.test:
        enviar_telegram("✅ Las alertas de volumen DEX están conectadas.")
        print("Mensaje de prueba enviado.")
        return
    if args.list_chains:
        print("\n".join(pedir().get("allChains", [])))
        return

    config = json.loads(CONFIG.read_text(encoding="utf-8"))
    umbral = config["subida_minima_pct"]
    minimo = config.get("volumen_minimo_usd", 0)
    excluir = {c.lower() for c in config.get("excluir", [])}

    chains = [c for c in pedir().get("allChains", []) if c.lower() not in excluir]
    if not chains:
        sys.exit("DefiLlama no devolvió ninguna chain")
    print(f"Revisando {len(chains)} chains, puede tardar unos minutos...")

    hoy = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    estado = cargar_estado()
    nuevas, errores = [], []

    for chain in chains:
        try:
            data = pedir(chain)
            vol = data.get("total24h")
            cambio = variacion(vol, data.get("total48hto24h"))
            if (cambio is not None and cambio > umbral and vol >= minimo
                    and estado.get(chain) != hoy):
                nuevas.append((cambio, chain, vol))
        except (requests.RequestException, ValueError) as e:
            errores.append(f"{chain} ({type(e).__name__})")
        time.sleep(0.3)

    if errores:
        print(f"Sin datos en {len(errores)} chains: {', '.join(errores)}", file=sys.stderr)
    if not nuevas:
        print("Sin alertas nuevas.")
        return

    nuevas.sort(reverse=True)
    # Varias chains por mensaje (Telegram admite hasta 4096 caracteres)
    for i in range(0, len(nuevas), 30):
        grupo = nuevas[i:i + 30]
        mensaje = (f"🚨 Volumen DEX: subas de más de {umbral}% en 24h\n\n"
                   + "\n".join(f"• {c}: +{x:.1f}% ({usd(v)})" for x, c, v in grupo)
                   + "\n\nFuente: DefiLlama")
        if args.dry_run:
            print("[dry-run] se enviaría:\n" + mensaje)
            continue
        enviar_telegram(mensaje)
        for _, chain, _ in grupo:
            estado[chain] = hoy
        STATE.write_text(json.dumps(estado, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
