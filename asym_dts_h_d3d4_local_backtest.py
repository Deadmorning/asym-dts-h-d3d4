"""
Asym-DTS H-D3D4 本地回测
================================================================================
H-D3D4 = H 主体 + 周四/周五 EOD 用 provisional WTS 覆盖 stored 信号

设计动机
--------
H 原版的 WTS 只在周一用"上周五及以前的完整 5 日周"重算一次，全周内固定不变。
D3D4 借鉴了早先 V2 "lookahead" 版的一个关键观察：
  "预测一周方向比预测一天更容易。周四、周五收盘时，本周方向大多已经明朗。"
但 V2 版直接用完整周数据是 lookahead 前视；D3D4 只用"截至今天收盘"的部分周数据
计算 provisional 信号，在周四、周五 EOD 时若与 H 的 stored 不同则覆盖，
次交易日按新目标开盘执行（保持 T+1 纪律）。

与 H 的唯一差异
--------------
1. 周四 EOD：用当周 d1-d3（3 日）数据做 provisional，若 ≠ stored 则覆盖
2. 周五 EOD：用当周 d1-d4（4 日）数据做 provisional，若 ≠ stored 则覆盖
3. 状态机、DTS、参数全部沿用 H 原版

回测结果（2023-04-17 ~ 2026-04-15）
-----------------------------------
H-base:  +64.80%（基准）
H-D3D4:  +88.18%（+23.38pp）

⚠ 稳健性提示：剔除 2024-09-27 单笔后差距缩至 +16.90pp；
   剔除 Top-5 后差距仅 +0.97pp。Alpha 集中在少数 V 型反转事件。
   详见同目录 README.md。
"""
import pandas as pd
from datetime import timedelta

INDEX_CSV = '/home/node/a0/workspace/9f6b0b84-8364-43ba-9e79-f77b9e0902c7/workspace/uploads/000905_中证 500_日线数据.csv'
ETF_CSV = '/home/node/a0/workspace/9f6b0b84-8364-43ba-9e79-f77b9e0902c7/workspace/uploads/510500_中证_500ETF.csv'

idx_full = pd.read_csv(INDEX_CSV)
idx_full['date'] = pd.to_datetime(idx_full['date'])
idx_full = idx_full.sort_values('date').reset_index(drop=True)

etf = pd.read_csv(ETF_CSV)
etf = etf.rename(columns={'日期': 'date', '开盘': 'open', '收盘': 'close',
                          '最高': 'high', '最低': 'low'})
etf['date'] = pd.to_datetime(etf['date'])
etf = etf.sort_values('date').reset_index(drop=True)

START = pd.Timestamp('2023-04-17')
END = pd.Timestamp('2026-04-15')
WARMUP = START - timedelta(days=120)
idx = idx_full[(idx_full['date'] >= WARMUP) & (idx_full['date'] <= END)].reset_index(drop=True)
etf = etf[(etf['date'] >= START) & (etf['date'] <= END)].reset_index(drop=True)

# 参数（沿用 H 原版）
W_FLAT, W_SAME, W_REV = 0.018, 0.009, 0.012
D_FLAT, D_SAME, D_REV = 0.007, 0.003, 0.003


def amp(o, h, l):
    return (h - l) / o if o else 0


def classify(o, c, a, flat):
    if a < flat:
        return 'FLAT'
    return 'UP' if c >= o else 'DOWN'


def seven_rules(pc, cc, pa, ca, same, rev):
    if pc == 'FLAT' and cc == 'FLAT':
        return None
    if (pc in ['FLAT', 'UP'] and cc == 'UP') or (pc == 'UP' and cc == 'FLAT'):
        return 1
    if (pc in ['FLAT', 'DOWN'] and cc == 'DOWN') or (pc == 'DOWN' and cc == 'FLAT'):
        return 0
    d = abs(ca - pa)
    if pc == 'UP' and cc == 'UP':
        return 1 if d >= same else None
    if pc == 'DOWN' and cc == 'DOWN':
        return -1 if d >= same else None
    if pc == 'UP' and cc == 'DOWN':
        return -1 if d >= rev else None
    if pc == 'DOWN' and cc == 'UP':
        return 1 if d >= rev else None
    return None


