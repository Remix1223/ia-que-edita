"""Registro y reporte de rendimiento del bot."""
import csv
import json
import math
import os
from collections import defaultdict
from datetime import datetime, timezone, timedelta

EQUITY_LOG = "equity_log.csv"
TRADES_VIRTUAL = "trades_mt5_virtual.csv"
TRADES_REAL = "trades_mt5_v2.csv"
REPORT_FILE = "performance_report.txt"
STATS_FILE = "performance_stats.json"


def _now():
    return datetime.now(timezone.utc)


def _parse_time(s):
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except Exception:
        return None


def log_equity(equity, real_equity=None, peak=None, halted=False, n_pos=0):
    new = not os.path.exists(EQUITY_LOG)
    with open(EQUITY_LOG, "a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["time_utc", "equity", "real_equity", "peak", "halted", "open_positions"])
        w.writerow([
            _now().isoformat(timespec="seconds"),
            round(float(equity), 2),
            round(float(real_equity), 2) if real_equity is not None else "",
            round(float(peak), 2) if peak is not None else "",
            int(bool(halted)),
            int(n_pos),
        ])


def _load_trades():
    path = TRADES_VIRTUAL if os.path.exists(TRADES_VIRTUAL) else (
        TRADES_REAL if os.path.exists(TRADES_REAL) else None)
    if not path:
        return []
    rows = []
    with open(path, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            try:
                pnl = float(r.get("pnl") or 0)
                rows.append({
                    "time": _parse_time(r.get("time_utc", "")),
                    "symbol": r.get("symbol", ""),
                    "side": r.get("side", ""),
                    "price": float(r.get("price") or 0),
                    "lots": float(r.get("lots") or 0),
                    "pnl": pnl,
                    "reason": r.get("reason", ""),
                })
            except Exception:
                continue
    return rows


def _load_equity():
    if not os.path.exists(EQUITY_LOG):
        return []
    rows = []
    with open(EQUITY_LOG, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            try:
                rows.append({
                    "time": _parse_time(r["time_utc"]),
                    "equity": float(r["equity"]),
                    "real": float(r["real_equity"]) if r.get("real_equity") not in ("", None) else None,
                    "peak": float(r["peak"]) if r.get("peak") not in ("", None) else None,
                })
            except Exception:
                continue
    return rows


def _streaks(pnls):
    """Racha actual y máximas de wins/losses seguidos."""
    max_w = max_l = cur_w = cur_l = 0
    last = None
    for p in pnls:
        if p > 0:
            cur_w += 1
            cur_l = 0
            max_w = max(max_w, cur_w)
            last = "W"
        elif p < 0:
            cur_l += 1
            cur_w = 0
            max_l = max(max_l, cur_l)
            last = "L"
    cur = cur_w if last == "W" else (cur_l if last == "L" else 0)
    return max_w, max_l, cur, last


def _max_drawdown(equities):
    if not equities:
        return 0.0, 0.0
    peak = equities[0]
    max_dd = 0.0
    max_dd_pct = 0.0
    for e in equities:
        peak = max(peak, e)
        dd = peak - e
        dd_pct = (dd / peak * 100) if peak else 0
        if dd > max_dd:
            max_dd = dd
            max_dd_pct = dd_pct
    return max_dd, max_dd_pct


def build_report(start_capital=None):
    trades = _load_trades()
    equity_rows = _load_equity()

    # Trades con resultado real (ignora entradas con pnl=0)
    closed = [t for t in trades if abs(t.get("pnl", 0)) > 1e-9]
    wins = [t for t in closed if t["pnl"] > 0]
    losses = [t for t in closed if t["pnl"] < 0]
    pnls = [t["pnl"] for t in closed]

    total_pnl = sum(pnls)
    gross_win = sum(t["pnl"] for t in wins)
    gross_loss = abs(sum(t["pnl"] for t in losses))
    avg_win = (gross_win / len(wins)) if wins else 0.0
    avg_loss = (gross_loss / len(losses)) if losses else 0.0
    winrate = (len(wins) / len(closed) * 100) if closed else 0.0
    pf = (gross_win / gross_loss) if gross_loss > 0 else (99.0 if gross_win > 0 else 0.0)
    expectancy = (total_pnl / len(closed)) if closed else 0.0
    payoff = (avg_win / avg_loss) if avg_loss > 0 else 0.0

    max_w, max_l, cur_streak, cur_type = _streaks(pnls)

    # Consistencia: % de días/semanas positivos
    by_day = defaultdict(float)
    by_day_n = defaultdict(int)
    by_week = defaultdict(float)
    by_week_n = defaultdict(int)
    by_sym = defaultdict(lambda: {"pnl": 0.0, "n": 0, "wins": 0, "losses": 0})

    for t in closed:
        if t["time"]:
            d = t["time"].strftime("%Y-%m-%d")
            by_day[d] += t["pnl"]
            by_day_n[d] += 1
            mon = (t["time"] - timedelta(days=t["time"].weekday())).strftime("%Y-%m-%d")
            by_week[mon] += t["pnl"]
            by_week_n[mon] += 1
        s = t["symbol"] or "?"
        by_sym[s]["pnl"] += t["pnl"]
        by_sym[s]["n"] += 1
        if t["pnl"] > 0:
            by_sym[s]["wins"] += 1
        else:
            by_sym[s]["losses"] += 1

    days_pos = sum(1 for v in by_day.values() if v > 0)
    days_neg = sum(1 for v in by_day.values() if v < 0)
    weeks_pos = sum(1 for v in by_week.values() if v > 0)
    weeks_neg = sum(1 for v in by_week.values() if v < 0)
    day_cons = (days_pos / len(by_day) * 100) if by_day else 0.0
    week_cons = (weeks_pos / len(by_week) * 100) if by_week else 0.0

    # Equity
    equities = [r["equity"] for r in equity_rows]
    eq_now = equities[-1] if equities else start_capital
    eq_start = equities[0] if equities else start_capital
    eq_peak = max(equities) if equities else eq_now
    max_dd, max_dd_pct = _max_drawdown(equities)
    ret_pct = ((eq_now / eq_start - 1) * 100) if eq_start else 0.0

    # Desviación de pnl (estabilidad)
    if len(pnls) >= 2:
        mean = sum(pnls) / len(pnls)
        var = sum((p - mean) ** 2 for p in pnls) / (len(pnls) - 1)
        std = math.sqrt(var)
    else:
        std = 0.0

    lines = []
    L = lines.append

    L("=" * 64)
    L("         REPORTE DE RENDIMIENTO DEL BOT")
    L(f"         {_now().strftime('%Y-%m-%d %H:%M:%S')} UTC")
    L("=" * 64)
    L("")

    L("┌─ CAPITAL ─────────────────────────────────────────────────┐")
    if eq_start is not None:
        L(f"│  Inicio:     {eq_start:>10.2f}")
        L(f"│  Actual:     {eq_now:>10.2f}")
        L(f"│  Peak:       {eq_peak:>10.2f}")
        L(f"│  Retorno:    {ret_pct:>+9.2f}%")
        L(f"│  Max DD:     {max_dd:>10.2f}  ({max_dd_pct:.1f}%)")
    else:
        L("│  (aún no hay log de equity)")
    L("└───────────────────────────────────────────────────────────┘")
    L("")

    L("┌─ RESULTADO DE OPERACIONES ────────────────────────────────┐")
    L(f"│  PnL total cerrado:     {total_pnl:>+10.2f}")
    L(f"│  Ganado (bruto):        {gross_win:>+10.2f}")
    L(f"│  Perdido (bruto):       {-gross_loss:>+10.2f}")
    L(f"│  Operaciones:           {len(closed):>10d}")
    L(f"│  Ganadoras:             {len(wins):>10d}  ({winrate:.0f}%)")
    L(f"│  Perdedoras:            {len(losses):>10d}")
    L(f"│  Profit Factor:         {min(pf, 99):>10.2f}")
    L(f"│  Payoff (avg W/L):      {payoff:>10.2f}")
    L(f"│  Esperanza / trade:     {expectancy:>+10.2f}")
    L(f"│  Promedio ganancia:     {avg_win:>+10.2f}")
    L(f"│  Promedio pérdida:      {-avg_loss:>+10.2f}")
    if closed:
        L(f"│  Mejor trade:           {max(pnls):>+10.2f}")
        L(f"│  Peor trade:            {min(pnls):>+10.2f}")
    L(f"│  Desv. típica PnL:      {std:>10.2f}")
    L("└───────────────────────────────────────────────────────────┘")
    L("")

    L("┌─ CONSISTENCIA Y RACHAS ───────────────────────────────────┐")
    L(f"│  Días operados:         {len(by_day):>10d}")
    L(f"│  Días en verde:         {days_pos:>10d}  ({day_cons:.0f}%)")
    L(f"│  Días en rojo:          {days_neg:>10d}")
    L(f"│  Semanas operadas:      {len(by_week):>10d}")
    L(f"│  Semanas en verde:      {weeks_pos:>10d}  ({week_cons:.0f}%)")
    L(f"│  Semanas en rojo:       {weeks_neg:>10d}")
    L(f"│  Mejor racha wins:      {max_w:>10d}")
    L(f"│  Peor racha losses:     {max_l:>10d}")
    if cur_type:
        L(f"│  Racha actual:          {cur_streak:>10d}  ({'ganando' if cur_type=='W' else 'perdiendo'})")
    L("└───────────────────────────────────────────────────────────┘")
    L("")

    L("--- DESGLOSE POR DÍA ---")
    if by_day:
        for d in sorted(by_day.keys()):
            mark = "✓" if by_day[d] > 0 else ("✗" if by_day[d] < 0 else "·")
            L(f"  {mark} {d}   {by_day[d]:+8.2f}   ({by_day_n[d]} ops)")
        L(f"  {'─'*40}")
        L(f"    TOTAL DÍAS   {sum(by_day.values()):+8.2f}")
    else:
        L("  (sin trades cerrados todavía)")
    L("")

    L("--- DESGLOSE POR SEMANA ---")
    if by_week:
        for w in sorted(by_week.keys()):
            mark = "✓" if by_week[w] > 0 else ("✗" if by_week[w] < 0 else "·")
            L(f"  {mark} semana {w}   {by_week[w]:+8.2f}   ({by_week_n[w]} ops)")
    else:
        L("  (sin datos)")
    L("")

    L("--- DESGLOSE POR SÍMBOLO ---")
    if by_sym:
        L(f"  {'Símbolo':12s} {'PnL':>10s} {'Ops':>5s} {'Win%':>6s} {'W':>4s} {'L':>4s}")
        for s, v in sorted(by_sym.items(), key=lambda x: -x[1]["pnl"]):
            wr = v["wins"] / v["n"] * 100 if v["n"] else 0
            L(f"  {s:12s} {v['pnl']:+10.2f} {v['n']:5d} {wr:5.0f}% {v['wins']:4d} {v['losses']:4d}")
    else:
        L("  (sin datos)")
    L("")

    L("--- ÚLTIMOS 20 TRADES ---")
    if closed:
        for t in closed[-20:]:
            ts = t["time"].strftime("%Y-%m-%d %H:%M") if t["time"] else "?"
            L(f"  {ts}  {t['symbol']:10s}  {t['side']:4s}  {t['pnl']:+8.2f}  {t['reason']}")
    else:
        L("  (ninguno — el bot aún no ha cerrado operaciones con PnL)")
    L("")
    L("=" * 64)
    L("Archivos: equity_log.csv | trades_mt5_*.csv | performance_stats.json")
    L("Actualiza solo: python performance.py")
    L("=" * 64)

    text = "\n".join(lines)
    with open(REPORT_FILE, "w", encoding="utf-8") as f:
        f.write(text)

    stats = {
        "updated": _now().isoformat(),
        "total_pnl": total_pnl,
        "gross_win": gross_win,
        "gross_loss": gross_loss,
        "n_closed": len(closed),
        "n_wins": len(wins),
        "n_losses": len(losses),
        "winrate": winrate,
        "profit_factor": pf,
        "expectancy": expectancy,
        "payoff": payoff,
        "max_win_streak": max_w,
        "max_loss_streak": max_l,
        "day_consistency_pct": day_cons,
        "week_consistency_pct": week_cons,
        "equity_now": eq_now,
        "equity_start": eq_start,
        "max_dd": max_dd,
        "max_dd_pct": max_dd_pct,
        "by_day": {k: round(v, 2) for k, v in by_day.items()},
        "by_week": {k: round(v, 2) for k, v in by_week.items()},
    }
    with open(STATS_FILE, "w", encoding="utf-8") as f:
        json.dump(stats, f, indent=2)

    return text


if __name__ == "__main__":
    print(build_report())
    print(f"\n→ Guardado en {REPORT_FILE}")