def compute_wts_with_class(df, flat, same, rev):
    """H 原版：仅对完整 5 日周计算信号（周一重算用）"""
    df = df.copy()
    df['week'] = df['date'].dt.to_period('W-MON')
    df['week_num'] = df['date'].dt.strftime('%Y-%W')
    weekly = df.groupby('week').agg({
        'open': 'first', 'high': 'max', 'low': 'min', 'close': 'last',
        'date': 'first', 'week_num': 'first'
    }).reset_index()
    wc = df.groupby('week').size()
    weekly['day_count'] = weekly['week'].map(wc)
    weekly = weekly[weekly['day_count'] >= 5].copy().reset_index(drop=True)
    if len(weekly) < 2:
        return {}
    signals = {}
    prev_sig = 1
    for i in range(1, len(weekly)):
        pr = weekly.iloc[i - 1]
        cr = weekly.iloc[i]
        pa = amp(pr['open'], pr['high'], pr['low'])
        ca = amp(cr['open'], cr['high'], cr['low'])
        pc = classify(pr['open'], pr['close'], pa, flat)
        cc = classify(cr['open'], cr['close'], ca, flat)
        ns = seven_rules(pc, cc, pa, ca, same, rev)
        if ns is not None:
            prev_sig = ns
        signals[cr['week_num']] = (1 if prev_sig == 1 else 0, pc, cc)
    return signals


def compute_provisional_wts(df_through_today, flat, same, rev):
    """
    D3D4 核心：用"截至今天"的数据计算当前（可能不完整）周的 provisional WTS。
    前一个参考周必须是完整 5 日周，以保证 prev_class 语义不变。
    返回：(signal, prev_class, curr_class)，信号不足时返回 None
    """
    df = df_through_today.copy()
    df['week'] = df['date'].dt.to_period('W-MON')
    weekly = df.groupby('week').agg({
        'open': 'first', 'high': 'max', 'low': 'min', 'close': 'last'
    }).reset_index()
    wc = df.groupby('week').size()
    weekly['day_count'] = weekly['week'].map(wc)
    weekly = weekly.sort_values('week').reset_index(drop=True)

    if len(weekly) < 2:
        return None

    curr = weekly.iloc[-1]
    # 找最近的完整 5 日前周作为 prev
    prev = None
    for i in range(len(weekly) - 2, -1, -1):
        if weekly.iloc[i]['day_count'] >= 5:
            prev = weekly.iloc[i]
            break
    if prev is None:
        return None

    # 传播 prev_sig：遍历所有完整周（不含 curr）
    prev_sig = 1
    complete = weekly[weekly['day_count'] >= 5].reset_index(drop=True)
    for i in range(1, len(complete)):
        pr = complete.iloc[i - 1]
        cr = complete.iloc[i]
        pa = amp(pr['open'], pr['high'], pr['low'])
        ca = amp(cr['open'], cr['high'], cr['low'])
        pc = classify(pr['open'], pr['close'], pa, flat)
        cc = classify(cr['open'], cr['close'], ca, flat)
        ns = seven_rules(pc, cc, pa, ca, same, rev)
        if ns is not None:
            prev_sig = 1 if ns == 1 else 0

    # 当前（partial）周的信号
    pa = amp(prev['open'], prev['high'], prev['low'])
    ca = amp(curr['open'], curr['high'], curr['low'])
    pc = classify(prev['open'], prev['close'], pa, flat)
    cc = classify(curr['open'], curr['close'], ca, flat)
    ns = seven_rules(pc, cc, pa, ca, same, rev)
    sig = (1 if ns == 1 else 0) if ns is not None else prev_sig
    return (sig, pc, cc)


def compute_dts_daily(df, flat, same, rev):
    df = df.sort_values('date').reset_index(drop=True)
    signals = {}
    prev_sig = 1
    for i in range(1, len(df)):
        pr = df.iloc[i - 1]
        cr = df.iloc[i]
        pa = amp(pr['open'], pr['high'], pr['low'])
        ca = amp(cr['open'], cr['high'], cr['low'])
        pc = classify(pr['open'], pr['close'], pa, flat)
        cc = classify(cr['open'], cr['close'], ca, flat)
        ns = seven_rules(pc, cc, pa, ca, same, rev)
        if ns is not None:
            prev_sig = ns
        signals[cr['date']] = 1 if prev_sig == 1 else 0
    return signals


def backtest(buy_fee=0.0003, sell_fee=0.0013, min_fee=5.0, capital=100000):
    trade_dates = idx[idx['date'] >= START]['date'].tolist()
    etf_map = dict(zip(etf['date'], etf['open']))
    idx_sorted = idx.sort_values('date').reset_index(drop=True)
    idx_date_list = idx_sorted['date'].tolist()

    dts_full = compute_dts_daily(idx_sorted, D_FLAT, D_SAME, D_REV)

    cash = capital
    shares = 0
    avg_cost = 0.0
    last_wts = 0
    wts_state = (1, 'FLAT', 'FLAT')
    wts_week_computed = None
    trades = []
    pending = None
    overrides = 0  # 诊断：D3D4 触发覆盖的次数

    for today in trade_dates:
        # 执行昨日挂单
        if pending is not None and today in etf_map:
            p = etf_map[today]
            holding = shares > 0
            if pending == 1 and not holding:
                q = int(cash / p / (1 + buy_fee) / 100) * 100
                if q > 0:
                    cost = q * p
                    fee = max(cost * buy_fee, min_fee)
                    cash -= (cost + fee)
                    shares = q
                    avg_cost = p
                    trades.append((today, 'BUY', q, p, 0.0, fee))
            elif pending == 0 and holding:
                proceeds = shares * p
                fee = max(proceeds * sell_fee, min_fee)
                pnl = (p - avg_cost) * shares - fee
                cash += (proceeds - fee)
                trades.append((today, 'SELL', shares, p, pnl, fee))
                shares = 0
                avg_cost = 0.0
            pending = None

        current_week_num = today.strftime('%Y-%W')

        # ---------- 步骤 1：H 原版 WTS 重算（周一新日历周）----------
        if current_week_num != wts_week_computed:
            days_since_friday = (today.weekday() + 2) % 7
            if days_since_friday == 0:
                days_since_friday = 7
            last_friday = today - timedelta(days=days_since_friday)
            last_week_data = idx[idx['date'] <= last_friday].copy()
            if len(last_week_data) > 0:
                new_wts = compute_wts_with_class(last_week_data, W_FLAT, W_SAME, W_REV)
                if new_wts and current_week_num in new_wts:
                    wts_state = new_wts[current_week_num]
                elif new_wts:
                    wts_state = list(new_wts.values())[-1]
            wts_week_computed = current_week_num

        # ---------- 步骤 2：D3D4 Provisional 覆盖（周四/周五 EOD）----------
        wd = today.weekday()  # 0=Mon, 1=Tue, 2=Wed, 3=Thu, 4=Fri
        if wd in (3, 4):
            hist_through_today = idx[idx['date'] <= today]
            prov = compute_provisional_wts(hist_through_today, W_FLAT, W_SAME, W_REV)
            if prov is not None and prov[0] != wts_state[0]:
                wts_state = prov
                overrides += 1

        wts_signal, prev_class, curr_class = wts_state

        # ---------- DTS：取"昨日"的原始 DTS ----------
        if today in dts_full:
            try:
                today_idx = idx_date_list.index(today)
                if today_idx > 0:
                    prev_trading_day = idx_date_list[today_idx - 1]
                    dts_signal = dts_full.get(prev_trading_day, 1)
                else:
                    dts_signal = 1
            except ValueError:
                dts_signal = 1
        else:
            dts_signal = 1

        # ---------- 状态机（H 原版）----------
        if wts_signal == 0:
            target = 0
        elif last_wts == 0 and wts_signal == 1:
            target = 1
        elif prev_class == 'UP' and curr_class == 'UP':
            target = 1
        elif prev_class == 'DOWN' and curr_class == 'DOWN':
            target = 0
        else:
            target = 1 if dts_signal == 1 else 0

        if today.weekday() == 4:
            last_wts = wts_signal

        holding = shares > 0
        if target == 1 and not holding:
            pending = 1
        elif target == 0 and holding:
            pending = 0
        else:
            pending = None

    final_date = trade_dates[-1]
    if shares > 0:
        fp = etf_map.get(final_date, avg_cost)
        equity = cash + shares * fp
    else:
        equity = cash
    return equity, trades, overrides


if __name__ == '__main__':
    eq, tr, ovr = backtest()
    ret = (eq - 100000) / 100000 * 100
    buys = sum(1 for t in tr if t[1] == 'BUY')
    sells_list = [t for t in tr if t[1] == 'SELL']
    sells = len(sells_list)
    wins = [t for t in sells_list if t[4] > 0]
    win_rate = len(wins) / sells * 100 if sells else 0

    print('=' * 80)
    print('Asym-DTS H-D3D4 本地回测结果')
    print('=' * 80)
    print(f'期间:         {START.date()} ~ {END.date()}')
    print(f'WTS 参数:     W_FLAT={W_FLAT}, W_SAME={W_SAME}, W_REV={W_REV}')
    print(f'DTS 参数:     D_FLAT={D_FLAT}, D_SAME={D_SAME}, D_REV={D_REV}')
    print('-' * 80)
    print(f'期末净值:     {eq:.2f}')
    print(f'收益率:       {ret:+.2f}%')
    print(f'交易笔数:     {len(tr)} (买 {buys} / 卖 {sells})')
    print(f'胜率:         {win_rate:.1f}%')
    print(f'D3D4 覆盖次数: {ovr}')
    print('=' * 80)
    print()
    print('交易明细:')
    for t in tr:
        d, side, q, p, pnl, fee = t
        ds = pd.Timestamp(d).strftime('%Y-%m-%d')
        wd = pd.Timestamp(d).strftime('%a')
        print(f'  {ds} ({wd})  {side}  {q:>6d}@{p:.3f}  pnl={pnl:>10.2f}  fee={fee:.2f}')
